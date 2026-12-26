"""End-to-end checks using disposable SQLite data and the shipped classifier."""
from datetime import datetime, timedelta

import pandas as pd

from features import engineer_features
from state import app_state
from transfer_windows import rapid_payments

CASE = "FC-20260904-STR01"
INVESTIGATOR = "marcus.johnson@smarthorizon.ai"
MANAGER = "sarah.chen@smarthorizon.ai"


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def login(api, email=INVESTIGATOR):
    user = ok(api.post("/api/auth/login", json={"email": email, "password": "demo-password"}))
    return {"Authorization": "Bearer " + user["access_token"]}


def test_investigation_persists_scores_and_evidence_before_graph_is_opened(api):
    headers = login(api)
    score = ok(api.post("/api/score/analyze", headers=headers,
                        json={"transaction_id": "TXN-STR-01", "amount": 48500}))
    result = ok(api.post("/api/investigate/TXN-STR-01", headers=headers))
    case = ok(api.get(f"/api/cases/{CASE}", headers=headers))
    assert score["ml_risk_score"] == result["ml_risk_score"] == case["ml_risk_score"]
    assert case["risk_score"] == result["risk_score"] >= 90
    assert case["top_factors"] == score["top_factors"]
    assert result["reasoning_source"] != "gemini"
    draft = ok(api.get(f"/api/reports/{CASE}/str-draft", headers=headers))
    count = draft["insider_involvement"]["insider_alert_count"]
    assert count >= 2
    ok(api.post(f"/api/investigate/{CASE}", headers=headers))
    again = ok(api.get(f"/api/reports/{CASE}/str-draft", headers=headers))
    assert again["insider_involvement"]["insider_alert_count"] == count


def test_no_fabricated_score_when_model_unavailable(api, monkeypatch):
    headers = login(api)
    monkeypatch.setattr(app_state, "model", None)
    assert api.post(f"/api/investigate/{CASE}", headers=headers).status_code == 503
    assert ok(api.get(f"/api/cases/{CASE}", headers=headers))["ml_risk_score"] is None


def test_manager_must_review_an_open_request_once(api):
    maker, checker = login(api), login(api, MANAGER)
    queue = "/api/cases/reviews/pending"

    def decide(user, decision):
        return api.post(f"/api/cases/{CASE}/decision", headers=user,
                        json={"decision": decision, "notes": "Review connected accounts"})

    assert api.get(queue, headers=maker).status_code == 403
    assert decide(maker, "APPROVE_BLOCK").status_code == 403
    assert decide(checker, "APPROVE_BLOCK").status_code == 409
    ok(decide(maker, "ESCALATE"))
    assert decide(maker, "ESCALATE").status_code == 409
    request, = ok(api.get(queue, headers=checker))["cases"]
    assert request["case_id"] == CASE and request["notes"] == "Review connected accounts"
    ok(decide(checker, "RETURN"))
    assert ok(api.get(f"/api/cases/{CASE}", headers=maker))["status"] == "OPEN"
    ok(decide(maker, "ESCALATE"))
    ok(decide(checker, "APPROVE_BLOCK"))
    assert decide(checker, "APPROVE_BLOCK").status_code == 409
    assert ok(api.get(queue, headers=checker))["cases"] == []
    assert ok(api.get(f"/api/cases/{CASE}", headers=maker))["status"] == "CLOSED"


def test_demo_password_does_not_override_a_changed_password(api, test_db):
    from auth import hash_password
    test_db.execute("UPDATE users SET password_hash=? WHERE email=?",
                    (hash_password("different-password"), INVESTIGATOR))
    test_db.commit()
    assert api.post("/api/auth/login", json={
        "email": INVESTIGATOR, "password": "demo-password"}).status_code == 401


def test_retry_does_not_double_debit_and_rapid_transfers_create_real_case(api):
    path = "/api/simulator/transfer"
    headers = login(api)
    for n in range(2, 6):
        payment = {"from_account_id": "Sim-01", "to_account_id": f"Sim-0{n}",
                   "amount": 48000, "idempotency_key": f"transfer-{n}"}
        receipt = ok(api.post(path, json=payment))
        assert ok(api.post(path, json=payment)) == receipt
        assert api.post(path, json={**payment, "amount": 12000}).status_code == 409
        assert receipt["sender_balance_after"] == 1000000 - (n - 1) * 48000
    assert receipt["network_risk"] == "CRITICAL"
    case = ok(api.get("/api/cases/" + receipt["case_id"], headers=headers))
    assert case["transaction_id"] == receipt["transaction_id"]
    assert case["ml_risk_score"] == receipt["ml_risk_score"]
    assert len(ok(api.get("/api/simulator/passbook"))) == 4
    balances = [a["balance"] for a in ok(api.get("/api/simulator/accounts"))]
    assert sum(balances) == 1000000


def test_payment_window_counts_repeats_and_observes_boundaries():
    def events(*minutes):
        return [{"timestamp": (datetime(2026, 1, 1) + timedelta(minutes=m)).isoformat(),
                 "amount": 48500, "receiver_account": "repeated"} for m in minutes]
    assert len(rapid_payments(events(7, 0, 3))) == 3
    assert len(rapid_payments(events(0, 3, 10))) == 3
    assert not rapid_payments(events(0, 3, 11))
    assert not rapid_payments(events(0, 43200, 86400, 129600))


def test_training_history_does_not_include_future_payments():
    frame = pd.DataFrame({"step": [3, 1, 2], "amount": [4, 5, 6],
                          "nameOrig": ["a"] * 3, "nameDest": ["c", "b", "b"]})
    features = engineer_features(frame)
    assert features["orig_txn_count"].tolist() == [3, 1, 2]
    assert features["orig_counterparty_degree"].tolist() == [2, 1, 1]
    assert features["dest_txn_count"].tolist() == [1, 1, 2]


def test_ledger_retry_creates_only_one_case(api, test_db):
    body = {"transaction_id": "LEDGER-1", "sender_account_id": "from",
            "receiver_account_id": "to", "amount": 350000,
            "timestamp": "2026-08-03T10:10:01Z", "idempotency_key": "different-key"}
    first = ok(api.post("/api/ingest-transaction", json=body))
    assert first["status"] == "case_created"
    assert ok(api.post("/api/ingest-transaction", json=body))["status"] == "duplicate_ignored"
    assert api.post("/api/ingest-transaction", json={**body, "amount": 23}).status_code == 409
    assert test_db.execute("SELECT count(*) FROM cases WHERE transaction_id='LEDGER-1'").fetchone()[0] == 1
    assert test_db.execute("SELECT case_id FROM transactions WHERE transaction_id='LEDGER-1'").fetchone()[0] == first["case_id"]


def test_candidate_training_keeps_same_step_together_and_preserves_app_model(tmp_path):
    from train_enhanced_model import prepare_split, train_candidate
    rows = [{"step": step, "nameOrig": "a", "nameDest": str(i), "amount": 500 * (i + 1),
             "type": "TRANSFER", "isFraud": i % 2, "isFlaggedFraud": i % 2}
            for step in range(10, 0, -1) for i in range(8)]
    frame = pd.DataFrame(rows)
    features, labels, train = prepare_split(frame)
    assert "isFraud" not in features and not features.isFlaggedFraud.any()
    assert features.loc[train, "step"].max() < features.loc[~train, "step"].min()
    assert labels[~train].sum() == 8
    model = app_state.model
    result = train_candidate(frame, tmp_path / "candidate")
    assert result["test_rows"] == 16 and result["train_rows"] == 64
    assert (tmp_path / "candidate" / "model_metadata.json").is_file()
    assert app_state.model is model


def test_case_search_and_report_filters_apply_before_pagination(api):
    headers = login(api)
    match = ok(api.get("/api/cases/?search=txn-str-01&limit=1", headers=headers))
    assert match["total"] == 1 and match["cases"][0]["case_id"] == CASE
    assert not ok(api.get("/api/cases/?search=txn-str-01&offset=1", headers=headers))["cases"]
    reports = "/api/cases/?search=txn-str-01&has_report=true"
    assert ok(api.get(reports, headers=headers))["total"] == 0
    ok(api.post(f"/api/investigate/{CASE}", headers=headers))
    assert ok(api.get(reports, headers=headers))["total"] == 1
    assert api.get("/api/cases/?offset=-1", headers=headers).status_code == 422
