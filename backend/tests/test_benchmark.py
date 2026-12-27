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


def test_transfer_cutoff_respects_ties_and_review_stays_available():
    import numpy as np
    from train_import_model import transfer_threshold
    from state import AppState
    validation = (pd.Series([0] * 10 + [1]), np.array([0.21] * 9 + [0.6, 0.3]),
                  pd.Series([True] * 11))
    state = AppState()
    state.import_cutoff = 0.08
    state.transfer_cutoff = transfer_threshold(validation, state.import_cutoff)
    assert state.transfer_cutoff == 0.22
    assert state.review_signal(0.22, "TRANSFER") == "Model review"
    assert state.review_signal(0.21, "TRANSFER") == "Wider review"
    assert state.review_signal(0.21, "CASH_OUT") == "Model review"
    assert state.review_signal(0.07, "TRANSFER") is None
