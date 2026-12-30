from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import reports as r
from ..auth import Db
from ..categorize import ollama
from ..models import LlmJob, RecurringSeries
from ..worker import worker
from .planning import series_out

router = APIRouter()


class Range:
    def __init__(self, start: date, end: date, basis: Literal["spent", "paid"] = "spent", account_id: int | None = None):
        if end < start or (end - start).days > 3700:
            raise HTTPException(422, "end must be after start, and at most 10 years later")
        self.args = (start, end, basis, account_id)


R = Annotated[Range, Depends()]


@router.get("/reports/summary", tags=["reports"])
def summary(q: R, db: Session = Db):
    return r.summary(db, *q.args)


@router.get("/reports/by-category", tags=["reports"])
def by_category(q: R, side: Literal["spend", "income", "investment"] = "spend", db: Session = Db):
    return r.by_category(db, *q.args, side)


@router.get("/reports/by-merchant", tags=["reports"])
def by_merchant(q: R, limit: int = 20, db: Session = Db):
    return r.by_merchant(db, *q.args, min(max(limit, 1), 500))


@router.get("/reports/by-tag", tags=["reports"])
def by_tag(q: R, db: Session = Db):
    return r.by_tag(db, *q.args)


@router.get("/reports/trend", tags=["reports"])
def trend(q: R, category_id: int | None = None, db: Session = Db):
    return r.trend(db, *q.args, category_id)


@router.get("/reports/recurring", tags=["reports"])
def recurring(db: Session = Db):
    active = [series_out(s) for s in db.scalars(select(RecurringSeries).where(RecurringSeries.status == "active"))]
    return dict(yearly_paise=sum(s["yearly_paise"] for s in active), series=active)


@router.get("/llm/status", tags=["llm"])
def llm_status(db: Session = Db):
    counts = dict(db.execute(select(LlmJob.status, func.count()).group_by(LlmJob.status)).all())
    from ..config import get_settings
    return dict(configured=bool(get_settings().ollama_url), model=get_settings().ollama_model, queued=counts.get("queued", 0),
                done=counts.get("done", 0), failed=counts.get("failed", 0), **ollama.state)


@router.post("/llm/run", status_code=202, tags=["llm"])
def llm_run(retry_failed: bool = False, db: Session = Db):
    if retry_failed:
        db.query(LlmJob).filter_by(status="failed").update({"status": "queued", "attempts": 0})
    worker.run_llm_now()
    return {"status": "started"}
