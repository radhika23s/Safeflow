"""Compare model predictions with the original account history held fixed."""
import pandas as pd


def generate_counterfactual(features, model, probability, band_for):
    amount = float(features.iloc[0]["amount"])
    if amount <= 0 or probability < 0.2:
        return None

    amounts = sorted({round(amount * f, 2) for f in (0.75, 0.5, 0.25, 0.1)
                      if 0 < round(amount * f, 2) < amount}, reverse=True)
    if not amounts:
        return None
    candidates = pd.concat([features] * len(amounts), ignore_index=True)
    candidates["amount"] = amounts
    current = band_for(probability)
    for value, predicted in zip(amounts, model.predict_proba(candidates)[:, 1]):
        target = band_for(float(predicted))
        if predicted < probability and target != current:
            return {
                "feature": "amount",
                "feature_label": "Transaction amount",
                "current_value": amount,
                "counterfactual_value": value,
                "current_band": current,
                "target_band": target,
                "projected_score": round(float(predicted) * 100, 1),
                "explanation": (
                    f"At ₹{value:,.2f} the model scored this payment {target} "
                    f"with all other inputs unchanged. Case priority also considers network activity."
                ),
            }
    return None
