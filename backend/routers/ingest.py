"""Accept a committed ledger transaction once and link any resulting case."""
import uuid
import sqlite3
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from database import get_db, log_audit
from routers.score import apply_context, save_scores, score_transaction
from routers.graph import build_case_graph
from transfer_windows import event_time

router = APIRouter()


class IncomingTransaction(BaseModel):
    """Payload sent by the Node.js ledger after a successful commit."""
    transaction_id: str = Field(min_length=1, max_length=256)
    sender_account_id: str
    receiver_account_id: str
    amount: float = Field(gt=0, allow_inf_nan=False)
    currency: str = "INR"
    channel: str = "IMPS"         # UPI | IMPS | NEFT | RTGS
    timestamp: str                 # ISO-8601 from ledger createdAt
    idempotency_key: str = Field(min_length=1, max_length=256)
    # Optional enrichment — ledger may not have balance data
    sender_balance_before: Optional[float] = 0.0
    sender_balance_after: Optional[float] = 0.0
    receiver_balance_before: Optional[float] = 0.0
    receiver_balance_after: Optional[float] = 0.0


def _derive_step(timestamp_str: str) -> int:
    """
    Convert ISO-8601 timestamp to a PaySim-compatible 'step' (hour index).
    PaySim step = hours elapsed; we use total hours since epoch mod 744 (31 days).
    """
    dt = event_time(timestamp_str)
    if dt is None:
        raise HTTPException(422, "Invalid transaction timestamp.")
    return int(dt.timestamp() // 3600) % 744


def _build_score_input(txn: IncomingTransaction) -> dict:
    """
    Map ledger transaction fields to the format expected by score_transaction().
    Uses safe defaults for fields the ledger doesn't know (balance data).
    Uses `is not None` (not `or`) so legitimate 0-balance values are preserved.
    """
    step = _derive_step(txn.timestamp)
    return {
        "transaction_id": txn.transaction_id,
        "step": step,
        "type": "TRANSFER",          # ledger transactions are all transfers
        "amount": txn.amount,
        "nameOrig": txn.sender_account_id,
        "oldbalanceOrg": txn.sender_balance_before if txn.sender_balance_before is not None else 0.0,
        "newbalanceOrig": txn.sender_balance_after if txn.sender_balance_after is not None else 0.0,
        "nameDest": txn.receiver_account_id,
        "oldbalanceDest": txn.receiver_balance_before if txn.receiver_balance_before is not None else 0.0,
        "newbalanceDest": txn.receiver_balance_after if txn.receiver_balance_after is not None else 0.0,
        "is_new_payee": False,
        "is_vpn": False,
        "location_city": "Unknown",
        "device_id": None,
        "ip_address": None,
        "scenario_type": "LIVE",
        "fraud_reason": None,
    }


def _insert_transaction(txn: IncomingTransaction, score: dict, conn: sqlite3.Connection):
    """Persist the transaction to SQLite transactions table."""
    now = datetime.utcnow().isoformat()
    conn.execute(
        """
        INSERT INTO transactions (
            transaction_id, sender_id, sender_account, receiver_id, receiver_account,
            amount, channel, step, type,
            old_balance_orig, new_balance_orig,
            old_balance_dest, new_balance_dest,
            timestamp, is_fraud, alert_triggered, scenario_type, severity
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            txn.transaction_id,
            txn.sender_account_id,   # use account id as sender_id for live txns
            txn.sender_account_id,
            txn.receiver_account_id,
            txn.receiver_account_id,
            txn.amount,
            txn.channel,
            _derive_step(txn.timestamp),
            "TRANSFER",
            txn.sender_balance_before or 0.0,
            txn.sender_balance_after or 0.0,
            txn.receiver_balance_before or 0.0,
            txn.receiver_balance_after or 0.0,
            txn.timestamp,
            0,      # is_fraud: unknown at ingest time (model will score it)
            int(score["risk_band"] in ("HIGH", "CRITICAL")),
            "LIVE",
            score["risk_band"],
        )
    )


def _create_case(txn: IncomingTransaction, score: dict, conn: sqlite3.Connection) -> str:
    """
    Create an investigation case — exact same path as seed data case creation.
    Returns the new case_id.
    """
    case_id = f"FC-{datetime.utcnow().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
    now = datetime.utcnow().isoformat()

    conn.execute(
        """
        INSERT INTO cases (
            case_id, transaction_id, status, risk_score, risk_band,
            recommended_action, opened_at, updated_at
        ) VALUES (?, ?, 'OPEN', ?, ?, ?, ?, ?)
        """,
        (
            case_id,
            txn.transaction_id,
            score["risk_score"],
            score["risk_band"],
            score["recommended_action"],
            now,
            now,
        )
    )

    conn.execute("UPDATE transactions SET case_id=?, severity=?, alert_triggered=1 WHERE transaction_id=?",
                 (case_id, score["risk_band"], txn.transaction_id))
    save_scores(conn, case_id, score)
    # Immutable audit entry
    log_audit(
        conn,
        case_id=case_id,
        action="CASE_AUTO_CREATED",
        actor="SYSTEM:ingest",
        details=(
            f"Live transaction ingested from ledger. "
            f"Amount: {txn.amount} {txn.currency}. "
            f"Risk: {score['risk_score']:.1f} ({score['risk_band']}). "
            f"Channel: {txn.channel}. "
            f"Recommended: {score['recommended_action']}."
        ),
    )

    return case_id


@router.post("/ingest-transaction")
def ingest_transaction(txn: IncomingTransaction, conn: sqlite3.Connection = Depends(get_db)):
    conn.execute("BEGIN IMMEDIATE")
    prior = conn.execute("""SELECT * FROM ledger_receipts
        WHERE request_key=? OR transaction_id=?""", (txn.idempotency_key, txn.transaction_id)).fetchone()
    if prior:
        if prior["payload"] != txn.model_dump_json():
            raise HTTPException(409, "Transaction reference already used for another payment.")
        return {"status": "duplicate_ignored", "idempotency_key": txn.idempotency_key,
                "transaction_id": txn.transaction_id}
    if conn.execute("SELECT 1 FROM transactions WHERE transaction_id=?", (txn.transaction_id,)).fetchone():
        raise HTTPException(409, "Transaction already exists.")

    score = score_transaction({**_build_score_input(txn), "timestamp": txn.timestamp}, conn)
    _insert_transaction(txn, score, conn)
    stored = conn.execute("SELECT * FROM transactions WHERE transaction_id=?", (txn.transaction_id,)).fetchone()
    graph = build_case_graph(conn, dict(stored), None)
    apply_context(score, graph["network_risk"], txn.amount)
    conn.execute("INSERT INTO ledger_receipts VALUES(?,?,?)",
                 (txn.idempotency_key, txn.transaction_id, txn.model_dump_json()))
    case_id = None
    if score["risk_band"] in ("HIGH", "CRITICAL"):
        case_id = _create_case(txn, score, conn)
    conn.commit()
    return {
        "status": "case_created" if case_id else "scored_no_case",
        "case_id": case_id, "transaction_id": txn.transaction_id,
        "risk_score": score["risk_score"], "ml_risk_score": score["ml_risk_score"],
        "risk_band": score["risk_band"], "recommended_action": score["recommended_action"],
    }
