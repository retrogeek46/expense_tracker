import base64
import hashlib
import hmac
import secrets
import time
from collections import defaultdict
from datetime import timedelta
from threading import Lock

from cryptography.fernet import Fernet
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .config import get_settings, utcnow
from .db import read_engine, write_engine
from .models import ApiToken, UserSession

COOKIE = "expense_session"
SAFE = {"GET", "HEAD", "OPTIONS"}


def sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _fernet() -> Fernet:
    key = hashlib.sha256(b"pdf-password:" + get_settings().secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    return _fernet().decrypt(value.encode()).decode()


class LoginLimiter:
    """At most 5 failed logins per client in 15 minutes."""

    def __init__(self, limit=5, window=900):
        self.limit, self.window = limit, window
        self.fails: dict[str, list[float]] = defaultdict(list)
        self.lock = Lock()

    def check(self, who: str):
        with self.lock:
            now = time.monotonic()
            self.fails[who] = [t for t in self.fails[who] if now - t < self.window]
            if len(self.fails[who]) >= self.limit:
                raise HTTPException(429, "Too many failed logins. Try again in 15 minutes.")

    def fail(self, who: str):
        with self.lock:
            self.fails[who].append(time.monotonic())

    def clear(self, who: str):
        with self.lock:
            self.fails.pop(who, None)


limiter = LoginLimiter()


def client_ip(request: Request) -> str:
    # Only the gateway can reach this app, and Caddy sets this header itself.
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[-1].strip() or (request.client.host if request.client else "?")


def password_ok(given: str) -> bool:
    return hmac.compare_digest(sha(given), sha(get_settings().app_password))


def create_session(db: Session) -> tuple[str, str]:
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    db.query(UserSession).filter(UserSession.expires_at < utcnow()).delete()
    db.add(UserSession(token_hash=sha(token), csrf=csrf,
                       expires_at=utcnow() + timedelta(days=get_settings().session_days)))
    return token, csrf


def get_db(request: Request):
    """One transaction per request: commit on success, roll back on any error."""
    engine = read_engine() if request.method in SAFE else write_engine()
    with Session(engine, expire_on_commit=False) as db:
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise


def _authenticate(request: Request) -> tuple[str, UserSession | None]:
    # A separate short read, so rejected callers never touch the write lock.
    with Session(read_engine(), expire_on_commit=False) as db:
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            tok = db.query(ApiToken).filter_by(token_hash=sha(header[7:].strip()), revoked_at=None).first()
            if tok:
                return tok.scope, None
            raise HTTPException(401, "Invalid API token")
        cookie = request.cookies.get(COOKIE)
        if cookie:
            sess = db.get(UserSession, sha(cookie))
            if sess and sess.expires_at > utcnow():
                if request.method not in SAFE and not hmac.compare_digest(
                    request.headers.get("x-csrf-token", ""), sess.csrf
                ):
                    raise HTTPException(403, "Missing or invalid CSRF token")
                return "full", sess
    raise HTTPException(401, "Not logged in")


def require_full(request: Request):
    scope, sess = _authenticate(request)
    if scope != "full":
        raise HTTPException(403, "This token can only submit SMS")
    return sess


def require_sms(request: Request):
    _authenticate(request)


FullAuth = Depends(require_full)
SmsAuth = Depends(require_sms)
Db = Depends(get_db, scope="function")
