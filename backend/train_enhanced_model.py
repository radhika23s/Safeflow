"""Train a candidate classifier on chronological PaySim data."""
import argparse
import json
import pickle
from pathlib import Path

import pandas as pd
from sklearn.metrics import (average_precision_score, confusion_matrix, f1_score,
                             precision_score, recall_score, roc_auc_score)
from xgboost import XGBClassifier

from features import FEATURE_COLS, engineer_features, training_thresholds

DEFAULT_INPUT = Path("drivematerial/drive_material/Data/paysim_base_128k.csv")


def prepare_split(data):
    required = {"step", "nameOrig", "nameDest", "type", "amount", "isFraud"}
    missing = required.difference(data.columns)
    if missing:
        raise ValueError(f"Missing PaySim columns: {sorted(missing)}")
    frame = data[sorted(required)].copy()
    if frame.isna().any().any() or not frame.isFraud.isin([0, 1]).all():
        raise ValueError("Supply complete transactions with binary isFraud labels.")
    frame["step"] = pd.to_numeric(frame.step)
    frame = frame.sort_values("step", kind="stable").reset_index(drop=True)
    steps = frame.step.unique()
    if len(steps) < 2:
        raise ValueError("At least two different steps are needed.")
    boundary = steps[int(0.8 * len(steps))]
    train = frame.step < boundary
    if any(frame.loc[part, "isFraud"].nunique() < 2 for part in (train, ~train)):
        raise ValueError("Both time periods must contain legitimate and fraudulent payments.")
    # Match the live API, which has no upstream PaySim fraud flag or precomputed counts.
    features = engineer_features(frame.drop(columns="isFraud"))
    return features, frame.isFraud.astype(int), train


def evaluate(labels, probabilities):
    predicted = probabilities >= 0.5
    return {
        "precision": float(precision_score(labels, predicted, zero_division=0)),
        "recall": float(recall_score(labels, predicted, zero_division=0)),
        "f1": float(f1_score(labels, predicted, zero_division=0)),
        "average_precision": float(average_precision_score(labels, probabilities)),
        "roc_auc": float(roc_auc_score(labels, probabilities)),
        "confusion_matrix": confusion_matrix(labels, predicted, labels=[0, 1]).tolist(),
    }


def train_candidate(data, output):
    features, labels, train = prepare_split(data)
    positive = int(labels[train].sum())
    model = XGBClassifier(n_estimators=300, max_depth=6, learning_rate=0.1,
                          subsample=0.8, colsample_bytree=0.8, random_state=42,
                          scale_pos_weight=(int(train.sum()) - positive) / positive,
                          eval_metric="logloss", n_jobs=2)
    model.fit(features[train], labels[train])
    probabilities = model.predict_proba(features[~train])[:, 1]
    baseline = (features.loc[~train, "amount"] >= 200000).astype(float).to_numpy()
    metadata = {
        "model_file": "fraud_model.pkl", "feature_columns": FEATURE_COLS,
        "target_column": "isFraud", "threshold": 0.5,
        "feature_thresholds": training_thresholds(features[train]),
        "train_rows": int(train.sum()), "test_rows": int((~train).sum()),
        "last_train_step": int(features.loc[train, "step"].max()),
        "first_test_step": int(features.loc[~train, "step"].min()),
        "test_fraud_count": int(labels[~train].sum()),
        "metrics": evaluate(labels[~train], probabilities),
        "amount_rule_at_200000": evaluate(labels[~train], baseline),
    }
    output.mkdir(exist_ok=False, parents=True)
    (output / "fraud_model.pkl").write_bytes(pickle.dumps(model))
    (output / "model_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    return metadata


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path, nargs="?", default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=Path("candidate-model"))
    args = parser.parse_args()
    if not args.csv.is_file():
        parser.error("Provide the path to a labelled PaySim CSV.")
    if args.output.exists():
        parser.error("Use a new output directory to preserve existing model files.")
    print(json.dumps(train_candidate(pd.read_csv(args.csv), args.output), indent=2))
