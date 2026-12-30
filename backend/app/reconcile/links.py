"""Pair the two sides of money moving between your own accounts."""
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import service
from ..categorize import engine
from ..ingest.normalize import classify_kind
from ..models import Account, Transaction, TransferLink

LIVE = ("auto", "manual")


def live_links(db: Session) -> list[TransferLink]:
    return list(db.scalars(select(TransferLink).where(TransferLink.status.in_(LIVE))))


def link_for(db: Session, txn_id: int) -> TransferLink | None:
    return db.scalar(select(TransferLink).where(
        TransferLink.status.in_(LIVE), or_(TransferLink.from_txn_id == txn_id, TransferLink.to_txn_id == txn_id)))


def run(db: Session):
    for link in live_links(db):
        a, b = db.get(Transaction, link.from_txn_id), db.get(Transaction, link.to_txn_id)
        broken = a.deleted_at or b.deleted_at or a.direction != "debit" or b.direction != "credit" or a.account_id == b.account_id
        moved = link.status == "auto" and (a.amount != b.amount or a.kind != "transfer" or b.kind != "transfer")
        if broken or moved:
            db.delete(link)
            db.flush()
            for t in (a, b):
                _reset_kind(db, t)
    db.flush()
    for a, b, kind, sure in candidates(db):
        if sure:
            _apply(db, a, b, kind, "auto")
    db.flush()


def candidates(db: Session) -> list[tuple[Transaction, Transaction, str, bool]]:
    """(money out, money in, type, certain?) for every plausible unlinked pair."""
    accounts = {a.id: a for a in db.scalars(select(Account))}
    every = db.scalars(select(TransferLink)).all()
    used = {i for l in every if l.status in LIVE for i in (l.from_txn_id, l.to_txn_id)}
    rejected = {(l.from_txn_id, l.to_txn_id) for l in every if l.status == "rejected"}
    txns = db.scalars(select(Transaction).where(Transaction.deleted_at.is_(None)).order_by(Transaction.date, Transaction.id))
    outs: dict[int, list[Transaction]] = {}
    ins: list[Transaction] = []
    for t in txns:
        if t.id in used or (t.kind_source == "manual" and t.kind != "transfer"):
            continue
        acc = accounts[t.account_id]
        if t.direction == "debit" and acc.type == "bank" and t.transfer_type != "cash_withdrawal":
            outs.setdefault(t.amount, []).append(t)
        elif t.direction == "credit" and acc.type != "cash" and t.kind != "refund" and not (
                acc.type == "card" and t.transfer_type != "card_payment"):
            ins.append(t)

    pairs = []  # (out, in, type, clue strength)
    for b in ins:
        card = accounts[b.account_id].type == "card"
        for a in outs.get(b.amount, []):
            if a.account_id == b.account_id or (a.id, b.id) in rejected:
                continue
            gap = (b.date - a.date).days
            if card and -3 <= gap <= 5:
                acc, text = accounts[b.account_id], a.narration.upper()
                exact = bool(acc.last4 and acc.last4 in text)
                clue = 2 if exact else 1 if a.transfer_type == "card_payment" or (
                    acc.institution and acc.institution.upper() in text and "CARD" in text) else 0
                other = next((o for o in accounts.values() if o.type == "card" and o.id != acc.id and o.last4 and o.last4 in text), None)
                if not (other and not exact):
                    pairs.append((a, b, "card_payment", clue))
            elif not card and -1 <= gap <= 3 and a.transfer_type != "card_payment":
                same_ref = bool(a.ref and a.ref == b.ref)
                hint = "self" in (a.transfer_type, b.transfer_type)
                pairs.append((a, b, "self", 2 if same_ref else 1 if hint else 0))
    result = []
    for a, b, kind, clue in pairs:
        rivals = [p for p in pairs if (p[0] is a) != (p[1] is b)]
        result.append((a, b, kind, clue > 0 and all(p[3] < clue for p in rivals)))
    return result


def _apply(db: Session, a: Transaction, b: Transaction, kind: str, status: str) -> TransferLink:
    link = db.scalar(select(TransferLink).where(TransferLink.from_txn_id == a.id, TransferLink.to_txn_id == b.id))
    if not link:
        link = TransferLink(from_txn_id=a.id, to_txn_id=b.id)
        db.add(link)
    link.type, link.status = kind, status
    for t in (a, b):
        t.splits = []
        t.kind, t.transfer_type = "transfer", kind
        t.category_id, t.category_source, t.category_confidence = None, "none", None
        db.flush()
        engine._drop_job(db, t)
        service.audit(db, t, "linked", {"with": b.id if t is a else a.id, "by": status})
    return link


def _reset_kind(db: Session, t: Transaction):
    if t.kind_source == "manual" or t.deleted_at:
        return
    t.kind, t.transfer_type = classify_kind(db.get(Account, t.account_id).type, t.direction, t.narration)
    engine.categorize(db, t)


def link_manual(db: Session, from_id: int, to_id: int) -> TransferLink:
    a, b = service.get_txn(db, from_id), service.get_txn(db, to_id)
    if a.direction != "debit" or b.direction != "credit" or a.account_id == b.account_id:
        raise HTTPException(422, "Link a debit in one account to a credit in another")
    for t in (a, b):
        old = link_for(db, t.id)
        if old and {old.from_txn_id, old.to_txn_id} != {a.id, b.id}:
            raise HTTPException(409, f"Transaction {t.id} is already linked; unlink it first")
    kind = "card_payment" if db.get(Account, b.account_id).type == "card" else "self"
    return _apply(db, a, b, kind, "manual")


def unlink(db: Session, link: TransferLink):
    """Remembered as rejected, so the same pair is not linked again automatically."""
    link.status = "rejected"
    db.flush()
    for i in (link.from_txn_id, link.to_txn_id):
        t = db.get(Transaction, i)
        _reset_kind(db, t)
        service.audit(db, t, "unlinked")
