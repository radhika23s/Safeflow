"""
state.py — Shared application state
=====================================
Holds the globally loaded ML model and metadata so that routers can
import app_state without creating a circular dependency with main.py.

Usage:
    from state import app_state
"""


class AppState:
    model = None
    metadata = None
    import_model = None
    import_cutoff = None
    transfer_cutoff = None

    def review_signal(self, probability, payment_type):
        if probability < self.import_cutoff:
            return None
        if payment_type == "TRANSFER" and probability < self.transfer_cutoff:
            return "Wider review"
        return "Model review"


app_state = AppState()
