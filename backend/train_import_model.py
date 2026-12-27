"""Fit the file-review classifier without absolute simulation time or upstream flags."""
import argparse
import json
from pathlib import Path

import pandas as pd
from xgboost import XGBClassifier

from benchmark import measure, validation_threshold
from features import IMPORT_FEATURES
from train_enhanced_model import prepare_split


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
    scores = model.predict_proba(x[test])[:, 1]
    metrics = measure(y[test], scores, threshold)
    result = {"model": "import-xgb-v1", "features": IMPORT_FEATURES, "train_rows": int(train.sum()),
              "validation_rows": int(validation.sum()), "review_threshold": threshold,
              "threshold_selection": "Maximum validation F1. Test steps excluded from selection.",
              "fixed_threshold_comparison": measure(y[test], scores, 0.5),
              "test_rows": int(test.sum()), "first_test_step": int(full.step[test].min()),
              "test": metrics, "note": "Exploratory score on the same late PaySim steps used in the comparison."}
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
