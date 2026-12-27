"""
Score Router — /api/score
=========================
Single entry point for fraud risk scoring with centralized severity overrides.

This is Agent 1 in the 4-agent pipeline. All scoring flows (direct score
and investigation) MUST go through the functions here to ensure consistency.
"""

import math
import json
from datetime import datetime, timezone
from database import get_db
import shap
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from typing import Optional


from auth import current_user, CurrentUser
from features import IMPORT_FEATURES, FEATURE_COLS, TYPE_MAP, engineer_features, account_history
from state import app_state
from counterfactual import generate_counterfactual

router = APIRouter(dependencies=[Depends(current_user)])


# ── Centralized severity override configuration ─────────────────────────────
# Both /score/analyze and /investigate must use this single source of truth.
SEVERITY_OVERRIDES = {
    "CRITICAL": {"floor": 0.85, "label": "CRITICAL alert floor applied (85%)"},
    "HIGH":     {"floor": 0.68, "label": "HIGH alert floor applied (68%)"},
}


# ── Request / Response schemas ──────────────────────────────────────────────

class TransactionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transaction_id:   str = Field(min_length=1, max_length=128)
    timestamp:        Optional[datetime] = None
    step:             int = Field(default=1, ge=0)
    type:             str = "TRANSFER"
    amount:           float = Field(ge=0, allow_inf_nan=False)
    nameOrig:         str = "UNKNOWN"
    oldbalanceOrg:    float = Field(default=0.0, ge=0, allow_inf_nan=False)
    newbalanceOrig:   float = Field(default=0.0, ge=0, allow_inf_nan=False)
    nameDest:         str = "UNKNOWN"
    oldbalanceDest:   float = Field(default=0.0, ge=0, allow_inf_nan=False)
    newbalanceDest:   float = Field(default=0.0, ge=0, allow_inf_nan=False)
    is_new_payee:     Optional[bool] = False
    is_vpn:           Optional[bool] = False
    location_city:    Optional[str]  = "Unknown"
    device_id:        Optional[str]  = None
    ip_address:       Optional[str]  = None
    scenario_type:    Optional[str]  = None
    fraud_reason:     Optional[str]  = None


class ScoreResponse(BaseModel):
    transaction_id: str
    ml_risk_score: float
    ml_risk_band: str
    risk_score: float
    risk_band: str
    model_probability: float
    probability: float
    recommended_action: str
    top_factors: list
    shap_values: dict
    rule_adjustments: list
    model_version: str
    counterfactual: Optional[dict] = None


# ── Internal helpers ────────────────────────────────────────────────────────

def _engineer(txn: dict) -> pd.DataFrame:
    """Engineer the canonical 14 features for the fraud model."""
    metadata = app_state.metadata or {}
    thresholds = metadata.get("feature_thresholds")
    return engineer_features(pd.DataFrame([txn]), thresholds=thresholds)


def _validate_transaction_input(txn: dict) -> dict:
    """Validate and sanitize transaction inputs before scoring."""
    amount = txn.get("amount", 0)
    if not math.isfinite(amount) or amount < 0:
        raise HTTPException(422, "Transaction amount must be a finite, non-negative number.")

    # Validate numeric balances if provided
    for field in ["oldbalanceOrg", "newbalanceOrig", "oldbalanceDest", "newbalanceDest"]:
        if field in txn and txn[field] is not None:
            val = txn.get(field, 0)
            if not math.isfinite(val) or val < 0:
                raise HTTPException(422, f"Field '{field}' must be a finite, non-negative number.")

    return txn


def _apply_severity_override(proba: float, severity: str | None) -> tuple[float, str | None]:
    """Apply centralized severity floor. Returns (new_proba, adjustment_label_or_None)."""
    if severity and severity in SEVERITY_OVERRIDES:
        cfg = SEVERITY_OVERRIDES[severity]
        if proba < cfg["floor"]:
            return cfg["floor"], cfg["label"]
    return proba, None


def _band_from_proba(proba: float) -> str:
    """Map model probability to the app’s review bands."""
    if proba < 0.20:
        return "LOW"
    elif proba < 0.50:
        return "MEDIUM"
    elif proba < 0.80:
        return "HIGH"
    else:
        return "CRITICAL"


def _action_from_band(band: str) -> str:
    return {"LOW": "ALLOW", "MEDIUM": "MONITOR", "HIGH": "FLAG", "CRITICAL": "BLOCK"}.get(band, "MONITOR")


def score_transaction(transaction: dict, conn=None) -> dict:
    """
    scoreAgent: Run fraud risk scoring on a single transaction.
    Returns risk score 0-100 with SHAP feature attribution.

    This is the SINGLE scoring function used by both /score/analyze and /investigate.
    All severity overrides happen here — never duplicated elsewhere.
    """
    imported = transaction.get("scenario_type") == "FILE_IMPORT"
    model = app_state.import_model if imported else app_state.model
    if model is None:
        raise HTTPException(503, "Scoring model unavailable.")
    metadata = app_state.metadata or {}

    txn = _validate_transaction_input(transaction.copy())
    if conn is not None:
        txn.update(account_history(
            conn, txn.get("nameOrig"), txn.get("nameDest"),
            txn.get("timestamp") or datetime.now(timezone.utc).isoformat(),
            txn.get("transaction_id", ""),
        ))

    try:
        X = _engineer(txn)
        if imported:
            X = X[IMPORT_FEATURES]
    except (TypeError, ValueError) as e:
        raise HTTPException(422, f"Feature engineering failed: {str(e)}") from e

    # 1. Get raw model probability (before any override)
    model_probability = float(model.predict_proba(X)[0, 1])
    proba = model_probability

    # 2. Apply centralized severity override
    rule_adjustments: list[str] = []
    proba, override_label = _apply_severity_override(proba, txn.get("severity"))
    if override_label:
        rule_adjustments.append(override_label)

    # 3. SHAP explanation is always from the raw model (pre-override)
    #    This ensures the explanation reflects what the model actually learned,
    #    while the override is clearly flagged in rule_adjustments.
    explainer = shap.TreeExplainer(model)
    shap_vals = explainer.shap_values(X)[0]
    result = score_details(model_probability, shap_vals, metadata, proba, rule_adjustments, X.columns)
    if imported:
        result["review_signal"] = app_state.review_signal(model_probability, txn["type"])
    result["counterfactual"] = generate_counterfactual(X, model, model_probability, _band_from_proba)
    return result


def score_details(model_probability, shap_values, metadata, proba=None, rule_adjustments=None, columns=FEATURE_COLS):
    proba = model_probability if proba is None else proba
    band = _band_from_proba(proba)
    action = _action_from_band(band)
    shap_dict = {f: round(float(v), 4) for f, v in zip(columns, shap_values, strict=True)}

    feat_desc = metadata.get("feature_descriptions", {})
    top_factors = sorted(shap_dict.items(), key=lambda x: abs(x[1]), reverse=True)[:5]
    factors_out = [
        {
            "feature": k,
            "shap_value": v,
            "impact": "increases_risk" if v > 0 else "decreases_risk",
            "description": feat_desc.get(k, k),
        }
        for k, v in top_factors
    ]

    return {
        "ml_risk_score": round(model_probability * 100, 1),
        "ml_risk_band": _band_from_proba(model_probability),
        "risk_score": round(proba * 100, 1),
        "model_probability": round(model_probability, 4),
        "risk_band": band,
        "probability": round(proba, 4),
        "recommended_action": action,
        "top_factors": factors_out,
        "shap_values": shap_dict,
        "rule_adjustments": rule_adjustments or [],
        "counterfactual": None,
    }


def score_stored(txn, conn):
    row = dict(txn)
    return score_transaction({
        **row,
        "nameOrig": row.get("sender_account") or row.get("sender_id"),
        "nameDest": row.get("receiver_account") or row.get("receiver_id"),
        "step": row.get("step") or 0, "type": row.get("type") or "TRANSFER",
        # A prior case label or a simulator outcome is never a prediction input.
        "severity": None,
    }, conn)


def apply_context(result, network, amount, alerts=()):
    """Use explicit review rules. Never overwrite the model output."""
    scores = [(75.0, "High-value payment")] if amount >= 200000 else []
    if any(a["pattern_type"] == "ACCESS_CHANGE_TRANSFER" for a in alerts):
        scores.append((85.0, "Unassigned access and change before transfer"))
    if network in ("HIGH", "CRITICAL"):
        scores.append((90.0 if network == "CRITICAL" else 75.0, f"{network} network"))
    for floor, reason in scores:
        if result["risk_score"] < floor:
            result["risk_score"] = floor
            result["rule_adjustments"].append(f"{reason} · minimum priority {floor:g}")
    result["risk_band"] = _band_from_proba(result["risk_score"] / 100)
    result["recommended_action"] = ("ESCALATE" if result["risk_band"] in ("CRITICAL", "HIGH")
                                    else _action_from_band(result["risk_band"]))
    return result


def save_scores(conn, case_id, result):
    keys = ("signals", "ml_risk_score", "ml_risk_band", "model_probability", "rule_adjustments",
            "top_factors", "shap_values", "counterfactual", "reasoning_source")
    payload = {k: result[k] for k in keys if k in result}
    # A fresh investigation updates the model and report, not the original import triggers.
    if "signals" not in payload:
        previous = conn.execute("SELECT payload FROM case_scoring WHERE case_id=?", (case_id,)).fetchone()
        if previous:
            prior = json.loads(previous[0])
            if "signals" in prior:
                payload["signals"] = prior["signals"]
    conn.execute("""INSERT INTO case_scoring(case_id, payload) VALUES (?,?)
                    ON CONFLICT(case_id) DO UPDATE SET payload=excluded.payload""",
                 (case_id, json.dumps(payload)))


@router.post("/analyze", response_model=ScoreResponse)
def analyze_transaction(txn: TransactionInput, _: CurrentUser = Depends(current_user), conn=Depends(get_db)):
    record = txn.model_dump(mode="json")
    stored = conn.execute("SELECT * FROM transactions WHERE transaction_id=?", (txn.transaction_id,)).fetchone()
    record["scenario_type"] = stored["scenario_type"] if stored else None
    if stored:
        for field, column in (("nameOrig","sender_account"), ("nameDest","receiver_account"),
                              ("timestamp","timestamp"), ("step","step"), ("type","type")):
            if field not in txn.model_fields_set:
                record[field] = stored[column]
    result = score_transaction(record, conn)
    return ScoreResponse(
        transaction_id=txn.transaction_id,
        model_version="import-xgb-v1" if record["scenario_type"] == "FILE_IMPORT" else "paysim-14feat-v1.0",
        **result,
    )
