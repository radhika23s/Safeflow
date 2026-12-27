import pandas as pd
from benchmark import compare


def test_candidates_share_a_chronological_holdout(tmp_path):
    frame = pd.DataFrame([
        {"step": step, "nameOrig": "a", "nameDest": str(i), "amount": 100 * (i + 1),
         "type": "TRANSFER", "isFraud": i % 2}
        for step in range(10, 0, -1) for i in range(12)])
    result = compare(frame, tmp_path / "models")
    periods = result["split"]
    assert periods["train"]["last_step"] < periods["validation"]["first_step"]
    assert periods["validation"]["last_step"] < periods["test"]["first_step"]
    assert "isFraud" not in result["features"]
    assert set(result["test"]) == {"xgboost", "random_forest", "isolation_forest", "amount_200000"}
    for method in result["test"].values():
        assert sum(method[key] for key in ["fp", "fn", "tp", "tn"]) == 24
