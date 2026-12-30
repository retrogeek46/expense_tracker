from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import Db
from ..ingest.sms.ingest import balance_gaps, missing_from_statement
from ..models import Account, CardStatement, EmiPlan, Import, Transaction, TransferLink
from ..reconcile import links, run, settlement
from ..schemas import TransferIn, txn_out

router = APIRouter(tags=["reconciliation"])


@router.get("/transfers")
def transfers(db: Session = Db):
    return [dict(id=l.id, type=l.type, status=l.status, from_transaction=txn_out(db.get(Transaction, l.from_txn_id)),
                 to_transaction=txn_out(db.get(Transaction, l.to_txn_id))) for l in reversed(links.live_links(db))]


@router.get("/transfers/suggestions")
def suggestions(db: Session = Db):
    return [dict(type=k, from_transaction=txn_out(a), to_transaction=txn_out(b)) for a, b, k, sure in links.candidates(db) if not sure][:100]


@router.post("/transfers", status_code=201)
def add_transfer(body: TransferIn, db: Session = Db):
    l = links.link_manual(db, body.from_transaction_id, body.to_transaction_id)
    run(db)
    return dict(id=l.id, type=l.type, status=l.status)


@router.delete("/transfers/{link_id}", status_code=204)
def remove_transfer(link_id: int, db: Session = Db):
    l = db.get(TransferLink, link_id)
    if not l or l.status == "rejected":
        raise HTTPException(404, "link not found")
    links.unlink(db, l)
    run(db)


def statement_out(db, s: CardStatement, cache=None) -> dict:
    return dict(id=s.id, account_id=s.account_id, import_id=s.import_id, period_start=s.period_start, period_end=s.period_end,
                due_date=s.due_date, previous_balance_paise=s.previous_balance, purchases_paise=s.purchases, fees_paise=s.fees,
                credits_paise=s.credits, total_due_paise=s.total_due, minimum_due_paise=s.minimum_due,
                **{(k + "_paise" if k in ("unpaid", "difference") else k): v for k, v in settlement.statement_status(db, s, cache).items()})


@router.get("/card-statements")
def card_statements(account_id: int | None = None, db: Session = Db):
    stmt, cache = select(CardStatement).order_by(CardStatement.period_end.desc()), {}
    if account_id:
        stmt = stmt.where(CardStatement.account_id == account_id)
    return [statement_out(db, s, cache) for s in db.scalars(stmt)]


@router.get("/card-statements/{statement_id}")
def card_statement(statement_id: int, db: Session = Db):
    s = db.get(CardStatement, statement_id)
    if not s:
        raise HTTPException(404, "statement not found")
    left, _ = settlement.outstanding(db, s.account_id)
    stmt = select(Transaction).where(Transaction.account_id == s.account_id, Transaction.deleted_at.is_(None), Transaction.date <= s.period_end)
    if s.period_start:
        stmt = stmt.where(Transaction.date >= s.period_start)
    return {**statement_out(db, s), "transactions": [{**txn_out(t), "unpaid_paise": left.get(t.id, 0)}
                                                       for t in db.scalars(stmt.order_by(Transaction.date, Transaction.id))]}


@router.post("/reconciliation/run")
def rerun(db: Session = Db):
    run(db)
    return {"status": "ok"}


@router.get("/reconciliation/issues")
def issues(db: Session = Db):
    """Everything that does not add up yet, each with what would fix it."""
    out = []
    linked = {i for l in links.live_links(db) for i in (l.from_txn_id, l.to_txn_id)}
    accounts = {a.id: a for a in db.scalars(select(Account))}

    def add(type_, message, txn=None, **extra):
        out.append(dict(type=type_, message=message, transaction=txn_out(txn) if txn else None, **extra))

    for t in db.scalars(select(Transaction).where(Transaction.deleted_at.is_(None), Transaction.transfer_type == "card_payment",
                                                  Transaction.kind == "transfer").order_by(Transaction.date.desc())):
        if t.id in linked:
            continue
        if accounts[t.account_id].type == "card":
            add("payment_source_missing", "Card payment received, but the bank account it came from is not imported.", t)
        elif t.direction == "debit":
            add("breakdown_missing", "Card payment with no matching card statement. Upload the card statement covering this date.", t)
    for l in links.live_links(db):
        a, b = db.get(Transaction, l.from_txn_id), db.get(Transaction, l.to_txn_id)
        if a.amount != b.amount:
            add("link_difference", "The two sides of this transfer have different amounts.", a, difference_paise=a.amount - b.amount)
    cache = {}
    for s in db.scalars(select(CardStatement)):
        d = settlement.statement_status(db, s, cache)["difference"]
        if d:
            add("statement_mismatch", f"The {s.period_end:%b %Y} card statement does not add up.", difference_paise=d, card_statement_id=s.id)
    converted = set(db.scalars(select(EmiPlan.conversion_txn_id)))
    for t in db.scalars(select(Transaction).where(Transaction.deleted_at.is_(None), Transaction.transfer_type == "emi_conversion")):
        if t.id not in converted:
            add("emi_unmatched", "EMI conversion with no matching purchase. Create an EMI plan and choose the purchase.", t)
    for t in missing_from_statement(db):
        add("sms_not_on_statement", "This SMS entry is not on the statement that covers its date.", t)
    for g in balance_gaps(db):
        add("sms_balance_gap", "SMS balances do not follow; a transaction is probably missing.", **g)
    for acc in accounts.values():
        if acc.type != "bank":
            continue
        imps = list(db.scalars(select(Import).where(Import.account_id == acc.id, Import.status == "committed", Import.opening_balance.is_not(None),
                                                    Import.closing_balance.is_not(None), Import.period_start.is_not(None)).order_by(Import.period_start)))
        for a, b in zip(imps, imps[1:]):
            if b.period_start > a.period_end and a.closing_balance != b.opening_balance:
                add("statement_gap", f"{acc.name}: transactions are missing between {a.period_end:%d %b %Y} and {b.period_start:%d %b %Y}.",
                    difference_paise=b.opening_balance - a.closing_balance)
    return out
