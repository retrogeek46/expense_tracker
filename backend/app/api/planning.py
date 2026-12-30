from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import service
from ..auth import Db
from ..config import utcnow
from ..models import Alert, Budget, Category, EmiPlan, MutedMerchant, RecurringSeries, Transaction
from ..planning import bills, budgets, emi
from ..reconcile import run as reconcile
from ..schemas import BudgetIn, DismissIn, EmiIn, RecurringPatch
from .setup import find, save

router = APIRouter(tags=["planning"])


@router.get("/budgets")
def list_budgets(db: Session = Db):
    return budgets.status(db)


def _budget_category(db, category_id):
    if find(db, Category, category_id).type != "expense":
        raise HTTPException(422, "Budgets apply to expense categories")


@router.post("/budgets", status_code=201)
def add_budget(body: BudgetIn, db: Session = Db):
    _budget_category(db, body.category_id)
    b = save(db, Budget(**body.model_dump()), "This category already has a budget")
    return dict(id=b.id, category_id=b.category_id, limit_paise=b.monthly_limit)


@router.put("/budgets/{budget_id}")
def edit_budget(budget_id: int, body: BudgetIn, db: Session = Db):
    b = find(db, Budget, budget_id)
    _budget_category(db, body.category_id)
    b.category_id, b.monthly_limit = body.category_id, body.monthly_limit
    save(db, b, "This category already has a budget")
    return dict(id=b.id, category_id=b.category_id, limit_paise=b.monthly_limit)


@router.delete("/budgets/{budget_id}", status_code=204)
def delete_budget(budget_id: int, db: Session = Db):
    db.delete(find(db, Budget, budget_id))


@router.get("/emi-plans")
def plans(db: Session = Db):
    return [emi.view(db, p) for p in db.scalars(select(EmiPlan).order_by(EmiPlan.start_date.desc()))]


def _plan(db: Session, p: EmiPlan, body: EmiIn):
    service.get_account(db, body.account_id)
    for i, side in ((body.purchase_txn_id, "debit"), (body.conversion_txn_id, "credit")):
        if i is not None:
            t = service.get_txn(db, i)
            if t.direction != side or t.account_id != body.account_id:
                raise HTTPException(422, f"Transaction {i} must be a {side} on the same account")
    for k, v in body.model_dump().items():
        setattr(p, k, v)
    p.source = "manual"
    db.add(p)
    db.flush()
    if p.conversion_txn_id:
        c = db.get(Transaction, p.conversion_txn_id)
        c.kind, c.transfer_type = "transfer", "emi_conversion"
        c.category_id, c.category_source = None, "none"
    reconcile(db)
    return emi.view(db, p)


@router.post("/emi-plans", status_code=201)
def add_plan(body: EmiIn, db: Session = Db):
    return _plan(db, EmiPlan(), body)


@router.put("/emi-plans/{plan_id}")
def edit_plan(plan_id: int, body: EmiIn, db: Session = Db):
    return _plan(db, find(db, EmiPlan, plan_id), body)


@router.delete("/emi-plans/{plan_id}", status_code=204)
def delete_plan(plan_id: int, db: Session = Db):
    p = find(db, EmiPlan, plan_id)
    for t in db.scalars(select(Transaction).where(Transaction.emi_plan_id == p.id)):
        t.emi_plan_id = None
    db.flush()
    db.delete(p)
    db.flush()
    reconcile(db)


@router.get("/bills/upcoming")
def upcoming(days: int = 45, db: Session = Db):
    return bills.upcoming(db, min(max(days, 1), 365))


def series_out(s: RecurringSeries) -> dict:
    return dict(id=s.id, merchant_key=s.merchant_key, name=s.name, category_id=s.category_id, interval_days=s.interval_days,
                amount_paise=s.amount, last_date=s.last_date, next_date=s.next_date, status=s.status,
                yearly_paise=s.amount * (12 if s.interval_days == 30 else round(365 / s.interval_days)))


@router.get("/recurring")
def recurring(db: Session = Db):
    return [series_out(s) for s in db.scalars(select(RecurringSeries).order_by(RecurringSeries.status, RecurringSeries.next_date))]


@router.patch("/recurring/{series_id}")
def edit_recurring(series_id: int, body: RecurringPatch, db: Session = Db):
    s = find(db, RecurringSeries, series_id)
    s.status = body.status
    return series_out(s)


@router.get("/alerts")
def alerts(include_dismissed: bool = False, db: Session = Db):
    stmt = select(Alert).order_by(Alert.id.desc()).limit(200)
    if not include_dismissed:
        stmt = stmt.where(Alert.dismissed_at.is_(None))
    return [dict(id=a.id, type=a.type, severity=a.severity, title=a.title, body=a.body, transaction_id=a.transaction_id,
                 can_mute=bool(a.merchant_key), created_at=a.created_at.isoformat() + "Z", delivered=a.delivered_at is not None)
            for a in db.scalars(stmt)]


@router.post("/alerts/{alert_id}/dismiss")
def dismiss(alert_id: int, body: DismissIn = DismissIn(), db: Session = Db):
    a = find(db, Alert, alert_id)
    a.dismissed_at = utcnow()
    if body.mute_merchant and a.merchant_key and not db.get(MutedMerchant, a.merchant_key):
        db.add(MutedMerchant(merchant_key=a.merchant_key))
    return {"status": "dismissed"}
