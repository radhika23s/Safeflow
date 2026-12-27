"""Short-lived SQLite workspaces. Only authenticated sessions granted access may select one."""
import hashlib
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass, field

from fastapi import HTTPException, Request

TTL = 2 * 3600
MAX_ACTIVE = 16
_lock = threading.RLock()


def session(request):
    return hashlib.sha256(request.headers.get("authorization", "").encode()).digest()


def connect(uri):
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@dataclass
class Workspace:
    uri: str
    anchor: sqlite3.Connection
    owner: bytes
    expires: float
    members: set = field(default_factory=set)
    summary: dict = field(default_factory=dict)
    invite: str | None = None
    invite_until: float = 0
    timer: threading.Timer | None = None

    def info(self, request):
        return {**self.summary, "owner": session(request) == self.owner, "expires": self.expires}


_active: dict[str, Workspace] = {}


def discard(key):
    with _lock:
        previous = _active.pop(key, None)
        if previous:
            if previous.timer:
                previous.timer.cancel()
            previous.anchor.close()


def publish(request, uri, db, summary):
    with _lock:
        if len(_active) >= MAX_ACTIVE:
            raise HTTPException(503, "All review spaces are busy. Try again later.")
        key = secrets.token_urlsafe(32)
        owner = session(request)
        space = Workspace(uri, db, owner, time.time() + TTL, {owner}, summary)
        _active[key] = space
        timer = threading.Timer(TTL, discard, args=(key,))
        space.timer = timer
        timer.daemon = True
        timer.start()
        return {"workspace": key, **space.info(request)}


def resolve(request: Request, *, owner=False):
    key = request.headers.get("x-safeflow-workspace")
    with _lock:
        space = _active.get(key)
        if not space or space.expires <= time.time() or session(request) not in space.members:
            raise HTTPException(410, "Import expired or unavailable in this session.")
        if owner and space.owner != session(request):
            raise HTTPException(403, "Only the importing session can do this.")
        return space


def connection(request):
    with _lock:
        return connect(resolve(request).uri)


def invite(request):
    with _lock:
        space = resolve(request, owner=True)
        space.invite = secrets.token_urlsafe(18)
        space.invite_until = min(space.expires, time.time() + 600)
        return {"code": space.invite, "expires": space.invite_until}


def redeem(request, code):
    with _lock:
        for key, space in _active.items():
            if space.invite and time.time() < space.invite_until and secrets.compare_digest(
                space.invite.encode(), code.strip().encode()
            ):
                space.invite = None
                space.members.add(session(request))
                return {"workspace": key, **space.info(request)}
    raise HTTPException(410, "This invitation is invalid, expired or already used.")
