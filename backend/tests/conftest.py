"""
pytest conftest — Test database fixtures and shared test utilities.

Provides an isolated SQLite test database that is never horizon.db.
All integration tests use this fixture to ensure safety.
"""

import os
import sys
import sqlite3
import tempfile
import pytest

# Ensure backend root is on sys.path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

# Set a private path before importing any router during collection.
_sandbox = tempfile.TemporaryDirectory(prefix="safeflow-tests-")
os.environ.update(
    DATABASE_URL=os.path.join(_sandbox.name, "template.sqlite"),
    AUTH_SECRET="test-only-secret", DEMO_PASSWORD="demo-password",
    GEMINI_API_KEY="", MONGO_URI="",
)


@pytest.fixture(scope="session")
def template():
    import database
    from main import app
    path = os.path.join(_sandbox.name, "fixture.sqlite")
    old = database.DB_PATH
    try:
        database.DB_PATH = path
        database.init_db()
    finally:
        database.DB_PATH = old
    return path


@pytest.fixture
def test_db(tmp_path, template, monkeypatch):
    import database
    path = str(tmp_path / "case.sqlite")
    monkeypatch.setattr(database, "DB_PATH", path)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    src = sqlite3.connect(template)
    src.backup(conn)
    src.close()
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def api(seed_transactions, seed_fanout_transactions):
    from main import app
    from fastapi.testclient import TestClient
    with TestClient(app) as client:
        yield client


@pytest.fixture()
def seed_transactions(test_db):
    """Seed test transactions for graph and scoring tests."""
    transactions = [
        ("TXN-001", "CUST-A", "ACCT-A1", "CUST-B", "ACCT-B1", 5000.0, "UPI", 100, "TRANSFER", 10000.0, 5000.0, 0.0, 5000.0, "2026-08-01T10:00:00", "HIGH", "TRANSFER", "suspicious_velocity", "Test reason"),
        ("TXN-002", "CUST-A", "ACCT-A1", "CUST-C", "ACCT-C1", 3000.0, "UPI", 101, "TRANSFER", 5000.0, 2000.0, 0.0, 3000.0, "2026-08-01T10:05:00", "HIGH", "TRANSFER", "suspicious_velocity", "Test reason"),
        ("TXN-003", "CUST-A", "ACCT-A1", "CUST-D", "ACCT-D1", 2000.0, "UPI", 102, "TRANSFER", 2000.0, 0.0, 0.0, 2000.0, "2026-08-01T10:10:00", "HIGH", "TRANSFER", "suspicious_velocity", "Test reason"),
        ("TXN-004", "CUST-A", "ACCT-A1", "CUST-E", "ACCT-E1", 1000.0, "UPI", 103, "TRANSFER", 0.0, 0.0, 0.0, 1000.0, "2026-08-01T10:15:00", "HIGH", "TRANSFER", "suspicious_velocity", "Test reason"),
        ("TXN-005", "CUST-A", "ACCT-A1", "CUST-F", "ACCT-F1", 500.0, "UPI", 104, "TRANSFER", 0.0, 0.0, 0.0, 500.0, "2026-08-01T10:20:00", "HIGH", "TRANSFER", "suspicious_velocity", "Test reason"),
        ("TXN-006", "CUST-G", "ACCT-G1", "CUST-B", "ACCT-B1", 1000.0, "UPI", 100, "CASH_IN", 0.0, 1000.0, 5000.0, 6000.0, "2026-08-01T10:00:00", "LOW", "CASH_IN", "normal", "Normal transaction"),
    ]

    for txn in transactions:
        test_db.execute(
            """INSERT OR IGNORE INTO transactions
            (transaction_id, sender_id, sender_account, receiver_id, receiver_account,
             amount, channel, step, type, old_balance_orig, new_balance_orig,
             old_balance_dest, new_balance_dest, timestamp, severity,
             scenario_type, fraud_reason)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            txn[:15] + txn[16:],
        )

    # Seed a customer
    test_db.execute(
        """INSERT OR IGNORE INTO customers
        (customer_id, name, account_id, bank, kyc_status, risk_category, city, phone, created_at)
        VALUES (?,?,?,?,?,?,?,?,?)""",
        ("CUST-A", "Test User", "ACCT-A1", "TestBank", "VERIFIED", "LOW", "Mumbai", "+91-99999", "2026-01-01"),
    )
    test_db.commit()
    return transactions


@pytest.fixture()
def seed_fanout_transactions(test_db):
    """Seed 5+ outbound transfers from one sender (classic fan-out mule pattern)."""
    sender = "CUST-FANOUT"
    sender_acct = "ACCT-FANOUT-1"
    transactions = []
    for i in range(6):
        txn_id = f"TXN-FANOUT-{i+1}"
        recv_acct = f"ACCT-RECV-{i+1}"
        txn = (
            txn_id, sender, sender_acct, f"CUST-RECV-{i+1}", recv_acct,
            1000.0 * (i + 1), "UPI", 200 + i, "TRANSFER",
            50000.0, 50000.0 - 1000.0 * (i + 1),
            0.0, 1000.0 * (i + 1),
            f"2026-08-02T10:{i*5:02d}:00",
            "HIGH", "TRANSFER", "FAN_OUT", "Multiple outbound transfers",
        )
        test_db.execute(
            """INSERT OR IGNORE INTO transactions
            (transaction_id, sender_id, sender_account, receiver_id, receiver_account,
             amount, channel, step, type, old_balance_orig, new_balance_orig,
             old_balance_dest, new_balance_dest, timestamp, severity,
             scenario_type, fraud_reason)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            txn[:15] + txn[16:],
        )
        transactions.append(txn)
    test_db.commit()
    return transactions
