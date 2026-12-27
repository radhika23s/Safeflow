"""Score transactions in file order after sorting by timestamp and reference."""
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
import secrets

import pandas as pd
import shap
from fastapi import HTTPException

from features import engineer_features, IMPORT_FEATURES
from insider_risk import persist_insider_alerts
from routers.ingest import _derive_step
from routers.score import score_details, apply_context
from state import app_state
from transfer_windows import event_time, WINDOW


def access_sequence(tx, events):
    """An unassigned view, then a sensitive change, then a transfer, all within 30 minutes."""
    if tx["type"] != "TRANSFER":
        return []
    end = event_time(tx["timestamp"])
    start = end - timedelta(minutes=30)
    views, matches = {}, {}
    for event in events:
        actor = event["employee_id"]
        when = event_time(event["timestamp"])
        if event["entity_ref"] != tx["sender_account"] or not when or not start <= when < end:
            continue
        if event.get("assigned") != 0:
            views.pop(actor, None)
            matches.pop(actor, None)
            continue
        if event["action"] == "VIEW":
            views[actor] = event
        elif event["action"] in {"CHANGE_PHONE", "CHANGE_EMAIL", "CHANGE_LIMIT", "ADD_BENEFICIARY"}:
            if actor in views and event_time(views[actor]["timestamp"]) < when:
                matches[actor] = (views[actor], event)
    alerts = []
    for actor, (view, change) in matches.items():
        minutes = (end - event_time(view["timestamp"])).total_seconds() / 60
        alerts.append({
            "alert_id": f"SEQ-{len(actor)}-{actor}-{tx['transaction_id']}",
            "employee_id": actor, "pattern_type": "ACCESS_CHANGE_TRANSFER", "severity": "HIGH",
            "explanation": (
                f"{actor} viewed unassigned account {tx['sender_account']} and recorded "
                f"{change['action'].replace('_', ' ').lower()}. A transfer followed within "
                f"{minutes:.1f} min of access. Verify the authority for this change."
            ),
            "evidence": [
                {"type": "unassigned_view", "ref": actor, "detail": f"{view['entity_ref']} · {view['timestamp']}"},
                {"type": "change", "ref": actor, "detail": f"{change['action']} · {change['timestamp']}"},
                {"type": "transfer", "ref": tx["transaction_id"],
                 "detail": f"INR {tx['amount']:,.2f} to {tx['receiver_account']} · {tx['timestamp']}"},
            ],
        })
    return alerts


def evaluate_rows(rows, events):
    model = app_state.import_model
    if model is None:
        raise HTTPException(503, "The scoring model is unavailable. No rows were imported.")
    rows.sort(key=lambda tx: (tx["timestamp"], tx["transaction_id"]))
    activity = defaultdict(list)
    for event in sorted(events, key=lambda ev: ev["timestamp"]):
        activity[event["entity_ref"]].append(event)
    for tx in rows:
        tx["step"] = _derive_step(tx["timestamp"])
    frame = pd.DataFrame(rows).rename(columns={"sender_account": "nameOrig", "receiver_account": "nameDest"})
    features = engineer_features(frame)[IMPORT_FEATURES]
    probabilities = model.predict_proba(features)[:, 1]
    contributions = shap.TreeExplainer(model).shap_values(features)
    windows = defaultdict(deque)
    sent = {}
    for tx, p, values in zip(rows, probabilities, contributions, strict=True):
        score = score_details(float(p), values, app_state.metadata or {}, columns=IMPORT_FEATURES)
        now = event_time(tx["timestamp"])
        sender, recipient = tx["sender_account"], tx["receiver_account"]
        alerts = access_sequence(tx, activity[sender])
        signals = []
        if tx["amount"] >= 200000:
            signals.append("Large payment")
        if tx["type"] == "TRANSFER":
            if 10000 <= tx["amount"] < 50000:
                window = windows[sender]
                while window and now - window[0] > WINDOW:
                    window.popleft()
                window.append(now)
                if len(window) >= 3:
                    signals.append("Rapid transfers")
            reverse = sent.get((recipient, sender))
            if reverse and reverse < now <= reverse + timedelta(hours=1):
                signals.append("Return flow within one hour")
            sent[(sender, recipient)] = now
        if alerts:
            signals.append("Unassigned access and change")
        if score["ml_risk_band"] in {"HIGH", "CRITICAL"}:
            signals.append("High model score")
        elif signal := app_state.review_signal(float(p), tx["type"]):
            signals.append(signal)
        network = "CRITICAL" if "Rapid transfers" in signals else (
            "HIGH" if "Return flow within one hour" in signals else "LOW")
        apply_context(score, network, tx["amount"], alerts)
        score["signals"] = signals
        yield tx, score, alerts


def populate(db, rows, events, user):
    stamp = datetime.now(timezone.utc).isoformat()
    accounts = {t[k] for t in rows for k in ("sender_account", "receiver_account")}
    staff = {e["employee_id"] for e in events} | {t["processed_by"] for t in rows if t["processed_by"]}
    db.executemany("INSERT INTO customers(customer_id,account_id,name,created_at) VALUES(?,?,?,?)",
                   [(a, a, a, stamp) for a in accounts])
    db.executemany("INSERT INTO employees(employee_id,name,designation,created_at) VALUES(?,?,?,?)",
                   [(actor, actor, "Imported staff ID", stamp) for actor in staff])
    db.executemany("""INSERT INTO employee_activity_log(employee_id,action,entity_ref,timestamp,assigned,details)
        VALUES(:employee_id,:action,:entity_ref,:timestamp,:assigned,:details)""",
        [{**e, "details": ("Assigned" if e["assigned"] else "Unassigned") + " account · " +
          e["action"].replace("_", " ").lower()} for e in events])
    results = []
    for tx, score, alerts in evaluate_rows(rows, events):
        flagged = score["risk_band"] in {"HIGH", "CRITICAL"}
        case_id = "FC-IMP-" + secrets.token_hex(6).upper() if flagged else None
        db.execute("""INSERT INTO transactions(transaction_id,case_id,sender_id,sender_account,
            receiver_id,receiver_account,amount,channel,step,type,timestamp,scenario_type,
            severity,alert_triggered,processed_by)
            VALUES(:transaction_id,:case,:sender_account,:sender_account,:receiver_account,:receiver_account,
                   :amount,:channel,:step,:type,:timestamp,'FILE_IMPORT',:band,:flag,:processed_by)""",
            {**tx, "case": case_id, "band": score["risk_band"], "flag": flagged})
        if case_id:
            from routers.score import save_scores
            db.execute("""INSERT INTO cases(case_id,transaction_id,risk_score,risk_band,recommended_action,
                opened_at,updated_at) VALUES(?,?,?,?,?,?,?)""", (case_id, tx["transaction_id"],
                score["risk_score"], score["risk_band"], score["recommended_action"], stamp, stamp))
            save_scores(db, case_id, score)
            persist_insider_alerts(db, alerts, case_id, commit=False)
            db.execute("""INSERT INTO audit_log(case_id,action,actor,details,timestamp)
                VALUES(?,'IMPORT_CASE_CREATED',?,?,?)""", (case_id, user.email, tx["transaction_id"], stamp))
        results.append(dict(ref=tx["transaction_id"], amount=tx["amount"], case_id=case_id,
                            sender=tx["sender_account"], recipient=tx["receiver_account"],
                            type=tx["type"], timestamp=tx["timestamp"], channel=tx["channel"],
                            score=score["ml_risk_score"], priority=score["risk_score"],
                            signals=score["signals"], staff=bool(alerts)))
    db.commit()
    return {
        "rows": sorted(results, key=lambda r: (-int(r["staff"]), -r["priority"], r["ref"])),
        "flagged": sum(bool(r["case_id"]) for r in results),
        "employee_flags": sum(r["staff"] for r in results),
        "activity_count": len(events), "review_cutoff": round(app_state.import_cutoff * 100, 2),
        "transfer_cutoff": round(app_state.transfer_cutoff * 100, 2),
        "unmatched_events": sum(e["entity_ref"] not in accounts for e in events),
    }
