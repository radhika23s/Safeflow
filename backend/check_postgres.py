"""Integration check for a disposable, local PostgreSQL server with CREATEDB."""
import os
import secrets
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import urlparse

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql


@contextmanager
def temporary_database(server):
    parsed = urlparse(server)
    if parsed.hostname not in {"127.0.0.1", "localhost"} or parsed.query:
        raise ValueError("Use a local test server without custom connection options.")
    db_name = "sf_check_" + secrets.token_hex(8)
    identifier = sql.Identifier(db_name)
    with psycopg.connect(server, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(identifier))
        try:
            yield parsed._replace(path="/" + db_name).geturl()
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(identifier))


def check_workflow(api):
    def ok(response):
        response.raise_for_status()
        return response.json()

    def auth(email):
        payload = {"email": email, "password": os.environ["SAFEFLOW_ADMIN_PASSWORD"]}
        token = ok(api.post("/api/auth/login", json=payload))["access_token"]
        return {"Authorization": "Bearer " + token}

    import database
    ok(api.get("/ready"))
    admin = auth(os.environ["SAFEFLOW_ADMIN_EMAIL"])
    assert api.post("/api/auth/login", json={
        "email": "admin@smarthorizon.ai", "password": "demo-password"}).status_code == 401
    for role in ("investigator", "manager"):
        ok(api.post("/api/users/", headers=admin, json={
            "email": role + "@example.org", "name": "Test " + role,
            "password": os.environ["SAFEFLOW_ADMIN_PASSWORD"], "role": role}))
    user, manager = auth("investigator@example.org"), auth("manager@example.org")
    with closing(database.open_store()) as db:
        db.execute("""INSERT INTO transactions
            (transaction_id,sender_account,receiver_account,amount,timestamp,type,step)
            VALUES ('T1','P1','P2',350000,'2026-01-01T00:00:00Z','TRANSFER',2)""")
        db.commit()
    case = ok(api.post("/api/investigate/T1", headers=user))["case_id"]
    for path in ("cases/?search=T1", "cases/stats/summary", "audit/", "insider/audit",
                 "insider/alerts", "graph/" + case, "cases/" + case):
        ok(api.get("/api/" + path, headers=user))
    for actor, decision in ((user, "ESCALATE"), (manager, "APPROVE_BLOCK")):
        ok(api.post("/api/cases/" + case + "/decision", headers=actor, json={"decision": decision}))
    assert api.get("/api/reports/" + case + "/pdf", headers=manager).content.startswith(b"%PDF-")
    print("PostgreSQL review and approval passed.")


def check_migration(uri):
    import database
    from postgres_store import initialize
    with tempfile.TemporaryDirectory() as temp:
        database.DB_PATH = str(Path(temp) / "source.sqlite")
        database.init_db()
        initialize(uri, database.DB_PATH)
        try:
            initialize(uri, database.DB_PATH)
        except ValueError:
            pass
        else:
            raise AssertionError("Migration accepted an occupied database.")
    database.DB_PATH = uri
    with closing(database.open_store()) as db:
        assert db.execute("SELECT COUNT(*) FROM cases").fetchone()[0] > 0
        database.log_audit(db, "TEST", "MIGRATED")
    print("PostgreSQL migration passed.")


if __name__ == "__main__":
    server = os.environ["PG_CHECK_URL"]
    with temporary_database(server) as url:
        os.environ.update(DATABASE_URL=url, SAFEFLOW_ADMIN_EMAIL="testadmin@example.org",
                          SAFEFLOW_ADMIN_PASSWORD=secrets.token_urlsafe(32),
                          MONGO_URI="", GEMINI_API_KEY="")
        from main import app
        with TestClient(app) as client:
            check_workflow(client)
    with temporary_database(server) as url:
        check_migration(url)
