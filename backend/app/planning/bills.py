from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import today
from ..models import Account, CardStatement, RecurringSeries, SmsMessage
from ..reconcile.settlement import statement_status


def upcoming(db: Session, days: int = 45) -> list[dict]:
    now, out, cache = today(), [], {}
    horizon = now + timedelta(days=days)
    names = {a.id: a.name for a in db.scalars(select(Account))}
    seen_cards = set()
    for s in db.scalars(select(CardStatement).where(CardStatement.due_date.is_not(None)).order_by(CardStatement.period_end.desc())):
        latest = s.account_id not in seen_cards
        seen_cards.add(s.account_id)
        # The newest bill already includes anything unpaid from older ones.
        if not latest:
            continue
        info = statement_status(db, s, cache)
        if info["unpaid"] and s.due_date <= horizon:
            out.append(dict(type="card", key=f"card:{s.id}", name=names[s.account_id], due_date=s.due_date, amount_paise=info["unpaid"],
                            total_due_paise=s.total_due, minimum_due_paise=s.minimum_due, overdue=s.due_date < now,
                            card_statement_id=s.id))
    for m in db.scalars(select(SmsMessage).where(SmsMessage.status.in_(["bill", "reminder"])).order_by(SmsMessage.id)):
        due = m.parsed.get("due_date")
        if not due or not m.parsed.get("amount") or not now <= date.fromisoformat(due) <= horizon:
            continue
        due = date.fromisoformat(due)
        if m.status == "bill" and m.account_id and db.scalar(select(CardStatement.id).where(
                CardStatement.account_id == m.account_id, CardStatement.period_end > due - timedelta(days=35))):
            continue  # the statement itself has arrived
        out.append(dict(type="sms", key=f"sms:{m.id}", name=m.parsed.get("payee") or names.get(m.account_id) or m.parsed["institution"],
                        due_date=due, amount_paise=m.parsed["amount"], minimum_due_paise=m.parsed.get("minimum_due"), overdue=False))
    for s in db.scalars(select(RecurringSeries).where(RecurringSeries.status == "active")):
        if now <= s.next_date <= horizon:
            out.append(dict(type="recurring", key=f"recurring:{s.id}:{s.next_date}", name=s.name, due_date=s.next_date,
                            amount_paise=s.amount, overdue=False))
    return sorted(out, key=lambda b: b["due_date"])
