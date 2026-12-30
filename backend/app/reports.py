"""Every total in the app comes from `lines()`, so the counting rules live in one place.

spent: an expense counts on its own date.
paid:  bank and cash spending is the same, but a card purchase counts when money left the bank for it.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .config import get_settings
from .models import Account, Allocation, Category, EmiPlan, Transaction, TransferLink
from .reconcile import settlement
from .reconcile.links import LIVE


@dataclass
class Line:
    date: date
    account_id: int
    category_id: int | None
    amount: int          # paise; refunds are negative
    side: str            # spend | income | investment
    txn: Transaction


def _load(db: Session) -> list[Transaction]:
    return list(db.scalars(select(Transaction).where(Transaction.deleted_at.is_(None))
                           .options(selectinload(Transaction.splits), selectinload(Transaction.tags))))


def _parts(t: Transaction, amount: int) -> list[tuple[int | None, int]]:
    """Share `amount` across the splits; the last takes the rounding so nothing is lost."""
    if not t.splits:
        return [(t.category_id, amount)]
    out, left = [], amount
    for s in t.splits[:-1]:
        n = amount * s.amount // t.amount
        out.append((s.category_id, n))
        left -= n
    return out + [(t.splits[-1].category_id, left)]


def lines(db: Session, basis: str = "spent") -> list[Line]:
    txns = _load(db)
    by_id = {t.id: t for t in txns}
    cards = set(db.scalars(select(Account.id).where(Account.type == "card")))
    out: list[Line] = []

    def add(t, when, account, amount, sign=1, categories_of=None):
        for cat, n in _parts(categories_of or t, amount):
            if n:
                out.append(Line(when, account, cat, sign * n, "spend", t))

    for t in txns:
        if t.kind in ("income", "investment"):
            sign = 1 if (t.direction == "credit") == (t.kind == "income") else -1
            out += [Line(t.date, t.account_id, c, sign * n, t.kind, t) for c, n in _parts(t, t.amount)]
        elif t.kind in ("expense", "refund") and not (basis == "paid" and t.account_id in cards):
            add(t, t.date, t.account_id, t.amount, 1 if t.direction == "debit" else -1)

    if basis == "paid":
        plans = {p.id: p for p in db.scalars(select(EmiPlan))}
        bank_side = {l.to_txn_id: by_id.get(l.from_txn_id) for l in db.scalars(
            select(TransferLink).where(TransferLink.status.in_(LIVE), TransferLink.type == "card_payment"))}
        for a in db.scalars(select(Allocation)):
            src, item = by_id.get(a.source_txn_id), by_id.get(a.item_txn_id)
            if src is None or item is None or src.transfer_type == "emi_conversion":
                continue  # opening balance: reported separately as unexplained
            counts_as = item
            if item.kind == "transfer":
                plan = plans.get(item.emi_plan_id)
                counts_as = by_id.get(plan.purchase_txn_id) if plan and item.transfer_type == "emi_principal" else None
                if counts_as is None:
                    continue
            if src.kind == "refund":
                # A refund pays for one purchase while cancelling another: net zero, right categories.
                add(item, src.date, src.account_id, a.amount, 1, counts_as)
                add(src, src.date, src.account_id, a.amount, -1)
            else:
                bank = bank_side.get(src.id)
                add(item, bank.date if bank else src.date, bank.account_id if bank else src.account_id, a.amount, 1, counts_as)
    return out


def select_lines(db: Session, start: date, end: date, basis="spent", account_id: int | None = None) -> list[Line]:
    return [l for l in lines(db, basis) if start <= l.date <= end and (account_id is None or l.account_id == account_id)]


def _totals(ls: list[Line]) -> dict:
    t = defaultdict(int)
    for l in ls:
        t[l.side] += l.amount
    return dict(spend_paise=t["spend"], income_paise=t["income"], investment_paise=t["investment"],
                net_paise=t["income"] - t["spend"])


def cash_wallet(db: Session) -> dict:
    """Withdrawn minus logged cash spending."""
    withdrawn = logged = 0
    cash = set(db.scalars(select(Account.id).where(Account.type == "cash")))
    for t in _load(db):
        if t.transfer_type == "cash_withdrawal":
            withdrawn += t.amount
        elif t.account_id in cash:
            logged -= t.signed
    return dict(withdrawn_paise=withdrawn, logged_paise=logged, unlogged_paise=withdrawn - logged)


def unexplained(db: Session, start: date, end: date) -> dict:
    """Money that left the bank but whose purchases we cannot see."""
    linked = {l.from_txn_id for l in db.scalars(select(TransferLink).where(TransferLink.status.in_(LIVE)))}
    missing = opening = 0
    txns = {t.id: t for t in _load(db)}
    for t in txns.values():
        if t.transfer_type == "card_payment" and t.direction == "debit" and t.id not in linked and start <= t.date <= end:
            missing += t.amount
    for a in db.scalars(select(Allocation).where(Allocation.item_txn_id.is_(None))):
        src = txns.get(a.source_txn_id)
        if src and start <= src.date <= end:
            opening += a.amount
    return dict(card_payment_breakdown_missing_paise=missing, earlier_card_balance_paise=opening)


def summary(db: Session, start: date, end: date, basis: str, account_id: int | None) -> dict:
    span = (end - start).days + 1
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=span - 1)
    if start.day == 1 and (end + timedelta(days=1)).day == 1:  # whole months compare with whole months
        months = (end.year - start.year) * 12 + end.month - start.month + 1
        y, m = divmod(start.year * 12 + start.month - 1 - months, 12)
        prev_start = date(y, m + 1, 1)
    everything = lines(db, basis)

    def window(a, b):
        return [l for l in everything if a <= l.date <= b and (account_id is None or l.account_id == account_id)]
    cur = window(start, end)
    unpaid = 0
    for acc in db.scalars(select(Account).where(Account.type == "card")):
        left, opening = settlement.outstanding(db, acc.id)
        unpaid += sum(left.values()) + opening
    spend = [l for l in cur if l.side == "spend"]
    low = get_settings().review_below
    return dict(start=start, end=end, basis=basis, current=_totals(cur), previous=_totals(window(prev_start, prev_end)),
                previous_start=prev_start, previous_end=prev_end,
                uncategorized_count=len({l.txn.id for l in spend if l.category_id is None}),
                uncategorized_paise=sum(l.amount for l in spend if l.category_id is None),
                needs_review_count=len({l.txn.id for l in cur if not l.txn.splits and (
                    l.txn.category_id is None or (l.txn.category_confidence or 0) < low)}),
                transaction_count=len({l.txn.id for l in cur}), unpaid_card_paise=unpaid, cash=cash_wallet(db),
                unexplained=unexplained(db, start, end))


def by_category(db: Session, start, end, basis, account_id, side="spend") -> list[dict]:
    cats = {c.id: c for c in db.scalars(select(Category))}
    total, count = defaultdict(int), defaultdict(set)
    for l in select_lines(db, start, end, basis, account_id):
        if l.side == side:
            total[l.category_id] += l.amount
            count[l.category_id].add(l.txn.id)
    return sorted((dict(category_id=c, name=cats[c].name if c in cats else "Uncategorized",
                        parent_id=cats[c].parent_id if c in cats else None, amount_paise=n, count=len(count[c]))
                   for c, n in total.items()), key=lambda r: -r["amount_paise"])


def by_merchant(db: Session, start, end, basis, account_id, limit=20) -> list[dict]:
    total, count, name = defaultdict(int), defaultdict(set), {}
    for l in select_lines(db, start, end, basis, account_id):
        if l.side == "spend":
            key = l.txn.merchant_key or "?"
            total[key] += l.amount
            count[key].add(l.txn.id)
            name[key] = l.txn.merchant or "Unknown"
    rows = [dict(merchant_key=k, merchant=name[k], amount_paise=n, count=len(count[k])) for k, n in total.items()]
    return sorted(rows, key=lambda r: -r["amount_paise"])[:limit]


def by_tag(db: Session, start, end, basis, account_id) -> list[dict]:
    total, count, names = defaultdict(int), defaultdict(set), {}
    for l in select_lines(db, start, end, basis, account_id):
        if l.side == "spend":
            for tag in l.txn.tags:
                total[tag.id] += l.amount
                count[tag.id].add(l.txn.id)
                names[tag.id] = tag.name
    return sorted((dict(tag_id=i, name=names[i], amount_paise=n, count=len(count[i])) for i, n in total.items()),
                  key=lambda r: -r["amount_paise"])


def trend(db: Session, start, end, basis, account_id, category_id=None) -> list[dict]:
    months, d = {}, start.replace(day=1)
    while d <= end:
        months[d.strftime("%Y-%m")] = defaultdict(int)
        d = (d + timedelta(days=32)).replace(day=1)
    for l in select_lines(db, start, end, basis, account_id):
        if category_id is None or l.category_id == category_id:
            months[l.date.strftime("%Y-%m")][l.side] += l.amount
    return [dict(month=m, spend_paise=v["spend"], income_paise=v["income"], investment_paise=v["investment"])
            for m, v in months.items()]
