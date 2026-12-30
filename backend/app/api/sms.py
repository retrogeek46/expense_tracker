from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import service
from ..auth import Db
from ..config import get_settings
from ..ingest.sms import ingest as sms
from ..ingest.sms.parser import Sms
from ..models import SmsMessage
from ..reconcile import run as reconcile
from ..schemas import SmsBatch, SmsIn, SmsResolve, txn_out

submit = APIRouter(tags=["sms"])   # reachable with an SMS-only token
router = APIRouter(tags=["sms"])


def when(v) -> datetime:
    tz = ZoneInfo(get_settings().timezone)
    try:
        if isinstance(v, str):
            v = float(v) if v.replace(".", "", 1).isdigit() else datetime.fromisoformat(v)
        if isinstance(v, (int, float)):
            v = datetime.fromtimestamp(v / 1000 if v > 1e11 else v, timezone.utc)
        return v.astimezone(tz).replace(tzinfo=None) if v.tzinfo else v
    except (ValueError, OverflowError, OSError):
        raise HTTPException(422, "received_at is not a valid time") from None


@submit.post("/ingest/sms")
def post_sms(body: SmsIn, db: Session = Db):
    return sms.ingest(db, body.sender, body.text, when(body.received_at))


@submit.post("/ingest/sms/batch")
def post_batch(body: SmsBatch, db: Session = Db):
    """For the backlog a phone builds up while it cannot reach the server. Resending is harmless."""
    times = [when(m.received_at) for m in body.messages]
    order = sorted(range(len(times)), key=times.__getitem__)
    res = {i: sms.ingest(db, body.messages[i].sender, body.messages[i].text, times[i], run_reconcile=False) for i in order}
    reconcile(db)
    return {"results": [res[i] for i in range(len(times))]}


@router.get("/ingest/sms")
def list_sms(status: str | None = "review", db: Session = Db):
    stmt = select(SmsMessage).order_by(SmsMessage.received_at.desc()).limit(300)
    if status and status != "all":
        stmt = stmt.where(SmsMessage.status == status)
    return [dict(id=m.id, sender=m.sender, text=m.text, received_at=m.received_at, status=m.status, message=m.message,
                 parsed=m.parsed, account_id=m.account_id, transaction_id=m.transaction_id) for m in db.scalars(stmt)]


@router.post("/ingest/sms/{sms_id}/resolve")
def resolve(sms_id: int, body: SmsResolve, db: Session = Db):
    m = db.get(SmsMessage, sms_id)
    if not m:
        raise HTTPException(404, "SMS not found")
    if m.status != "review":
        raise HTTPException(409, f"This SMS is already handled ({m.status})")
    if body.action == "ignore":
        m.status = "ignored"
        return {"status": m.status, "transaction": None}
    p = m.parsed
    acc_id, amount = body.account_id or m.account_id, body.amount or p.get("amount")
    direction = body.direction or p.get("direction")
    if not (acc_id and amount and direction):
        raise HTTPException(422, "account_id, amount and direction are required")
    facts = Sms("transaction", p.get("institution", ""), amount=amount, direction=direction, payee=body.merchant or p.get("payee", ""),
                ref=p.get("ref", ""), date=body.date or (date.fromisoformat(p["date"]) if p.get("date") else m.received_at.date()))
    t = sms.record(db, service.get_account(db, acc_id), facts, m.text)
    m.status, m.transaction_id, m.account_id, m.message = "transaction", t.id, acc_id, ""
    reconcile(db)
    return {"status": m.status, "transaction": txn_out(t)}
