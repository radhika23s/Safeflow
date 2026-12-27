"""Train comparison candidates on earlier PaySim steps. Save aggregate results separately."""
import argparse
import json
import pickle
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.metrics import average_precision_score, confusion_matrix, precision_recall_curve, roc_auc_score
from xgboost import XGBClassifier

from train_enhanced_model import prepare_split


def validation_threshold(y, scores):
    precision, recall, thresholds = precision_recall_curve(y, scores)
    f1 = 2 * precision[:-1] * recall[:-1] / np.maximum(precision[:-1] + recall[:-1], 1e-12)
    return float(thresholds[f1.argmax()])


def measure(y, scores, cutoff):
    tn, fp, fn, tp = map(int, confusion_matrix(y, scores >= cutoff, labels=[0, 1]).ravel())
    return {
        "threshold": cutoff, "tn": tn, "fp": fp, "fn": fn, "tp": tp,
        "precision": tp / max(1, tp + fp), "recall": tp / max(1, tp + fn),
        "f1": 2 * tp / max(1, 2 * tp + fp + fn), "false_positive_rate": fp / max(1, fp + tn),
        "average_precision": float(average_precision_score(y, scores)),
        "roc_auc": float(roc_auc_score(y, scores)),
    }


def compare(data, output):
    x, labels, early = prepare_split(data)
    steps = x.step.unique()
    train = x.step < steps[int(0.7 * len(steps))]
    validation, test = early & ~train, ~early
    periods = {}
    for name, mask in (("train", train), ("validation", validation), ("test", test)):
        if labels[mask].nunique() != 2:
            raise ValueError(f"Need both classes in {name} steps.")
        periods[name] = {"rows": int(mask.sum()), "positives": int(labels[mask].sum()),
                         "first_step": int(x.step[mask].min()), "last_step": int(x.step[mask].max())}
    output.mkdir(exist_ok=False, parents=True)
    ratio = int((labels[train] == 0).sum()) / int(labels[train].sum())
    models = {
        "xgboost": XGBClassifier(n_estimators=300, max_depth=6, learning_rate=0.1,
                                 subsample=0.8, colsample_bytree=0.8, scale_pos_weight=ratio,
                                 random_state=42, n_jobs=2),
        "random_forest": RandomForestClassifier(n_estimators=160, min_samples_leaf=4,
                                                random_state=42, n_jobs=2, class_weight="balanced"),
        "isolation_forest": IsolationForest(n_estimators=160, random_state=42, n_jobs=2),
    }
    results = {}
    for name, model in models.items():
        if name == "isolation_forest":
            model.fit(x[train])
            predict = lambda frame: -model.score_samples(frame)
        else:
            model.fit(x[train], labels[train])
            predict = lambda frame: model.predict_proba(frame)[:, 1]
        threshold = validation_threshold(labels[validation], predict(x[validation]))
        results[name] = measure(labels[test], predict(x[test]), threshold)
        (output / f"{name}.pkl").write_bytes(pickle.dumps(model))
    results["amount_200000"] = measure(labels[test], (x.amount[test] >= 200000).astype(float), 0.5)
    summary = {"split": periods, "features": x.columns.tolist(),
               "threshold_selection": "Maximum validation F1 for each model. Fixed rule at 200000.",
               "test": results}
    (output / "results.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--output", type=Path, default=Path("benchmark-output"))
    args = parser.parse_args()
    print(json.dumps(compare(pd.read_csv(args.csv), args.output), indent=2))
