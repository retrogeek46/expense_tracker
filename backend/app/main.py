import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text

from .api import imports, planning, reconciliation, reports, session, setup, sms, transactions
from .auth import FullAuth, SmsAuth
from .categorize import classifier, engine
from .config import get_settings
from .db import read_session, write_session
from .models import Account
from .worker import worker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("pdfminer").setLevel(logging.ERROR)
STATIC = Path(__file__).parent.parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    with write_session() as db:
        engine.ensure_seed(db)
        if not db.scalar(select(Account.id).where(Account.type == "cash")):
            db.add(Account(name="Cash", type="cash"))
    with read_session() as db:
        classifier.train(db)
    if get_settings().worker_enabled:
        worker.start()
    yield
    worker.stop()


app = FastAPI(title="Expense Tracker", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
V1 = "/api/v1"
app.include_router(session.public, prefix=V1)
app.include_router(sms.submit, prefix=V1, dependencies=[SmsAuth])
for mod in (session, transactions, imports, sms, setup, reconciliation, planning, reports):
    app.include_router(mod.router, prefix=V1, dependencies=[FullAuth])


@app.exception_handler(RequestValidationError)
async def invalid(_: Request, exc: RequestValidationError):
    # Without the submitted values, so an SMS or password never ends up in a log.
    return JSONResponse({"detail": [{"field": ".".join(map(str, e["loc"][1:])), "message": e["msg"]} for e in exc.errors()]}, 422)


@app.middleware("http")
async def headers(request: Request, call_next):
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["Content-Security-Policy"] = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
    if request.url.path.startswith("/api/"):
        r.headers["Cache-Control"] = "no-store"
    return r


@app.get("/healthz", include_in_schema=False)
def health():
    with read_session() as db:
        db.execute(text("select 1"))
    return {"status": "ok"}


@app.get("/openapi.json", include_in_schema=False, dependencies=[FullAuth])
def openapi():
    return app.openapi()


@app.get("/docs", include_in_schema=False, dependencies=[FullAuth])
def docs():
    return HTMLResponse('<!doctype html><title>API</title><link rel="stylesheet" href="/swagger/swagger-ui.css">'
                        '<div id="ui"></div><script src="/swagger/swagger-ui-bundle.js"></script><script src="/swagger/init.js"></script>')


@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
def no_such_api(rest: str):
    return JSONResponse({"detail": "No such endpoint"}, 404)


if STATIC.is_dir():
    app.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")
    app.mount("/swagger", StaticFiles(directory=STATIC / "swagger"), name="swagger")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})
