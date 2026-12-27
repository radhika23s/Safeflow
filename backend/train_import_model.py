"""Fit the file-review classifier without absolute simulation time or upstream flags."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from xgboost import XGBClassifier

from benchmark import measure, validation_threshold
from features import IMPORT_FEATURES, engineer_features
from train_enhanced_model import prepare_split


def file_scores(model, data, start, stop=None):
    """Reset account history for each independent file, including validation files."""
    cols = ["step", "nameOrig", "nameDest", "type", "amount", "isFraud"]
    ordered = data[cols].copy()
    ordered["step"] = pd.to_numeric(ordered["step"])
    period = ordered[ordered.step >= start]
    if stop is not None:
        period = period[period.step < stop]
    period = period.sort_values("step", kind="stable").reset_index(drop=True)
    features = pd.concat([engineer_features(period.iloc[i:i+1000].drop(columns="isFraud"))
                          for i in range(0, len(period), 1000)], ignore_index=True)
    scores = model.predict_proba(features[IMPORT_FEATURES])[:, 1].astype(float)
    return period.isFraud.astype(int), scores, features.type_TRANSFER.eq(1)


def transfer_threshold(validation, default):
    """Limit reviews of legitimate transfers to 10% on validation, up to the auto-case cutoff."""
    labels, scores, transfers = validation
    negatives = scores[transfers & (labels == 0)]
    if not len(negatives):
        return default
    for percent in range(1, 51):
        cutoff = max(default, percent / 100)
        if (negatives >= cutoff).mean() <= 0.10:
            return cutoff
    return 0.5


def isolated_file_results(test, default, transfer):
    labels, scores, transfers = test
    cutoffs = np.where(transfers, transfer, default)
    revised = measure(labels, scores, cutoffs)
    revised["threshold"] = {"TRANSFER": transfer, "other": default}
    result = {"max_file_rows": 1000, "files": (len(labels) + 999) // 1000,
              "shared_threshold": measure(labels, scores, default),
              "by_type": revised}
    if labels[transfers].nunique() == 2:
        result["transfers"] = {
            "shared_threshold": measure(labels[transfers], scores[transfers], default),
            "by_type": measure(labels[transfers], scores[transfers], transfer)}
    return result


def train(data, output):
    full, y, early = prepare_split(data)
    x = full[IMPORT_FEATURES]
    steps = full.step.unique()
    train = full.step < steps[int(0.7 * len(steps))]
    validation, test = early & ~train, ~early
    if y[validation].nunique() < 2 or y[train].nunique() < 2:
        raise ValueError("Training and validation periods each require both classes.")
    model = XGBClassifier(n_estimators=100, max_depth=4, learning_rate=0.08, min_child_weight=8,
                          subsample=0.9, random_state=42, eval_metric="logloss", n_jobs=2)
    model.fit(x[train], y[train])
    threshold = validation_threshold(y[validation], model.predict_proba(x[validation])[:, 1])
    start, end = int(full.step[validation].min()), int(full.step[test].min())
    transfer = transfer_threshold(file_scores(model, data, start, end), threshold)
    scores = model.predict_proba(x[test])[:, 1]
    metrics = measure(y[test], scores, threshold)
    result = {"model": "import-xgb-v1", "features": IMPORT_FEATURES, "train_rows": int(train.sum()),
              "validation_rows": int(validation.sum()), "review_threshold": threshold,
              "threshold_selection": "Maximum validation F1. Test steps excluded from selection.",
              "fixed_threshold_comparison": measure(y[test], scores, 0.5),
              "test_rows": int(test.sum()), "first_test_step": int(full.step[test].min()),
              "test": metrics, "note": "Exploratory score on the same late PaySim steps used in the comparison."}
    result["transfer_threshold"] = transfer
    result["transfer_selection"] = ("After observing excess reviews in the exploratory evaluation, "
        "choose a whole percentage with at most 10% false positives on legitimate validation transfers "
        "in independent files. Never raise the threshold above the automatic case cutoff of 0.5.")
    result["isolated_files"] = isolated_file_results(file_scores(model, data, end), threshold, transfer)
    output.mkdir(exist_ok=False, parents=True)
    model.save_model(output / "import-xgb.json")
    (output / "import-results.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--output", type=Path, default=Path("file-candidate"))
    args = parser.parse_args()
    print(json.dumps(train(pd.read_csv(args.csv), args.output), indent=2))
