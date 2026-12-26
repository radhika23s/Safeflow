"""Small, self-contained authentication layer for local/demo deployments.

Production deployments should replace the demo user store with the bank's OIDC
provider, but every protected route already consumes the same ``current_user``
dependency so that replacement is contained here.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from dataclasses import dataclass

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel


from dotenv import load_dotenv

load_dotenv()

_bearer = HTTPBearer(auto_error=False)
_secret = os.getenv("AUTH_SECRET") or os.getenv("SECRET_KEY") or secrets.token_urlsafe(48)
_ttl_seconds = int(os.getenv("AUTH_TOKEN_TTL_SECONDS", "28800"))


# ============================================================================
# Role-Based Access Control (RBAC) — Three Lines of Defense
# ============================================================================
# A single source of truth for what each role may DO. Higher roles only inherit
# a permission when it is listed in their explicit allow-list — this keeps
# "administrator = audit & governance" from silently becoming a case decision
# maker, which would break the maker-checker separation.
#
#   investigator  (1st Line) — detection, triage, evidence
#   manager       (2nd Line) — independent review, sign-off, blocking
#   administrator (3rd Line) — governance, user admin, audit — no case verdicts
# ============================================================================

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "investigator": {
        "case.view", "case.decide_flag", "case.decide_dismiss", "case.decide_escalate",
        "insider.claim", "insider.escalate",
        "reports.view", "reports.draft",
        "audit.view_self",
    },
    "manager": {
        "case.view", "case.decide_flag", "case.decide_dismiss", "case.decide_escalate",
        "case.decide_block",           # sole authority to freeze accounts (2nd Line)
        "case.update",                 # edit investigation report / STR draft
        "insider.claim", "insider.escalate", "insider.dismiss", "insider.resolve", "insider.reopen",
        "users.view",
        "reports.view", "reports.draft", "reports.submit",
        "audit.view_self", "audit.view_all",
    },
    "administrator": {
        "case.view",                   # view-only: zero case-decision authority
        "insider.view",
        "users.view", "users.create", "users.status",
        "reports.view",
        "audit.view_self", "audit.view_all",
        "settings.manage",
    },
}


def permissions_for(role: str) -> set[str]:
    return ROLE_PERMISSIONS.get(role, set())


def has_permission(role: str, permission: str) -> bool:
    return permission in permissions_for(role)


def require_permissions(*needed: str):
    """Dependency factory: allow only if the user's role holds every permission."""
    def dependency(user: CurrentUser = Depends(current_user)) -> CurrentUser:
        role_perms = permissions_for(user.role)
        missing = [p for p in needed if p not in role_perms]
        if missing:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"Your role '{user.role}' lacks permission(s): {', '.join(missing)}",
            )
        return user
    return dependency


@dataclass(frozen=True)
class CurrentUser:
    user_id: str
    email: str
    name: str
    role: str


class LoginRequest(BaseModel):
    email: str
    password: str


def _encode(payload: dict) -> str:
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
    signature = hmac.new(_secret.encode(), raw.encode(), hashlib.sha256).hexdigest()
    return f"{raw}.{signature}"


def _decode(token: str) -> dict:
    try:
        raw, signature = token.rsplit(".", 1)
        expected = hmac.new(_secret.encode(), raw.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError("Invalid signature")
        payload = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        if payload["exp"] < time.time():
            raise ValueError("Expired token")
        return payload
    except (KeyError, ValueError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired access token") from exc


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def authenticate(body: LoginRequest) -> dict:
    from database import DB_PATH
    from contextlib import closing
    email = body.email.lower().strip()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if not row or row["status"] != "Active":
            raise HTTPException(401, "Invalid email or password")
        stored = row["password_hash"]
        if stored.startswith("scrypt$"):
            _, salt, digest = stored.split("$")
            actual = hashlib.scrypt(body.password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1, dklen=32)
            valid = hmac.compare_digest(actual.hex(), digest)
        else:
            legacy = hashlib.sha256(("safeflow:" + body.password).encode()).hexdigest()
            valid = hmac.compare_digest(stored, legacy)
            if valid:
                conn.execute("UPDATE users SET password_hash=? WHERE id=? AND password_hash=?",
                             (hash_password(body.password), row["id"], stored))
                conn.commit()
        if not valid:
            raise HTTPException(401, "Invalid email or password")
    now = int(time.time())
    profile = {key: row[key] for key in ("id", "email", "name", "role")}
    claims = {**profile, "sub": row["id"], "iat": now, "exp": now + _ttl_seconds}
    return {"access_token": _encode(claims), "token_type": "bearer", "expires_in": _ttl_seconds, "user": profile}


def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> CurrentUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
    from database import DB_PATH
    from contextlib import closing
    claims = _decode(credentials.credentials)
    with closing(sqlite3.connect(DB_PATH)) as conn:
        row = conn.execute("SELECT id,email,name,role FROM users WHERE id=? AND status='Active'", (claims["sub"],)).fetchone()
    if not row:
        raise HTTPException(401, "Account unavailable")
    return CurrentUser(user_id=row[0], email=row[1], name=row[2], role=row[3])


def require_roles(*roles: str):
    def dependency(user: CurrentUser = Depends(current_user)) -> CurrentUser:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient permissions")
        return user
    return dependency
