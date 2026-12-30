import os
import tempfile

os.environ.update(DATA_DIR=tempfile.mkdtemp(prefix="exp-test-"), APP_PASSWORD="correct-horse-battery",
                  SECRET_KEY="0123456789abcdef0123456789abcdef0123", WORKER_ENABLED="false", OLLAMA_URL="http://ollama.test",
                  OLLAMA_MODEL="m", NTFY_URL="http://ntfy.test", NTFY_USER="u", NTFY_PASSWORD="p")

import pytest
from fastapi.testclient import TestClient

from app.categorize import classifier
from app.db import Base, write_engine
from app.main import app

V = "/api/v1"


class Api:
    def __init__(self, client):
        self.c = client

    def __call__(self, method, path, status=None, **kw):
        r = self.c.request(method, V + path, **kw)
        want = status or (200, 201, 202, 204)
        assert r.status_code in (want if isinstance(want, tuple) else (want,)), f"{method} {path}: {r.status_code} {r.text[:600]}"
        return r.json() if r.content and "json" in r.headers.get("content-type", "") else r

    def upload(self, account, name, data, status=None, **form):
        return self("POST", "/imports", status, data={"account_id": account, **form}, files=[("files", (name, data))])

    def account(self, name, type="bank", institution="", last4="", **kw):
        return self("POST", "/accounts", json=dict(name=name, type=type, institution=institution, last4=last4, **kw))["id"]

    def txns(self, **q):
        return self("GET", "/transactions", params={"per_page": 500, "sort": "date", **q})["items"]

    def txn(self, account, date, amount, narration="", direction="debit", **kw):
        return self("POST", "/transactions", json=dict(account_id=account, date=date, amount=str(amount), narration=narration,
                                                      direction=direction, **kw))

    def cat(self, slug):
        return next(c["id"] for c in self("GET", "/categories") if c["slug"] == slug)

    def summary(self, start="2026-01-01", end="2026-12-31", basis="spent", **q):
        return self("GET", "/reports/summary", params=dict(start=start, end=end, basis=basis, **q))

    def by_cat(self, start="2026-01-01", end="2026-12-31", basis="spent"):
        return {r["name"]: r["amount_paise"] for r in
                self("GET", "/reports/by-category", params=dict(start=start, end=end, basis=basis))}


@pytest.fixture
def anon():
    Base.metadata.drop_all(write_engine())
    Base.metadata.create_all(write_engine())
    classifier._model = classifier._trained_on = None
    from app.auth import limiter
    limiter.fails.clear()
    with TestClient(app) as c:
        yield c


@pytest.fixture
def api(anon):
    r = anon.post(V + "/login", json={"password": "correct-horse-battery"})
    anon.headers["X-CSRF-Token"] = r.json()["csrf"]
    return Api(anon)


@pytest.fixture
def kotak(api):
    return api.account("Kotak Salary", "bank", "Kotak", "1111")


@pytest.fixture
def hdfc(api):
    return api.account("HDFC Card", "card", "HDFC", "4242")
