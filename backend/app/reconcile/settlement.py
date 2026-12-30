"""Which card purchases did each payment actually pay for?

Purchases queue up in date order. Each payment settles the oldest first, and any
excess waits for later purchases. Paid in full, that reproduces the statement exactly.
For part payments "oldest first" is a convention: banks do not say.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import Account, Allocation, CardStatement, EmiPlan, Transaction, TransferLink
from .links import LIVE


@dataclass
class _Open:
    txn_id: int | None
    left: int
    key: str = ""


def _opening(db: Session, account_id: int, txns: list[Transaction]) -> int:
    """Balance owed before the first transaction we know about."""
    first = db.scalar(select(CardStatement).where(CardStatement.account_id == account_id)
                      .order_by(CardStatement.period_end).limit(1))
    if not first or not first.previous_balance:
        return 0
    start = first.period_start
    return 0 if start and any(t.date < start for t in txns) else first.previous_balance


def rebuild(db: Session):
    db.execute(delete(Allocation))
    purchase_of = {p.conversion_txn_id: p.purchase_txn_id for p in db.scalars(select(EmiPlan)) if p.conversion_txn_id}
    for acc in db.scalars(select(Account).where(Account.type == "card")):
        txns = list(db.scalars(select(Transaction).where(
            Transaction.account_id == acc.id, Transaction.deleted_at.is_(None))))
        # Within a day, purchases come before credits, so a same-day refund finds its purchase.
        txns.sort(key=lambda t: (t.date, t.direction == "credit", t.id))
        items: list[_Open] = []
        credits: list[_Open] = []
        opening = _opening(db, acc.id, txns)
        if opening > 0:
            items.append(_Open(None, opening))
        elif opening < 0:
            credits.append(_Open(None, -opening))

        def settle(src: _Open, item: _Open):
            n = min(src.left, item.left)
            if n > 0:
                src.left -= n
                item.left -= n
                db.add(Allocation(account_id=acc.id, source_txn_id=src.txn_id, item_txn_id=item.txn_id, amount=n))

        for t in txns:
            me = _Open(t.id, t.amount, t.merchant_key)
            if t.direction == "debit":
                for c in credits:
                    settle(c, me)
                items.append(me)
            else:
                first = []
                if t.id in purchase_of:
                    first = [i for i in items if i.txn_id and i.txn_id == purchase_of[t.id]]
                elif t.kind == "refund" and me.key:
                    first = [i for i in reversed(items) if i.key == me.key]
                for i in first + items:
                    if not me.left:
                        break
                    settle(me, i)
                credits.append(me)
            items = [i for i in items if i.left]
            credits = [c for c in credits if c.left]


def settlement_of(db: Session, t: Transaction) -> dict | None:
    """Expand a bank payment (or its card credit) into what it paid for. None if it is not a card payment."""
    acc = db.get(Account, t.account_id)
    link = db.scalar(select(TransferLink).where(
        TransferLink.status.in_(LIVE), TransferLink.type == "card_payment",
        (TransferLink.from_txn_id == t.id) | (TransferLink.to_txn_id == t.id)))
    bank = db.get(Transaction, link.from_txn_id) if link else (t if acc.type == "bank" else None)
    credit = db.get(Transaction, link.to_txn_id) if link else (t if acc.type == "card" and t.direction == "credit" else None)
    if not link and t.transfer_type != "card_payment":
        return None
    out = dict(bank=bank, card=credit, link=link, items=[], allocated=0, carried_forward=0,
               link_difference=(bank.amount - credit.amount) if link else 0,
               status="complete" if link else "breakdown_missing" if bank else "source_missing")
    if credit:
        statements = list(db.scalars(select(CardStatement).where(CardStatement.account_id == credit.account_id)
                                     .order_by(CardStatement.period_end)))
        for a in db.scalars(select(Allocation).where(Allocation.source_txn_id == credit.id)):
            item = db.get(Transaction, a.item_txn_id) if a.item_txn_id else None
            st = next((s for s in statements if item and item.date <= s.period_end), None)
            out["items"].append(dict(txn=item, amount=a.amount, statement=st))
            out["allocated"] += a.amount
        out["items"].sort(key=lambda i: (i["txn"].date if i["txn"] else date.min, i["txn"].id if i["txn"] else 0))
        out["carried_forward"] = credit.amount - out["allocated"]
    return out


def outstanding(db: Session, account_id: int) -> tuple[dict[int, int], int]:
    """-> ({purchase id: unpaid paise}, unpaid opening balance)."""
    paid: dict[int | None, int] = defaultdict(int)
    for a in db.scalars(select(Allocation).where(Allocation.account_id == account_id)):
        paid[a.item_txn_id] += a.amount
    txns = list(db.scalars(select(Transaction).where(Transaction.account_id == account_id, Transaction.deleted_at.is_(None))))
    left = {t.id: t.amount - paid[t.id] for t in txns if t.direction == "debit" and t.amount > paid[t.id]}
    return left, max(0, _opening(db, account_id, txns) - paid[None]) if _opening(db, account_id, txns) > 0 else 0


def statement_status(db: Session, s: CardStatement, cache: dict | None = None) -> dict:
    cache = {} if cache is None else cache
    if s.account_id not in cache:
        left, opening = outstanding(db, s.account_id)
        dates = {t.id: t.date for t in db.scalars(select(Transaction).where(Transaction.id.in_(left)))} if left else {}
        cache[s.account_id] = (left, opening, dates)
    left, opening, dates = cache[s.account_id]
    owed = opening + sum(v for i, v in left.items() if dates[i] <= s.period_end)
    unpaid = max(0, min(owed, s.total_due))
    check = None
    if s.previous_balance is not None:
        check = s.previous_balance + s.purchases + s.fees - s.credits - s.total_due
    return dict(unpaid=unpaid, status="paid" if unpaid == 0 else "unpaid" if unpaid == s.total_due else "part_paid",
                difference=check)
