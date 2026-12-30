from collections import defaultdict
from datetime import timedelta
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import today
from ..models import RecurringSeries, Transaction

PERIODS = [(6, 8, 7, 4), (26, 35, 30, 3), (85, 97, 91, 3), (350, 380, 365, 2)]  # min gap, max gap, period, occurrences


def detect(db: Session) -> None:
    groups = defaultdict(list)
    for t in db.scalars(select(Transaction).where(Transaction.deleted_at.is_(None), Transaction.kind == "expense",
                                                  Transaction.merchant_key != "").order_by(Transaction.date, Transaction.id)):
        groups[t.merchant_key].append(t)
    known = {s.merchant_key: s for s in db.scalars(select(RecurringSeries))}
    for key, ts in groups.items():
        found = _series(ts)
        s = known.pop(key, None)
        if not found:
            if s and s.status == "active":
                db.delete(s)
            continue
        period, last, amount = found
        if not s:
            s = RecurringSeries(merchant_key=key, name=last.merchant or key.title(), status="active", interval_days=period,
                                amount=amount, last_date=last.date, next_date=last.date)
            db.add(s)
        s.category_id, s.interval_days, s.amount, s.last_date = last.category_id, period, amount, last.date
        s.next_date = next_after(last.date, period)
        if s.status != "ignored":
            s.status = "ended" if today() > last.date + timedelta(days=int(period * 1.5)) else "active"
    for s in known.values():
        if s.status != "ignored":
            db.delete(s)
    db.flush()


def next_after(d, period: int):
    """A monthly bill keeps its day of the month."""
    if period != 30:
        return d + timedelta(days=period)
    first = (d.replace(day=1) + timedelta(days=32)).replace(day=1)
    last_day = ((first + timedelta(days=32)).replace(day=1) - timedelta(days=1)).day
    return first.replace(day=min(d.day, last_day))


def _series(ts: list[Transaction]):
    """The tail of the history must be regular in both timing and amount (a price change is allowed)."""
    for lo, hi, period, need in PERIODS:
        if len(ts) < need:
            continue
        tail = ts[-6:] if len(ts) >= 6 else ts
        gaps = [(b.date - a.date).days for a, b in zip(tail, tail[1:])]
        regular = [g for g in gaps if lo <= g <= hi]
        if len(regular) < need - 1 or len(regular) < 0.75 * len(gaps):
            continue
        mid = median(t.amount for t in tail)
        if sum(abs(t.amount - mid) <= 0.3 * mid for t in tail) >= 0.75 * len(tail):
            return period, tail[-1], tail[-1].amount
    return None
