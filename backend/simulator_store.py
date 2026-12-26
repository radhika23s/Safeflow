"""Local double-entry demo ledger. Amounts are stored in paise."""
import sqlite3

PROFILES = [
    ("Sim-01", "Demo Trader", "VICTIM", 100000000),
    ("Sim-02", "Recipient A", "MULE_INTERMEDIARY", 0),
    ("Sim-03", "Recipient B", "MULE_INTERMEDIARY", 0),
    ("Sim-04", "Recipient C", "MULE_CASHOUT", 0),
    ("Sim-05", "Recipient D", "MULE_CASHOUT", 0),
    ("Sim-06", "Local Merchant", "MERCHANT", 0),
]


def init_store(c):
    c.execute("""CREATE TABLE IF NOT EXISTS demo_accounts(
        id TEXT PRIMARY KEY, name TEXT, role TEXT, opening INTEGER NOT NULL)""")
    c.executemany("INSERT OR IGNORE INTO demo_accounts VALUES(?,?,?,?)", PROFILES)
    c.execute("""CREATE TABLE IF NOT EXISTS demo_entries(
        transaction_id TEXT, account TEXT REFERENCES demo_accounts(id),
        delta INTEGER NOT NULL, PRIMARY KEY(transaction_id, account))""")
    c.execute("""CREATE TABLE IF NOT EXISTS simulator_receipts(
        request_key TEXT PRIMARY KEY, request_json TEXT NOT NULL, response_json TEXT NOT NULL)""")


def accounts(conn: sqlite3.Connection):
    rows = conn.execute("""SELECT a.id,a.name,a.role,a.opening + COALESCE(SUM(e.delta),0) balance
        FROM demo_accounts a LEFT JOIN demo_entries e ON a.id=e.account
        GROUP BY a.id ORDER BY a.id""")
    return [dict(id=r["id"], accountNumber=r["id"], name=r["name"], bankName="SafeFlow Demo",
                 role=r["role"], status="active", tag=r["role"].replace("_"," ").title(),
                 email="", balance=r["balance"]/100) for r in rows]


def passbook(conn):
    rows = conn.execute("""SELECT t.*,a.name sender,b.name recipient
        FROM transactions t JOIN demo_accounts a ON t.sender_account=a.id
        JOIN demo_accounts b ON t.receiver_account=b.id ORDER BY t.timestamp DESC LIMIT 20""")
    return [dict(id=r["transaction_id"], timestamp=r["timestamp"][11:19] + " UTC",
                 fromName=r["sender"], toName=r["recipient"], amount=r["amount"],
                 channel=r["channel"], type="DEBIT", caseId=r["case_id"],
                 status=("FLAGGED_"+r["severity"] if r["alert_triggered"] else "SETTLED"),
                 category=r["scenario_type"]) for r in rows]
