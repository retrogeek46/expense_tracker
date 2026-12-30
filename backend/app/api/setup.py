import re

from fastapi import APIRouter, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import service
from ..auth import Db, encrypt
from ..categorize import engine
from ..models import Account, Category, Rule, Tag, Transaction
from ..reconcile import run as reconcile
from ..schemas import AccountIn, CategoryIn, RuleIn, TagIn, txn_out

router = APIRouter(tags=["setup"])


def find(db: Session, model, id_: int):
    x = db.get(model, id_)
    if not x:
        raise HTTPException(404, f"{model.__name__.lower()} not found")
    return x


def save(db: Session, x, message: str):
    db.add(x)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, message) from None
    return x


def account_out(a: Account, n: int = 0) -> dict:
    return dict(id=a.id, name=a.name, type=a.type, institution=a.institution, last4=a.last4, currency=a.currency,
                archived=a.archived, has_pdf_password=bool(a.pdf_password_enc), transaction_count=n)


def _fill(a: Account, body: AccountIn):
    a.name, a.type, a.institution, a.last4, a.archived = body.name, body.type, body.institution, body.last4, body.archived
    if body.pdf_password is not None:
        a.pdf_password_enc = encrypt(body.pdf_password) if body.pdf_password else None
    return a


@router.get("/accounts")
def accounts(db: Session = Db):
    counts = dict(db.execute(select(Transaction.account_id, func.count()).where(Transaction.deleted_at.is_(None))
                             .group_by(Transaction.account_id)).all())
    return [account_out(a, counts.get(a.id, 0)) for a in db.scalars(select(Account).order_by(Account.type, Account.name))]


@router.post("/accounts", status_code=201)
def add_account(body: AccountIn, db: Session = Db):
    return account_out(save(db, _fill(Account(), body), "An account with this name exists"))


@router.put("/accounts/{account_id}")
def edit_account(account_id: int, body: AccountIn, db: Session = Db):
    a = find(db, Account, account_id)
    if a.type != body.type and db.scalar(select(Transaction.id).where(Transaction.account_id == a.id).limit(1)):
        raise HTTPException(409, "The type cannot change once the account has transactions")
    save(db, _fill(a, body), "An account with this name exists")
    reconcile(db)
    return account_out(a)


@router.delete("/accounts/{account_id}", status_code=204)
def delete_account(account_id: int, db: Session = Db):
    a = find(db, Account, account_id)
    db.delete(a)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "This account has history. Archive it instead.") from None


def category_out(c: Category) -> dict:
    return dict(id=c.id, slug=c.slug, name=c.name, type=c.type, parent_id=c.parent_id)


def _check_parent(db, c_id, body: CategoryIn):
    if body.parent_id is None:
        return
    p = find(db, Category, body.parent_id)
    if p.id == c_id or p.parent_id or p.type != body.type or (c_id and db.scalar(select(Category.id).where(Category.parent_id == c_id))):
        raise HTTPException(422, "The parent must be another top-level category of the same type (two levels at most)")


@router.get("/categories")
def categories(db: Session = Db):
    return [category_out(c) for c in db.scalars(select(Category).order_by(Category.type, Category.name))]


@router.post("/categories", status_code=201)
def add_category(body: CategoryIn, db: Session = Db):
    _check_parent(db, None, body)
    slug = re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-") or "category"
    return category_out(save(db, Category(slug=slug[:60], **body.model_dump()), "A category like this exists"))


@router.put("/categories/{category_id}")
def edit_category(category_id: int, body: CategoryIn, db: Session = Db):
    c = find(db, Category, category_id)
    _check_parent(db, c.id, body)
    if c.type != body.type and db.scalar(select(Transaction.id).where(Transaction.category_id == c.id).limit(1)):
        raise HTTPException(409, "The type cannot change while transactions use this category")
    c.name, c.type, c.parent_id = body.name, body.type, body.parent_id
    return category_out(c)


@router.delete("/categories/{category_id}", status_code=204)
def delete_category(category_id: int, move_to: int | None = None, db: Session = Db):
    """Its transactions move to `move_to`, or are categorized again."""
    c = find(db, Category, category_id)
    if move_to is not None and (move_to == c.id or find(db, Category, move_to).type != c.type):
        raise HTTPException(422, "Choose another category of the same type")
    for t in db.scalars(select(Transaction).where(Transaction.category_id == c.id)):
        t.category_id = move_to
        if move_to is None:
            t.category_source = "none"
    db.flush()
    db.delete(c)
    db.flush()
    if move_to is None:
        engine.recategorize_all(db)


def rule_out(r: Rule) -> dict:
    return dict(id=r.id, name=r.name, priority=r.priority, enabled=r.enabled, match_type=r.match_type, pattern=r.pattern,
                account_id=r.account_id, min_amount_paise=r.min_amount, max_amount_paise=r.max_amount, category_id=r.category_id,
                set_kind=r.set_kind, tag_id=r.tag_id)


def _check_rule(db, body: RuleIn):
    service.check_category(db, body.category_id)
    if body.account_id is not None:
        service.get_account(db, body.account_id)
    if body.tag_id is not None:
        find(db, Tag, body.tag_id)


@router.get("/rules")
def rules(db: Session = Db):
    return [rule_out(r) for r in db.scalars(select(Rule).order_by(Rule.priority, Rule.id))]


@router.post("/rules", status_code=201)
def add_rule(body: RuleIn, db: Session = Db):
    _check_rule(db, body)
    return rule_out(save(db, Rule(**body.model_dump()), "This rule could not be saved"))


@router.put("/rules/{rule_id}")
def edit_rule(rule_id: int, body: RuleIn, db: Session = Db):
    r = find(db, Rule, rule_id)
    _check_rule(db, body)
    for k, v in body.model_dump().items():
        setattr(r, k, v)
    return rule_out(r)


@router.delete("/rules/{rule_id}", status_code=204)
def delete_rule(rule_id: int, db: Session = Db):
    db.delete(find(db, Rule, rule_id))


@router.post("/rules/preview")
def preview_rule(body: RuleIn, db: Session = Db):
    """What an unsaved rule would match. Changes nothing."""
    rule = Rule(**body.model_dump())
    hits = [t for t in db.scalars(select(Transaction).where(Transaction.deleted_at.is_(None)).order_by(Transaction.date.desc()))
            if engine.rule_matches(rule, t)]
    return dict(matched=len(hits), kept_manual=sum(t.category_source == "manual" for t in hits), sample=[txn_out(t) for t in hits[:20]])


@router.post("/rules/apply")
def apply_rules(db: Session = Db):
    """Re-run categorization over everything you have not set by hand."""
    n = engine.recategorize_all(db)
    reconcile(db)
    return {"changed": n}


@router.get("/tags")
def tags(db: Session = Db):
    return [dict(id=t.id, name=t.name) for t in db.scalars(select(Tag).order_by(Tag.name))]


@router.post("/tags", status_code=201)
def add_tag(body: TagIn, db: Session = Db):
    t = save(db, Tag(name=body.name.strip()), "This tag exists")
    return dict(id=t.id, name=t.name)


@router.put("/tags/{tag_id}")
def edit_tag(tag_id: int, body: TagIn, db: Session = Db):
    t = find(db, Tag, tag_id)
    t.name = body.name.strip()
    save(db, t, "This tag exists")
    return dict(id=t.id, name=t.name)


@router.delete("/tags/{tag_id}", status_code=204)
def delete_tag(tag_id: int, db: Session = Db):
    db.delete(find(db, Tag, tag_id))
