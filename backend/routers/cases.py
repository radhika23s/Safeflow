"""
Cases Router — /api/cases
==========================
CRUD for investigation cases.
Cases are created automatically when an alert fires,
and closed when an analyst makes a decision.
"""

import uuid
import json
from routers.score import score_stored
import sqlite3
from datetime import datetime
from typing import Optional, List
from fastapi import APIRouter, HTTPException, Depends, Query
from pydantic import BaseModel

from database import get_db, log_audit, init_db
from auth import CurrentUser, current_user, require_roles, require_permissions, has_permission
from regulatory import REGULATORY_CLAUSES, extract_cited_clauses
from state import app_state

router = APIRouter(dependencies=[Depends(current_user)])

# Initialize tables on import
init_db()

_VALID_STATUSES = {"OPEN", "MONITORING", "ESCALATED", "CLOSED"}


# ── Pydantic Models ────────────────────────────────────────────────────────────
class CaseCreate(BaseModel):
    transaction_id: str
    risk_score: float
    risk_band: str
    recommended_action: str
    investigation_data: Optional[dict] = None


class CaseDecision(BaseModel):
    decision: str  # APPROVE_BLOCK | APPROVE_FLAG | DISMISS | ESCALATE
    notes: Optional[str] = ""


# Permission required for each decision — mirrors the Three-Lines-of-Defense RBAC
# matrix defined in auth.py (single source of truth).
_DECISION_PERMISSION = {
    "APPROVE_BLOCK": "case.decide_block",
    "RETURN": "case.decide_block",
    "APPROVE_FLAG": "case.decide_flag",
    "DISMISS": "case.decide_dismiss",
    "ESCALATE": "case.decide_escalate",
}


class CaseUpdate(BaseModel):
    status: Optional[str] = None
    investigation_report: Optional[str] = None
    str_draft: Optional[str] = None


# ── Helper ────────────────────────────────────────────────────────────────────
def row_to_dict(row) -> dict:
    return dict(row) if row else None


# ── Endpoints ─────────────────────────────────────────────────────────────────
@router.get("/")
async def list_cases(
    status: Optional[str] = None,
    risk_band: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    search: str = Query(default="", max_length=160),
    has_report: bool = False,
    conn: sqlite3.Connection = Depends(get_db),
    _: CurrentUser = Depends(current_user),
):
    """List all cases with optional filters. Used by the Case Queue dashboard."""
    query = " FROM cases"
    params: list = []
    wheres: list[str] = []

    if status:
        if status not in _VALID_STATUSES:
            raise HTTPException(400, f"Invalid status filter. Must be one of: {sorted(_VALID_STATUSES)}")
        wheres.append("status = ?")
        params.append(status)
    if risk_band:
        wheres.append("risk_band = ?")
        params.append(risk_band)

    if search.strip():
        wheres.append("""(instr(lower(case_id), lower(?)) > 0 OR
                         instr(lower(transaction_id), lower(?)) > 0 OR
                         instr(lower(recommended_action), lower(?)) > 0)""")
        params.extend([search.strip()] * 3)
    if has_report:
        wheres.append("(COALESCE(str_draft, '') != '' OR COALESCE(investigation_report, '') != '')")

    if wheres:
        query += " WHERE " + " AND ".join(wheres)

    total = conn.execute("SELECT COUNT(*)" + query, params).fetchone()[0]
    query += " ORDER BY COALESCE(updated_at, opened_at) DESC, opened_at DESC, case_id DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    rows = conn.execute("SELECT *" + query, params).fetchall()

    return {
        "cases": [row_to_dict(r) for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/", status_code=201)
async def create_case(
    body: CaseCreate,
    user: CurrentUser = Depends(require_roles("investigator", "manager", "administrator")),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Create a new investigation case from an alert."""
    case_id = f"FC-{datetime.utcnow().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
    now = datetime.utcnow().isoformat()

    # Validate transaction exists
    transaction = conn.execute(
        "SELECT 1 FROM transactions WHERE transaction_id = ?", (body.transaction_id,)
    ).fetchone()
    if not transaction:
        raise HTTPException(422, "transaction_id must reference an existing transaction")

    # Idempotency: reject duplicate case for same transaction
    existing = conn.execute(
        "SELECT case_id FROM cases WHERE transaction_id = ?", (body.transaction_id,)
    ).fetchone()
    if existing:
        raise HTTPException(409, f"Case already exists for transaction: {existing['case_id']}")

    if body.risk_band not in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}:
        raise HTTPException(422, "risk_band must be LOW, MEDIUM, HIGH, or CRITICAL")

    conn.execute(
        """INSERT INTO cases
          (case_id, transaction_id, status, risk_score, risk_band,
           recommended_action, analyst_id, opened_at, updated_at)
          VALUES (?,?,?,?,?,?,?,?,?)""",
        (
            case_id, body.transaction_id, "OPEN",
            body.risk_score, body.risk_band, body.recommended_action,
            user.email, now, now,
        ),
    )
    conn.commit()

    log_audit(conn, case_id, "CASE_OPENED", actor=user.email,
              details=f"risk_score={body.risk_score}, band={body.risk_band}")

    return {"case_id": case_id, "status": "OPEN", "opened_at": now}


@router.get("/stats/summary")
async def case_stats(
    conn: sqlite3.Connection = Depends(get_db),
    _: CurrentUser = Depends(current_user),
):
    """Dashboard stats — case counts by status and risk band."""
    by_status = conn.execute(
        "SELECT status, COUNT(*) as count FROM cases GROUP BY status"
    ).fetchall()
    by_band = conn.execute(
        "SELECT risk_band, COUNT(*) as count FROM cases GROUP BY risk_band"
    ).fetchall()
    total = conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0]

    return {
        "total": total,
        "by_status": [dict(r) for r in by_status],
        "by_band": [dict(r) for r in by_band],
    }


@router.get("/reviews/pending")
def pending_reviews(conn=Depends(get_db), user=Depends(require_roles("manager"))):
    rows = conn.execute("""
        SELECT c.case_id, c.risk_score, c.risk_band, c.recommended_action,
               r.maker_name, r.notes, r.requested_at
        FROM case_requests r JOIN cases c USING (case_id)
        WHERE c.status='ESCALATED' ORDER BY r.requested_at
    """).fetchall()
    return {"cases": [dict(row) for row in rows]}


@router.get("/{case_id}")
async def get_case(
    case_id: str,
    conn: sqlite3.Connection = Depends(get_db),
    _: CurrentUser = Depends(current_user),
):
    """Get full case details including linked transaction."""
    clean_id = case_id.strip().replace(" ", "-")
    case = conn.execute(
        "SELECT * FROM cases WHERE case_id = ? OR case_id = ?", (case_id, clean_id)
    ).fetchone()

    if not case:
        raise HTTPException(404, f"Case {case_id} not found")

    case_dict = row_to_dict(case)

    # Attach transaction data
    txn = conn.execute(
        "SELECT * FROM transactions WHERE transaction_id = ?",
        (case_dict["transaction_id"],),
    ).fetchone()
    case_dict["transaction"] = row_to_dict(txn)

    # Attach sender customer
    if txn and txn["sender_id"]:
        sender = conn.execute(
            "SELECT * FROM customers WHERE customer_id = ?", (txn["sender_id"],)
        ).fetchone()
        case_dict["sender"] = row_to_dict(sender)

    # Attach receiver customer
    if txn and txn["receiver_id"]:
        receiver = conn.execute(
            "SELECT * FROM customers WHERE customer_id = ?", (txn["receiver_id"],)
        ).fetchone()
        case_dict["receiver"] = row_to_dict(receiver)

    # Attach Phase 4 Compliance Traceability & Counterfactual
    case_dict["regulatory_clauses"] = REGULATORY_CLAUSES
    full_text = f"{case_dict.get('investigation_report') or ''} {case_dict.get('str_draft') or ''}"
    case_dict["cited_clauses"] = extract_cited_clauses(full_text)

    snapshot = conn.execute("SELECT payload FROM case_scoring WHERE case_id=?", (case["case_id"],)).fetchone()
    case_dict.update(ml_risk_score=None, ml_risk_band=None, model_probability=None,
                     top_factors=[], rule_adjustments=[])
    if snapshot:
        case_dict.update(json.loads(snapshot["payload"]))
    elif txn and app_state.model is not None:
        score = score_stored(txn, conn)
        for key in ("ml_risk_score", "ml_risk_band", "model_probability", "top_factors", "counterfactual"):
            case_dict[key] = score[key]
    pending = conn.execute("SELECT maker_name, notes, requested_at FROM case_requests WHERE case_id=?",
                           (case["case_id"],)).fetchone()
    case_dict["pending_review"] = row_to_dict(pending)
    return case_dict


@router.post("/{case_id}/decision")
async def submit_decision(
    case_id: str,
    body: CaseDecision,
    user: CurrentUser = Depends(require_roles("manager", "administrator", "investigator")),
    conn: sqlite3.Connection = Depends(get_db),
):
    """
    Analyst submits a decision on a case.
    analyst_id is derived from the authenticated user — never accepted from client input.

    RBAC (Three Lines of Defense, matrix in auth.py):
      - investigator : FLAG / DISMISS / ESCALATE only — no account freezing (maker)
      - manager      : full sign-off authority incl. APPROVE_BLOCK (checker)
      - administrator: view/audit only — decision attempts are rejected and audited
    """
    decision = (body.decision or "").strip().upper()
    required_perm = _DECISION_PERMISSION.get(decision)

    if required_perm is None:
        raise HTTPException(400, f"Invalid decision '{body.decision}'. Must be one of: {sorted(_DECISION_PERMISSION)}")

    # ── RBAC gate: reject before existence check so unauthorized roles can't
    # probe which case IDs exist. Matrix lives in auth.py (single source of truth).
    if not has_permission(user.role, required_perm):
        if user.role == "administrator":
            detail = (
                "Administrator (3rd Line) has zero case-decision authority — independent "
                "governance requires separation from case verdicts. Decisions belong to "
                "Investigators (1st Line) and Managers (2nd Line)."
            )
        elif decision == "APPROVE_BLOCK":
            detail = (
                "RBI Maker-Checker Policy: Account freezing (Block & Report) requires "
                "independent Manager authorization (2nd Line). Investigators (1st Line) "
                "may Flag, Dismiss false positives, or Escalate."
            )
        else:
            detail = f"Your role '{user.role}' is not authorized to submit decision '{decision}'."
        clean_id = case_id.strip().replace(" ", "-")
        existing = conn.execute(
            "SELECT case_id FROM cases WHERE case_id = ? OR case_id = ?", (case_id, clean_id)
        ).fetchone()
        if existing:
            log_audit(conn, existing["case_id"], "DECISION_DENIED", actor=user.email,
                      details=f"role={user.role}, attempted={decision}, reason=insufficient_permission")
            conn.commit()
        raise HTTPException(403, detail)

    clean_id = case_id.strip().replace(" ", "-")
    conn.execute("BEGIN IMMEDIATE")
    case = conn.execute(
        "SELECT * FROM cases WHERE case_id = ? OR case_id = ?", (case_id, clean_id)
    ).fetchone()
    if not case:
        raise HTTPException(404, f"Case {case_id} not found")

    actual_case_id = dict(case)["case_id"]

    now = datetime.utcnow().isoformat()
    request = conn.execute("SELECT * FROM case_requests WHERE case_id=?", (actual_case_id,)).fetchone()
    if case["status"] == "CLOSED":
        raise HTTPException(409, "This case is closed.")
    if decision == "ESCALATE":
        if user.role != "investigator":
            raise HTTPException(403, "An investigator must submit the request.")
        if request:
            raise HTTPException(409, "Already awaiting manager review.")
        conn.execute("INSERT INTO case_requests VALUES (?,?,?,?,?)",
                     (actual_case_id, user.user_id, user.name, body.notes or "", now))
    elif decision in {"APPROVE_BLOCK", "RETURN"}:
        if not request or case["status"] != "ESCALATED":
            raise HTTPException(409, "No pending investigator request.")
        if request["maker_id"] == user.user_id:
            raise HTTPException(403, "A different reviewer is required.")
        conn.execute("DELETE FROM case_requests WHERE case_id=?", (actual_case_id,))
    elif request:
        raise HTTPException(409, "The manager must approve or return this request.")
    status = {
        "RETURN": "OPEN",
        "APPROVE_BLOCK": "CLOSED",
        "APPROVE_FLAG": "MONITORING",
        "DISMISS": "CLOSED",
        "ESCALATE": "ESCALATED",
    }[decision]

    conn.execute(
        """UPDATE cases
        SET analyst_id=?, analyst_decision=?, analyst_notes=?,
            status=?, updated_at=?, closed_at=?
        WHERE case_id=?""",
        (
            user.email, decision, body.notes,
            status, now, now if status == "CLOSED" else None,
            actual_case_id,
        ),
    )
    log_audit(conn, actual_case_id, "ANALYST_DECISION",
              actor=user.email,
              details=f"decision={decision}, role={user.role}, notes={body.notes}")

    return {
        "case_id": actual_case_id,
        "decision": decision,
        "status": status,
        "decided_at": now,
        "role": user.role,
    }


@router.patch("/{case_id}")
async def update_case(
    case_id: str,
    body: CaseUpdate,
    user: CurrentUser = Depends(require_permissions("case.update")),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Update case fields (report, STR draft, status). Uses `is not None` to allow clearing fields."""
    clean_id = case_id.strip().replace(" ", "-")
    conn.execute("BEGIN IMMEDIATE")
    case = conn.execute(
        "SELECT * FROM cases WHERE case_id = ? OR case_id = ?", (case_id, clean_id)
    ).fetchone()
    if not case:
        raise HTTPException(404, f"Case {case_id} not found")

    actual_case_id = dict(case)["case_id"]

    updates: list[str] = []
    params: list = []

    if body.status is not None:
        if body.status not in _VALID_STATUSES:
            raise HTTPException(422, f"Invalid status. Must be one of: {sorted(_VALID_STATUSES)}")
        if body.status == "ESCALATED" or conn.execute(
            "SELECT 1 FROM case_requests WHERE case_id=?", (actual_case_id,)
        ).fetchone():
            raise HTTPException(409, "Use the case decision workflow.")
        updates.append("status = ?")
        params.append(body.status)
    if body.investigation_report is not None:
        updates.append("investigation_report = ?")
        params.append(body.investigation_report)
    if body.str_draft is not None:
        updates.append("str_draft = ?")
        params.append(body.str_draft)

    if not updates:
        raise HTTPException(400, "No fields to update")

    updates.append("updated_at = ?")
    params.append(datetime.utcnow().isoformat())
    params.append(actual_case_id)

    conn.execute(f"UPDATE cases SET {', '.join(updates)} WHERE case_id = ?", params)
    conn.commit()

    log_audit(conn, actual_case_id, "CASE_UPDATED", actor=user.email,
              details=f"Updated fields: {[u.split(' =')[0] for u in updates[:-1]]}")

    return {"case_id": actual_case_id, "updated": True}
