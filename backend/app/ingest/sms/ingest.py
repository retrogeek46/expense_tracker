import hashlib
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import service
from ...categorize import seed_rules
from ...models import Account, SmsMessage, Transaction
from ...reconcile import run as reconcile
from .. import dedupe
from ..normalize import classify_kind
from .parser import Sms, classify


def find_account(db: Session, sms: Sms) -> Account | None:
    accs = [a for a in db.scalars(select(Account).where(Account.type != "cash", Account.archived.is_(False)))
            if a.institution.lower().startswith(sms.institution.lower()[:4])]
    if sms.tail:
        hits = [a for a in accs if a.last4 and (a.last4.endswith(sms.tail) or sms.tail.endswith(a.last4))]
        if len(hits) == 1:
            return hits[0]
        if hits:
            accs = hits
        elif any(a.last4 for a in accs):
            accs = [a for a in accs if not a.last4]  # digits known and none match: do not guess
    accs = [a for a in accs if (a.type == "card") == sms.is_card]
    return accs[0] if len(accs) == 1 else None


def ingest(db: Session, sender: str, text: str, received: datetime, run_reconcile=True) -> dict:
    parsed = classify(sender, text, received.date())
    if parsed is None:
        return {"status": "ignored"}  # deliberately not stored
    digest = hashlib.sha256(f"{sender.strip().upper()}|{text.strip()}|{received.isoformat()}".encode()).hexdigest()
    old = db.scalar(select(SmsMessage).where(SmsMessage.dedupe_hash == digest))
    if old:
        return {"status": "duplicate", "id": old.id, "transaction_id": old.transaction_id}
    msg = SmsMessage(dedupe_hash=digest, sender=sender.strip()[:40], text=text.strip(), received_at=received,
                     status=parsed.status, message=parsed.message,
                     parsed={k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in vars(parsed).items()})
    db.add(msg)
    acc = find_account(db, parsed)
    msg.account_id = acc.id if acc else None
    if parsed.status == "transaction":
        if not acc:
            msg.status = "review"
            msg.message = f"No single {parsed.institution} account matches" + (f" digits {parsed.tail}" if parsed.tail else "")
        else:
            msg.transaction_id = record(db, acc, parsed, text).id
            if run_reconcile:
                reconcile(db)
    db.flush()
    return {"status": msg.status, "id": msg.id, "transaction_id": msg.transaction_id}


def record(db: Session, acc: Account, p: Sms, text: str) -> Transaction:
    existing = dedupe.find_existing(db, acc.id, p.date, p.amount, p.direction, p.ref)
    if existing:
        return existing
    narration = f"SMS: {p.payee or text[:120]}"
    # The wording ("withdrawn at ATM", "payment received on card") says more than the payee alone.
    kind, ttype = classify_kind(acc.type, p.direction, text)
    if "withdrawn" in text.lower() and acc.type == "bank":
        kind, ttype = "transfer", "cash_withdrawal"
    payee = p.payee.split("@")[0].rstrip("0123456789._- ") if "@" in p.payee else p.payee
    known = seed_rules.match(payee, "expense")
    merchant = (known[0] if known else "") or payee.title()
    t = service.new_transaction(db, account=acc, date=p.date, amount=p.amount, direction=p.direction, narration=narration,
                                ref=p.ref, merchant=merchant or None, kind=kind, transfer_type=ttype, source="sms",
                                provisional=True)
    t.kind_source = "auto"
    if p.ref and not t.ref:
        t.ref = p.ref
        t.ref_key = f"{p.ref}|{p.amount}|{p.direction}"
    return t


def balance_gaps(db: Session) -> list[dict]:
    """Two SMS balances should differ by exactly what happened between them."""
    out = []
    msgs = db.scalars(select(SmsMessage).where(SmsMessage.status == "transaction", SmsMessage.transaction_id.is_not(None))
                      .order_by(SmsMessage.account_id, SmsMessage.received_at, SmsMessage.id)).all()
    linked = {m.transaction_id for m in msgs}
    for a, b in zip(msgs, msgs[1:]):
        if a.account_id != b.account_id or a.parsed.get("balance") is None or b.parsed.get("balance") is None:
            continue
        t = db.get(Transaction, b.transaction_id)
        gap = b.parsed["balance"] - a.parsed["balance"] - t.signed
        if not gap:
            continue
        between = db.scalars(select(Transaction).where(
            Transaction.account_id == a.account_id, Transaction.deleted_at.is_(None), Transaction.id.not_in(linked),
            Transaction.date.between(a.received_at.date(), b.received_at.date()))).all()
        if gap != sum(x.signed for x in between):
            out.append(dict(account_id=a.account_id, after=a.received_at, before=b.received_at, gap_paise=gap))
    return out


def missing_from_statement(db: Session) -> list[Transaction]:
    """SMS entries whose dates a later statement covered without containing them."""
    from ...models import Import
    out = []
    imports = db.scalars(select(Import).where(Import.status == "committed", Import.period_end.is_not(None))).all()
    for t in db.scalars(select(Transaction).where(Transaction.provisional, Transaction.deleted_at.is_(None))):
        if any(i.account_id == t.account_id and i.period_start <= t.date <= i.period_end - timedelta(days=3) for i in imports):
            out.append(t)
    return out
