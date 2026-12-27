"""Canonical fraud-model features shared by training and inference.

14-feature specification trained strictly on PaySim (paysim_base_128k.csv):
['step', 'amount', 'isFlaggedFraud', 'hour', 'is_night', 'orig_txn_count', 'dest_txn_count',
 'orig_counterparty_degree', 'dest_counterparty_degree', 'type_CASH_IN', 'type_CASH_OUT',
 'type_DEBIT', 'type_PAYMENT', 'type_TRANSFER']
"""

import math
import sqlite3
import numpy as np
import pandas as pd
from typing import Optional

FEATURE_COLS = [
    "step",
    "amount",
    "isFlaggedFraud",
    "hour",
    "is_night",
    "orig_txn_count",
    "dest_txn_count",
    "orig_counterparty_degree",
    "dest_counterparty_degree",
    "type_CASH_IN",
    "type_CASH_OUT",
    "type_DEBIT",
    "type_PAYMENT",
    "type_TRANSFER",
]

IMPORT_FEATURES = [c for c in FEATURE_COLS if c not in {"step", "isFlaggedFraud", "hour", "is_night"}]

SUPPORTED_TYPES = ["CASH_IN", "CASH_OUT", "DEBIT", "PAYMENT", "TRANSFER"]

# Kept for backward compatibility with existing imports
TYPE_MAP = {
    "CASH_OUT": 0,
    "PAYMENT": 1,
    "CASH_IN": 2,
    "TRANSFER": 3,
    "DEBIT": 4,
}


def training_thresholds(df: pd.DataFrame) -> dict[str, float]:
    """Compute percentile thresholds for metadata (backward compatibility)."""
    return {
        "large_amount": float(df["amount"].quantile(0.90)),
        "very_large_amount": float(df["amount"].quantile(0.99)),
    }


def account_history(conn, sender, receiver, timestamp, transaction_id=""):
    """Counts include the current payment, never a later payment."""
    result = {}
    for prefix, side, peer, account, counterparty in (
        ("orig", "sender_account", "receiver_account", sender, receiver),
        ("dest", "receiver_account", "sender_account", receiver, sender),
    ):
        count = degree = 1
        if account and account != "UNKNOWN" and conn is not None:
            row = conn.execute(f"""
                SELECT COUNT(*) AS transfers, COUNT(DISTINCT {peer}) AS peers, MAX(CASE WHEN {peer} = ? THEN 1 ELSE 0 END) AS known
                FROM transactions WHERE {side} = ? AND transaction_id != ?
                AND (julianday(timestamp) < julianday(?) OR
                     (julianday(timestamp) = julianday(?) AND transaction_id < ?))
            """, (counterparty, account, transaction_id, timestamp, timestamp, transaction_id)).fetchone()
            count = row[0] + 1
            degree = row[1] + (0 if row[2] else 1)
        result[prefix + "_txn_count"] = count
        result[prefix + "_counterparty_degree"] = max(degree, 1)
    return result


def add_running_history(fe):
    ordered = fe.assign(_position=np.arange(len(fe)))
    sort_by = ["step"]
    if "timestamp" in fe:
        ordered["_time"] = pd.to_datetime(fe["timestamp"], utc=True, format="mixed")
        sort_by = ["_time"]
    if "transaction_id" in fe:
        sort_by.append("transaction_id")
    ordered = ordered.sort_values(sort_by + ["_position"])
    for key, peer, prefix in (("nameOrig", "nameDest", "orig"), ("nameDest", "nameOrig", "dest")):
        first = (~ordered.duplicated([key, peer])).astype(int)
        ordered[prefix + "_txn_count"] = ordered.groupby(key).cumcount() + 1
        ordered[prefix + "_counterparty_degree"] = first.groupby(ordered[key]).cumsum()
    return ordered.sort_values("_position")


def engineer_features(
    df: pd.DataFrame,
    thresholds: Optional[dict[str, float]] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> pd.DataFrame:
    """Engineer model features from raw transaction data.

    Emits exactly the 14 features in exact order matching horizon_features.pkl:
    ['step', 'amount', 'isFlaggedFraud', 'hour', 'is_night', 'orig_txn_count',
     'dest_txn_count', 'orig_counterparty_degree', 'dest_counterparty_degree',
     'type_CASH_IN', 'type_CASH_OUT', 'type_DEBIT', 'type_PAYMENT', 'type_TRANSFER']
    """
    fe = df.copy()

    # Step: timestamp hour index
    if "step" not in fe:
        fe["step"] = 1
    fe["step"] = fe["step"].astype(int)

    # Validate amount: must be present, finite, and non-negative
    if "amount" not in fe:
        raise ValueError("Missing required feature field: amount")
    fe["amount"] = fe["amount"].astype(float)
    if not np.isfinite(fe["amount"]).all():
        raise ValueError("Column 'amount' contains non-finite values (NaN/inf)")
    if (fe["amount"] < 0).any():
        raise ValueError("Column 'amount' contains negative values")

    # Validate balance fields if present (reject negative or non-finite)
    for b_col in ["oldbalanceOrg", "newbalanceOrig", "oldbalanceDest", "newbalanceDest"]:
        if b_col in fe:
            vals = fe[b_col].astype(float)
            if not np.isfinite(vals).all():
                raise ValueError(f"Column '{b_col}' contains non-finite values (NaN/inf)")
            if (vals < 0).any():
                raise ValueError(f"Column '{b_col}' contains negative values")

    # isFlaggedFraud: binary flag (default 0)
    if "isFlaggedFraud" not in fe:
        fe["isFlaggedFraud"] = 0
    fe["isFlaggedFraud"] = fe["isFlaggedFraud"].fillna(0).astype(int)

    # Time features: hour of day (0-23) and night-time flag (10 PM to 5 AM)
    fe["hour"] = fe["step"] % 24
    fe["is_night"] = ((fe["hour"] >= 22) | (fe["hour"] <= 5)).astype(int)

    # Shared graph & velocity features
    graph_cols = ["orig_txn_count", "dest_txn_count", "orig_counterparty_degree", "dest_counterparty_degree"]
    missing_graph_cols = [c for c in graph_cols if c not in fe]

    if missing_graph_cols:
        if len(fe) > 1 and "nameOrig" in fe and "nameDest" in fe:
            fe = add_running_history(fe)
        elif len(fe):
            record = fe.iloc[0]
            metrics = account_history(conn, record.get("nameOrig", record.get("sender_account")),
                                      record.get("nameDest", record.get("receiver_account")),
                                      record.get("timestamp"), record.get("transaction_id", ""))
            for c in graph_cols:
                if c not in fe:
                    fe[c] = metrics[c]

    for c in graph_cols:
        fe[c] = fe[c].fillna(1).astype(int) if c in fe else 1

    # One-hot encoded transaction rails
    type_series = fe["type"] if "type" in fe else pd.Series("TRANSFER", index=fe.index)
    for t in SUPPORTED_TYPES:
        fe[f"type_{t}"] = (type_series == t).astype(int)

    return fe[FEATURE_COLS]
