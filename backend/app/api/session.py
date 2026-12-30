import secrets

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import COOKIE, FullAuth, client_ip, create_session, limiter, password_ok, sha
from ..config import get_settings, utcnow
from ..db import write_session
from ..auth import Db
from ..models import ApiToken, UserSession
from ..schemas import LoginIn, TokenIn

public = APIRouter(tags=["session"])
router = APIRouter(tags=["session"])


@public.post("/login")
def login(body: LoginIn, request: Request, response: Response):
    who = client_ip(request)
    limiter.check(who)
    if not password_ok(body.password):
        limiter.fail(who)
        raise HTTPException(401, "Wrong password")
    limiter.clear(who)
    with write_session() as db:
        token, csrf = create_session(db)
    s = get_settings()
    response.set_cookie(COOKIE, token, max_age=s.session_days * 86400, httponly=True, samesite="strict", secure=s.cookie_secure, path="/")
    return {"csrf": csrf}


@router.get("/session")
def current(sess=FullAuth):
    return {"csrf": sess.csrf if sess else None}


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Db):
    db.query(UserSession).filter_by(token_hash=sha(request.cookies.get(COOKIE, ""))).delete()
    response.delete_cookie(COOKIE, path="/")


@router.get("/tokens")
def tokens(db: Session = Db):
    return [dict(id=t.id, name=t.name, scope=t.scope, created_at=t.created_at.isoformat() + "Z")
            for t in db.scalars(select(ApiToken).where(ApiToken.revoked_at.is_(None)).order_by(ApiToken.id))]


@router.post("/tokens", status_code=201)
def add_token(body: TokenIn, db: Session = Db):
    """The token is shown once; only its hash is kept."""
    raw = "exp_" + secrets.token_urlsafe(32)
    t = ApiToken(name=body.name, scope=body.scope, token_hash=sha(raw))
    db.add(t)
    db.flush()
    return dict(id=t.id, name=t.name, scope=t.scope, token=raw)


@router.delete("/tokens/{token_id}", status_code=204)
def revoke(token_id: int, db: Session = Db):
    t = db.get(ApiToken, token_id)
    if not t or t.revoked_at:
        raise HTTPException(404, "token not found")
    t.revoked_at = utcnow()
