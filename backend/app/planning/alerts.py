"""Raise each alert once (unique key), then deliver it to ntfy when the phone may be disturbed."""
import logging
from datetime import timedelta
from statistics import median

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings, local_now, today, utcnow
from ..db import read_session, write_session
from ..ingest.normalize import inr
from ..models import Alert, Import, MutedMerchant, RecurringSeries, Transaction
from . import bills, budgets, recurring

log = logging.getLogger(__name__)
RECENT_DAYS = 14        # importing old statements must not set off a year of alerts
UNUSUAL_FLOOR = 200000  # ₹2,000


def refresh(db: Session):
    recurring.detect(db)
    now = today()
    known = set(db.scalars(select(Alert.key)))
    muted = set(db.scalars(select(MutedMerchant.merchant_key)))

    def raise_(key, type_, title, body="", severity="info", merchant="", txn=None):
        if key not in known and merchant not in muted:
            known.add(key)
            db.add(Alert(key=key, type=type_, title=title[:200], body=body[:500], severity=severity, merchant_key=merchant,
                         transaction_id=txn))

    txns = list(db.scalars(select(Transaction).where(Transaction.deleted_at.is_(None), Transaction.kind == "expense",
                                                     Transaction.direction == "debit").order_by(Transaction.date, Transaction.id)))
    by_merchant: dict[str, list[Transaction]] = {}
    for t in txns:
        by_merchant.setdefault(t.merchant_key, []).append(t)
    recent = [t for t in txns if t.date >= now - timedelta(days=RECENT_DAYS)]

    for s in db.scalars(select(RecurringSeries).where(RecurringSeries.status == "active")):
        ts = by_merchant.get(s.merchant_key, [])
        if len(ts) < 2 or ts[-1].date < now - timedelta(days=RECENT_DAYS):
            continue
        if len(ts) <= 4:
            raise_(f"sub:{s.merchant_key}", "new_subscription", f"New recurring charge: {s.name}",
                   f"{inr(s.amount)} about every {s.interval_days} days", merchant=s.merchant_key, txn=ts[-1].id)
        if ts[-1].amount > ts[-2].amount * 1.05:
            raise_(f"price:{ts[-1].id}", "price_increase", f"{s.name} went up", f"{inr(ts[-2].amount)} → {inr(ts[-1].amount)}",
                   "warning", s.merchant_key, ts[-1].id)

    for t in recent:
        if not t.merchant_key:
            continue
        prior = [p for p in by_merchant[t.merchant_key] if (p.date, p.id) < (t.date, t.id)]
        twin = next((p for p in prior if p.amount == t.amount and p.account_id == t.account_id
                     and (t.date - p.date).days <= 1 and t.amount >= 10000), None)
        if twin:
            raise_(f"double:{twin.id}:{t.id}", "double_charge", f"Possible double charge: {t.merchant}", f"{inr(t.amount)} twice",
                   "warning", t.merchant_key, t.id)
        if t.amount >= UNUSUAL_FLOOR:
            peers = [p.amount for p in prior]
            label = t.merchant
            if len(peers) < 5 and t.category_id:
                peers = [p.amount for p in txns if p.category_id == t.category_id and (p.date, p.id) < (t.date, t.id)]
                label = f"{t.merchant} (for its category)"
                if len(peers) < 15:
                    continue
            if len(peers) >= 5 and t.amount > 4 * median(peers) and t.amount > 1.5 * sorted(peers)[int(len(peers) * .9)]:
                raise_(f"unusual:{t.id}", "unusual_spend", f"Unusually large: {label}",
                       f"{inr(t.amount)}; usually about {inr(int(median(peers)))}", "warning", t.merchant_key, t.id)

    for b in budgets.status(db):
        for level in (100, 80):
            if b["percent"] >= level:
                raise_(f"budget:{b['id']}:{b['month']}:{level}", "budget",
                       f"{b['category']} budget {'used up' if level == 100 else 'at ' + str(b['percent']) + '%'}",
                       f"{inr(b['spent_paise'])} of {inr(b['limit_paise'])}", "critical" if level == 100 else "warning")
                break
    current = set()  # bills still unpaid and imports still waiting
    for b in bills.upcoming(db, 7):
        current.add(f"due:{b['key']}")
        left = (b["due_date"] - now).days
        if b["overdue"]:
            raise_(f"due:{b['key']}:overdue", "bill", f"Overdue: {b['name']}", f"{inr(b['amount_paise'])} was due {b['due_date']:%d %b}", "critical")
        elif b["type"] == "card" and left <= 3 or left <= 1:
            stage = "1" if left <= 1 else "3"
            raise_(f"due:{b['key']}:{stage}", "bill", f"Due {b['due_date']:%d %b}: {b['name']}", inr(b["amount_paise"]), "warning")
    for i in db.scalars(select(Import).where(Import.status.in_(["needs_review", "needs_mapping"]))):
        current.add(f"import:{i.id}")
        raise_(f"import:{i.id}", "import_review", "A statement needs your review", i.message)
    db.flush()
    for a in db.scalars(select(Alert).where(Alert.type.in_(["bill", "import_review"]), Alert.dismissed_at.is_(None))):
        if (a.key.rsplit(":", 1)[0] if a.type == "bill" else a.key) not in current:
            a.dismissed_at = utcnow()  # paid or handled
    db.flush()


def quiet() -> bool:
    s, h = get_settings(), local_now().hour
    return s.quiet_start <= h < s.quiet_end if s.quiet_start <= s.quiet_end else (h >= s.quiet_start or h < s.quiet_end)


def deliver() -> int:
    s = get_settings()
    if not s.ntfy_url or quiet():
        return 0
    with read_session() as db:
        pending = list(db.scalars(select(Alert).where(Alert.delivered_at.is_(None), Alert.dismissed_at.is_(None)).order_by(Alert.id).limit(20)))
    sent = []
    for a in pending:
        try:
            r = httpx.post(s.ntfy_url, timeout=5, auth=(s.ntfy_user, s.ntfy_password) if s.ntfy_user else None, json={
                "topic": s.ntfy_topic, "title": a.title, "message": a.body or a.title,
                "priority": {"critical": 5, "warning": 4}.get(a.severity, 3)})
            r.raise_for_status()
        except httpx.HTTPError as e:
            log.warning("ntfy delivery failed, will retry: %s", type(e).__name__)
            break
        sent.append(a.id)
        with write_session() as db:  # one by one: a crash must not resend the whole batch
            db.get(Alert, a.id).delivered_at = utcnow()
    return len(sent)
