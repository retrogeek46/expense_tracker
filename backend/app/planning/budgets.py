import calendar
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import reports
from ..config import today
from ..models import Budget, Category, RecurringSeries


def status(db: Session, month: date | None = None) -> list[dict]:
    now = today()
    first = (month or now).replace(day=1)
    days = calendar.monthrange(first.year, first.month)[1]
    last = first.replace(day=days)
    children: dict[int, set[int]] = {}
    cats = {c.id: c for c in db.scalars(select(Category))}
    for c in cats.values():
        if c.parent_id:
            children.setdefault(c.parent_id, set()).add(c.id)
    series = {s.merchant_key: s for s in db.scalars(select(RecurringSeries).where(RecurringSeries.status == "active"))}
    spend = [l for l in reports.select_lines(db, first, last) if l.side == "spend"]
    out = []
    for b in db.scalars(select(Budget)):
        ids = {b.category_id} | children.get(b.category_id, set())
        mine = [l for l in spend if l.category_id in ids]
        spent = sum(l.amount for l in mine)
        projected, bills = spent, 0
        if first <= now <= last:
            elapsed = now.day
            daily = sum(l.amount for l in mine if l.txn.merchant_key not in series and l.date <= now)
            bills = sum(s.amount for s in series.values() if s.category_id in ids and now <= s.next_date <= last)
            # Bills are lumpy, so only everyday spending is extrapolated. Not before day 5: too little to go on.
            projected = spent + bills + (daily * (days - elapsed) // elapsed if elapsed >= 5 else 0)
        out.append(dict(id=b.id, category_id=b.category_id, category=cats[b.category_id].name, limit_paise=b.monthly_limit,
                        spent_paise=spent, projected_paise=max(projected, spent), upcoming_bills_paise=bills,
                        percent=round(100 * spent / b.monthly_limit), month=first.strftime("%Y-%m")))
    return sorted(out, key=lambda x: -x["percent"])
