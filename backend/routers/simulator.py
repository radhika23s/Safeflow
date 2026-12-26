"""Bank simulator with local SQLite and optional MongoDB demo ledgers."""
import json
import simulator_store
from routers.graph import build_case_graph
from insider_risk import persist_insider_alerts
from routers.score import apply_context, save_scores, score_stored

import os
import uuid
import datetime
import sqlite3
from typing import Optional, List, Any
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

try:
    import certifi
    from pymongo import MongoClient
    from bson import ObjectId
    PYMONGO_AVAILABLE = True
except ImportError:
    certifi = None
    MongoClient = None
    ObjectId = object
    PYMONGO_AVAILABLE = False

from database import get_db, log_audit
from routers.ingest import _derive_step

router = APIRouter()

MONGO_URI = os.getenv("MONGO_URI", "").strip()
_mongo_client = None

def get_mongo_db():
    global _mongo_client
    if not MONGO_URI or not PYMONGO_AVAILABLE:
        raise HTTPException(
            status_code=503,
            detail="MongoDB client (pymongo) is not installed. Run: pip install pymongo certifi"
        )
    if _mongo_client is None:
        try:
            client = MongoClient(
                serverSelectionTimeoutMS=4000,
                host=MONGO_URI,
                tlsCAFile=certifi.where() if certifi else None,
                retryWrites=True,
                w="majority"
            )
            # Ping once to verify
            client.admin.command("ping")
            _mongo_client = client
            print("[SIMULATOR] MongoDB Atlas connected successfully!")
        except Exception as e:
            _mongo_client = None
            raise HTTPException(status_code=503, detail="MongoDB Atlas connection unavailable")
    return _mongo_client["banking_system"]


def compute_account_balance(db, account_id: ObjectId) -> float:
    """Calculates balance in real-time by summing credits and debits from MongoDB ledgers."""
    try:
        ledgers = list(db.ledgers.find({"account": account_id}))
        credits = sum(float(l.get("amount", 0)) for l in ledgers if l.get("type") == "credit")
        debits = sum(float(l.get("amount", 0)) for l in ledgers if l.get("type") == "debit")
        return credits - debits
    except Exception as e:
        raise HTTPException(503, "Balance unavailable") from e


# ─── Schemas ──────────────────────────────────────────────────────────────────

class SimulatorTransferRequest(BaseModel):
    from_account_id: str
    to_account_id: str
    amount: float = Field(gt=0, allow_inf_nan=False, le=1e10)
    channel: str = "IMPS"         # UPI | IMPS | NEFT | RTGS
    category: Optional[str] = "Transfer"
    idempotency_key: Optional[str] = None
    scenario: Optional[str] = None  # "A" (Drain) | "B" (Structuring) | "C" (Insider Structuring) | "MANUAL"
    step_number: Optional[int] = None
    processed_by: Optional[str] = None  # processing employee (Scenario C defaults to EMP-003)


class SimulatorAccount(BaseModel):
    id: str
    accountNumber: str
    name: str
    email: str
    bankName: str
    role: str
    balance: float
    status: str
    tag: str


# ─── Endpoints ────────────────────────────────────────────────────────────────

@router.get("/accounts", response_model=List[SimulatorAccount])
def get_simulator_accounts(conn=Depends(get_db)):
    if not MONGO_URI:
        return simulator_store.accounts(conn)
    """
    Returns live accounts directly from MongoDB Atlas with dynamically computed balances.
    """
    db = get_mongo_db()
    
    # Well-known mapping of roles and bank metadata for demo accounts
    meta_map = {
        "demo@safeflow.com": {
            "name": "Vikram Malhotra (Demo Trader)",
            "bank": "HDFC Bank · Indiranagar",
            "role": "VICTIM",
            "tag": "Victim Origin",
        },
        "mule@safeflow.ai": {
            "name": "Mule Alpha (Layer 1 Intermediary)",
            "bank": "Kotak Mahindra · Bandra",
            "role": "MULE_INTERMEDIARY",
            "tag": "Conduit Mule",
        },
        "sender_1c088a@test.com": {
            "name": "Mule Beta (Layer 1 Intermediary)",
            "bank": "State Bank of India · Pune",
            "role": "MULE_INTERMEDIARY",
            "tag": "Conduit Mule",
        },
        "digvijayb044@gmail.com": {
            "name": "Mule Gamma (Layer 2 Cashout)",
            "bank": "Axis Bank · Kolkata",
            "role": "MULE_CASHOUT",
            "tag": "Cashout Mule",
        },
        "test@gmail.com": {
            "name": "Mule Delta (Layer 2 Cashout)",
            "bank": "ICICI Bank · Cyber City",
            "role": "MULE_CASHOUT",
            "tag": "Cashout Mule",
        },
    }

    accounts_list = []
    try:
        raw_accounts = list(db.accounts.find({}))
        for acc in raw_accounts:
            user_doc = db.users.find_one({"_id": acc.get("user")})
            email = user_doc.get("email", "") if user_doc else ""
            meta = meta_map.get(email, {
                "name": user_doc.get("name", "Account Holder") if user_doc else "Account Holder",
                "bank": "Apex National Bank",
                "role": "RETAIL",
                "tag": "Standard Retail",
            })
            
            bal = compute_account_balance(db, acc["_id"])
            
            accounts_list.append(
                SimulatorAccount(
                    id=str(acc["_id"]),
                    accountNumber=f"{meta['bank'].split()[0]}-{str(acc['_id'])[-8:].upper()}",
                    name=meta["name"],
                    email=email,
                    bankName=meta["bank"],
                    role=meta["role"],
                    balance=round(bal, 2),
                    status=acc.get("status", "active"),
                    tag=meta["tag"],
                )
            )
    except Exception as e:
        raise HTTPException(503, "Simulator accounts unavailable") from e

    return accounts_list


@router.post("/transfer")
def execute_simulator_transfer(
    req: SimulatorTransferRequest,
    conn: sqlite3.Connection = Depends(get_db),
):
    if req.from_account_id == req.to_account_id:
        raise HTTPException(422, "Choose a different recipient.")
    paise = round(req.amount * 100)
    if paise <= 0 or paise / 100 != req.amount:
        raise HTTPException(422, "Use no more than two decimal places.")
    conn.execute("BEGIN IMMEDIATE")
    key = req.idempotency_key or str(uuid.uuid4())
    request_json = req.model_dump_json()
    prior = conn.execute("SELECT * FROM simulator_receipts WHERE request_key=?", (key,)).fetchone()
    if prior:
        if prior["request_json"] != request_json:
            raise HTTPException(409, "This transfer reference is already in use.")
        return json.loads(prior["response_json"])

    source, dest = req.from_account_id, req.to_account_id
    now = datetime.datetime.now(datetime.timezone.utc)
    stamp = now.isoformat()
    if not MONGO_URI:
        accts = {a["id"]: a for a in simulator_store.accounts(conn)}
        if source not in accts or dest not in accts:
            raise HTTPException(404, "Account not found.")
        sender, recipient = accts[source], accts[dest]
        txid = "SIM-" + uuid.uuid4().hex
    else:
        db = get_mongo_db()
        try:
            a, b = ObjectId(source), ObjectId(dest)
        except Exception as exc:
            raise HTTPException(400, "Invalid account ID.") from exc
        def fetch_account(oid):
            row = db.accounts.find_one({"_id": oid})
            if not row:
                raise HTTPException(404, "Account not found.")
            return dict(balance=compute_account_balance(db, oid),
                        accountNumber=row.get("accountNumber") or str(oid),
                        name=row.get("accountHolderName") or "Demo customer")
        sender, recipient = fetch_account(a), fetch_account(b)
        oid = ObjectId()
        txid = str(oid)
    if sender["balance"] < req.amount:
        raise HTTPException(400, "Insufficient funds.")
    debit = round(sender["balance"] - req.amount, 2)
    credit = round(recipient["balance"] + req.amount, 2)
    kind = "PAYMENT" if recipient.get("role") == "MERCHANT" or (
        req.scenario == "A" and req.step_number in (1, 2)) else "TRANSFER"
    for identifier, acct in ((source, sender), (dest, recipient)):
        conn.execute("""INSERT OR IGNORE INTO customers(customer_id,account_id,name,bank,created_at)
                        VALUES (?,?,?,?,?)""",
                     (identifier, acct["accountNumber"], acct["name"], "Demo", stamp))
    conn.execute("""INSERT INTO transactions (
        transaction_id,sender_id,sender_account,receiver_id,receiver_account,
        amount,channel,step,type,old_balance_orig,new_balance_orig,old_balance_dest,
        new_balance_dest,timestamp,scenario_type,processed_by)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (txid, source, sender["accountNumber"], dest, recipient["accountNumber"],
         req.amount,req.channel,_derive_step(stamp),kind,sender["balance"],debit,
         recipient["balance"],credit,stamp,req.category or "Transfer",
         req.processed_by or ("EMP-003" if req.scenario == "C" else None)))
    tx = dict(conn.execute("SELECT * FROM transactions WHERE transaction_id=?", (txid,)).fetchone())
    score = score_stored(tx, conn)
    case_id = f"FC-{now:%Y%m%d}-{uuid.uuid4().hex[:10].upper()}"
    graph = build_case_graph(conn, tx, case_id)
    apply_context(score, graph["network_risk"], req.amount)
    if score["risk_band"] in ("HIGH", "CRITICAL"):
        conn.execute("""INSERT INTO cases (
            case_id,transaction_id,status,risk_score,risk_band,recommended_action,opened_at,updated_at)
            VALUES (?,?,'OPEN',?,?,?,?,?)""",
            (case_id, txid, score["risk_score"], score["risk_band"], score["recommended_action"], stamp, stamp))
        save_scores(conn, case_id, score)
        persist_insider_alerts(conn, graph["insider_alerts"], case_id, commit=False)
        conn.execute("""INSERT INTO audit_log(case_id,action,actor,details,timestamp)
            VALUES (?,'TRANSACTION_INTERCEPTED','Simulator',?,?)""", (case_id, txid, stamp))
    else:
        case_id = None
    conn.execute("UPDATE transactions SET case_id=?, severity=?, alert_triggered=? WHERE transaction_id=?",
                 (case_id, score["risk_band"], int(case_id is not None), txid))

    if not MONGO_URI:
        conn.executemany("INSERT INTO demo_entries VALUES (?,?,?)",
                         [(txid,source,-paise), (txid,dest,paise)])
    else:
        record = dict(createdAt=now, updatedAt=now)
        with db.client.start_session() as session, session.start_transaction():
            db.transactions.insert_one(dict(record, _id=oid, fromAccount=a, toAccount=b, amount=req.amount,
                status="completed", idempotencyKey=key, channel=req.channel, category=req.category), session=session)
            db.ledgers.insert_many([dict(record, account=account, amount=req.amount, transaction=oid, type=side)
                                    for account,side in ((a,"debit"),(b,"credit"))], session=session)
    response = dict(status="completed", transaction_id=txid, amount=req.amount, channel=req.channel,
                    ml_risk_score=score["ml_risk_score"], ml_risk_band=score["ml_risk_band"],
                    network_risk=graph["network_risk"], composite_risk_score=score["risk_score"],
                    composite_risk_band=score["risk_band"], recommended_action=score["recommended_action"],
                    case_id=case_id, sender_balance_after=debit, receiver_balance_after=credit,
                    timestamp=now.strftime("%H:%M:%S UTC"))
    conn.execute("INSERT INTO simulator_receipts VALUES (?,?,?)", (key,request_json,json.dumps(response)))
    conn.commit()
    return response


@router.get("/passbook")
def get_simulator_passbook(conn=Depends(get_db)):
    if not MONGO_URI:
        return simulator_store.passbook(conn)
    """
    Fetches the latest 20 real transactions from MongoDB Atlas with populated user names.
    """
    db = get_mongo_db()
    entries = []
    try:
        txns = list(db.transactions.find({}).sort("createdAt", -1).limit(20))
        for t in txns:
            from_acc = db.accounts.find_one({"_id": t.get("fromAccount")})
            to_acc = db.accounts.find_one({"_id": t.get("toAccount")})
            from_user = db.users.find_one({"_id": from_acc.get("user")}) if from_acc else None
            to_user = db.users.find_one({"_id": to_acc.get("user")}) if to_acc else None

            created = t.get("createdAt")
            if isinstance(created, datetime.datetime):
                time_str = created.strftime("%I:%M:%S %p")
            else:
                time_str = "Just now"

            amt = float(t.get("amount", 0))
            is_critical = amt >= 400000
            
            entries.append({
                "id": str(t["_id"]),
                "timestamp": time_str,
                "fromName": from_user.get("name", "Account Holder") if from_user else "Account Holder",
                "toName": to_user.get("name", "Beneficiary") if to_user else "Beneficiary",
                "amount": amt,
                "channel": t.get("channel", "IMPS"),
                "type": "DEBIT",
                "status": "FLAGGED_CRITICAL" if is_critical else "SETTLED",
                "category": t.get("category", "Transfer"),
            })
    except Exception as e:
        print(f"[SIMULATOR PASSBOOK ERROR] {e}")

    return entries


@router.post("/reset-balances")
def reset_simulator_balances(conn=Depends(get_db)):
    if not MONGO_URI:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM demo_entries")
        conn.commit()
        return {"status":"success","message":"Demo balances reset."}
    """
    Resets Demo Trader balance to ₹10,00,000 in MongoDB Atlas for a clean presentation run.
    """
    db = get_mongo_db()
    try:
        trader_user = db.users.find_one({"email": "demo@safeflow.com"})
        if trader_user:
            trader_acc = db.accounts.find_one({"user": trader_user["_id"]})
            if trader_acc:
                curr_bal = compute_account_balance(db, trader_acc["_id"])
                target_bal = 1000000.0
                diff = target_bal - curr_bal
                if abs(diff) > 0.01:
                    txn_id = ObjectId()
                    now = datetime.datetime.now(datetime.timezone.utc)
                    entry_type = "credit" if diff > 0 else "debit"
                    db.transactions.insert_one({
                        "_id": txn_id,
                        "fromAccount": trader_acc["_id"],
                        "toAccount": trader_acc["_id"],
                        "amount": abs(diff),
                        "status": "completed",
                        "idempotencyKey": f"RESET-{uuid.uuid4()}",
                        "channel": "SYSTEM_RESET",
                        "category": "Balance Reset",
                        "createdAt": now,
                        "updatedAt": now,
                        "__v": 0,
                    })
                    db.ledgers.insert_one({
                        "account": trader_acc["_id"],
                        "amount": abs(diff),
                        "transaction": txn_id,
                        "type": entry_type,
                        "createdAt": now,
                        "updatedAt": now,
                        "__v": 0,
                    })
        return {"status": "success", "message": "Demo Trader balance reset to ₹10,00,000 in MongoDB"}
    except Exception as e:
        raise HTTPException(503, "Balance reset unavailable.") from e
