"""Keep an EMI purchase counting once.

The purchase counts in full on its date. The bank then credits it back ("conversion")
and bills principal monthly: both are transfers. Interest, fees and GST are real extra cost.
"""
import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..categorize import engine
from ..models import EmiPlan, Transaction

_MONTHS = re.compile(r"\b(\d{1,2}) ?(?:M|MONTHS?|MTHS?|EMIS?)\b|\b\d{1,2} ?/ ?(\d{1,2})\b", re.I)


def principal_lines(db: Session, plan_id: int) -> list[Transaction]:
    return list(db.scalars(select(Transaction).where(
        Transaction.emi_plan_id == plan_id, Transaction.direction == "debit", Transaction.deleted_at.is_(None))
        .order_by(Transaction.date)))


def run(db: Session):
    plans = list(db.scalars(select(EmiPlan)))
    for p in list(plans):
        if p.source == "auto":
            pair = [db.get(Transaction, i) if i else None for i in (p.purchase_txn_id, p.conversion_txn_id)]
            if any(t is None or t.deleted_at for t in pair):
                for t in db.scalars(select(Transaction).where(Transaction.emi_plan_id == p.id)):
                    t.emi_plan_id = None
                plans.remove(p)
                db.delete(p)
    db.flush()
    converted = {p.conversion_txn_id for p in plans}
    bought = {p.purchase_txn_id for p in plans}
    for c in db.scalars(select(Transaction).where(Transaction.transfer_type == "emi_conversion", Transaction.deleted_at.is_(None))
                        .order_by(Transaction.date)):
        if c.id in converted:
            continue
        same = [t for t in db.scalars(select(Transaction).where(
            Transaction.account_id == c.account_id, Transaction.direction == "debit", Transaction.kind == "expense",
            Transaction.amount == c.amount, Transaction.deleted_at.is_(None),
            Transaction.date.between(c.date - timedelta(days=60), c.date))) if t.id not in bought]
        if len(same) == 1:
            m = _MONTHS.search(c.narration)
            plan = EmiPlan(account_id=c.account_id, description=same[0].merchant or same[0].narration[:80], principal=c.amount,
                           months=int(m[1] or m[2]) if m else None, start_date=c.date, purchase_txn_id=same[0].id,
                           conversion_txn_id=c.id, source="auto")
            db.add(plan)
            db.flush()
            plans.append(plan)
            bought.add(same[0].id)
    for t in db.scalars(select(Transaction).where(Transaction.deleted_at.is_(None), Transaction.direction == "debit",
                                                  Transaction.kind_source != "manual").order_by(Transaction.date)):
        if t.emi_plan_id is None and t.transfer_type != "emi_principal":
            continue
        if t.emi_plan_id is None:
            open_plans = [p for p in plans if p.account_id == t.account_id and p.start_date <= t.date
                          and sum(x.amount for x in principal_lines(db, p.id)) + t.amount <= p.principal]
            named = [p for p in open_plans if p.description and p.description.split()[0].upper() in t.narration.upper()]
            pick = named if len(named) == 1 else open_plans
            if len(pick) == 1:
                t.emi_plan_id = pick[0].id
                db.flush()
        plan = db.get(EmiPlan, t.emi_plan_id) if t.emi_plan_id else None
        # Without a known purchase, the instalment is the only trace of the spend, so it must count.
        want = ("transfer", "emi_principal") if plan and plan.purchase_txn_id else ("expense", "emi_principal")
        if (t.kind, t.transfer_type) != want:
            t.kind, t.transfer_type = want
            engine.categorize(db, t)
    db.flush()


def view(db: Session, p: EmiPlan) -> dict:
    lines = principal_lines(db, p.id)
    billed = sum(t.amount for t in lines)
    interest = 0
    if len(list(db.scalars(select(EmiPlan.id).where(EmiPlan.account_id == p.account_id)))) == 1:
        # Interest lines name no plan, so only attribute them when there is no doubt.
        interest = sum(t.amount for t in db.scalars(select(Transaction).where(
            Transaction.account_id == p.account_id, Transaction.deleted_at.is_(None), Transaction.direction == "debit",
            Transaction.kind == "expense", Transaction.date >= p.start_date, Transaction.narration.ilike("%EMI%"),
            Transaction.emi_plan_id.is_(None))))
    return dict(id=p.id, account_id=p.account_id, description=p.description, principal_paise=p.principal, months=p.months,
                start_date=p.start_date, purchase_txn_id=p.purchase_txn_id, conversion_txn_id=p.conversion_txn_id,
                source=p.source, billed_paise=billed, remaining_paise=max(0, p.principal - billed),
                instalments_billed=len(lines), instalments_left=max(0, p.months - len(lines)) if p.months else None,
                interest_paise=interest)
