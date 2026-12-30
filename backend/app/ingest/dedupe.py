"""Duplicate detection by count, not by "have I seen this before".

Two ₹200 coffees on one day are both real. So each incoming row claims at most one
existing transaction, and only rows left without a partner are new.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import Transaction
from .normalize import fingerprint, parse_narration, ref_key

NEAR_DAYS = 3


@dataclass
class Verdict:
    status: str  # new | duplicate | merge | flagged
    message: str = ""
    target: int | None = None


def _pool(db: Session, account_id: int, start: date, end: date) -> list[Transaction]:
    # Rows you deleted stay in the pool, so re-importing does not bring them back.
    return list(db.scalars(select(Transaction).where(
        Transaction.account_id == account_id,
        or_(Transaction.deleted_at.is_(None), Transaction.deleted_reason != "revert"),
        Transaction.date.between(start - timedelta(days=45), end + timedelta(days=45)),
    ).order_by(Transaction.id)))


def unconfirmed(t: Transaction) -> bool:
    return t.import_id is None and t.deleted_at is None


def judge(db: Session, account_id: int, rows: list[dict | None]) -> list[Verdict | None]:
    dates = [date.fromisoformat(r["date"]) for r in rows if r]
    if not dates:
        return [None] * len(rows)
    pool = _pool(db, account_id, min(dates), max(dates))
    by_ref, by_fp = defaultdict(list), defaultdict(list)
    for t in pool:
        if t.ref_key:
            by_ref[t.ref_key].append(t)
        by_fp[t.fingerprint].append(t)
    claimed: set[int] = set()
    out: list[Verdict | None] = [None] * len(rows)

    def claim(cands):
        t = next((c for c in cands if c.id not in claimed), None)
        if t:
            claimed.add(t.id)
        return t

    refs = {}
    for i, r in enumerate(rows):
        if r:
            refs[i] = parse_narration(r["narration"], r["ref"]).ref
    for i, r in enumerate(rows):  # exact pass
        if not r:
            continue
        t = None
        if refs[i]:
            t = claim(by_ref[ref_key(refs[i], r["amount"], r["direction"])])
        if t is None:
            fp = fingerprint(date.fromisoformat(r["date"]), r["amount"], r["direction"], r["narration"])
            t = claim([c for c in by_fp[fp] if not (refs[i] and c.ref and c.ref != refs[i])])
        if t is None:
            continue
        if unconfirmed(t):
            out[i] = Verdict("merge", "Confirms an entry you already have", t.id)
        else:
            why = "You deleted this earlier" if t.deleted_at else "Already imported"
            out[i] = Verdict("duplicate", why, t.id)

    for i, r in enumerate(rows):  # near pass
        if not r or out[i]:
            continue
        d, payee = date.fromisoformat(r["date"]), parse_narration(r["narration"], r["ref"]).payee.upper()
        near = [t for t in pool if t.id not in claimed and t.deleted_at is None and t.amount == r["amount"]
                and t.direction == r["direction"] and abs((t.date - d).days) <= NEAR_DAYS
                and not (refs[i] and t.ref and t.ref != refs[i])]
        near.sort(key=lambda t: (not (t.merchant_key and t.merchant_key.split()[0] in payee), abs((t.date - d).days), t.id))
        entry = next((t for t in near if unconfirmed(t)), None)
        if entry:
            claimed.add(entry.id)
            out[i] = (Verdict("merge", "Confirms an SMS entry", entry.id) if entry.provisional else
                      Verdict("flagged", "Looks like an entry you added by hand", entry.id))
            continue
        same_day = next((t for t in near if t.date == d and t.import_id is not None), None)
        if same_day:
            claimed.add(same_day.id)
            out[i] = Verdict("flagged", "Same date and amount as an imported transaction, but the description differs", same_day.id)
        else:
            out[i] = Verdict("new")
    return out


def find_existing(db: Session, account_id: int, d: date, amount: int, direction: str, ref: str) -> Transaction | None:
    """For an SMS that arrives after its statement or manual entry."""
    from ..models import SmsMessage
    taken = select(SmsMessage.transaction_id).where(SmsMessage.transaction_id.is_not(None))
    base = select(Transaction).where(Transaction.account_id == account_id, Transaction.amount == amount,
                                     Transaction.direction == direction, Transaction.id.not_in(taken),
                                     or_(Transaction.deleted_at.is_(None), Transaction.deleted_reason != "revert"))
    if ref:
        if t := db.scalar(base.where(Transaction.ref == ref)):
            return t
    near = db.scalars(base.where(Transaction.date.between(d - timedelta(days=1), d + timedelta(days=NEAR_DAYS)),
                                 Transaction.deleted_at.is_(None))).all()
    near = [t for t in near if not (ref and t.ref and t.ref != ref)]
    return min(near, key=lambda t: abs((t.date - d).days), default=None)
