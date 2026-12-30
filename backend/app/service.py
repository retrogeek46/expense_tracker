"""The one place transactions are created or changed. Every ingestion route ends up here."""
from datetime import date

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .categorize import engine, seed_rules
from .config import utcnow
from .ingest.normalize import classify_kind, clean_text, fingerprint, merchant_key, parse_narration, ref_key
from .models import Account, AuditLog, Category, EmiPlan, Split, Tag, Transaction, TransactionTag

AUDITED = ("account_id", "date", "amount", "direction", "narration", "merchant", "ref", "kind", "transfer_type",
           "category_id", "notes", "emi_plan_id", "provisional")


def audit(db: Session, t: Transaction, action: str, changes: dict | None = None):
    db.add(AuditLog(entity="transaction", entity_id=t.id, action=action, changes=changes or {}))


def snapshot(t: Transaction) -> dict:
    return {f: (str(v) if isinstance(v := getattr(t, f), date) else v) for f in AUDITED}


def diff(before: dict, t: Transaction) -> dict:
    after = snapshot(t)
    return {k: [before[k], after[k]] for k in after if before[k] != after[k]}


def describe(narration: str, ref: str, kind: str) -> dict:
    """Merchant, handle and reference from a bank narration."""
    n = parse_narration(narration, ref)
    hit = seed_rules.match(narration, kind) if kind != "transfer" else None
    key = merchant_key(n.payee)
    name = (hit[0] if hit and hit[0] else "") or key.title()
    return dict(merchant=name[:120], merchant_key=merchant_key(name), vpa=n.vpa[:120], ref=n.ref[:60])


def new_transaction(db: Session, *, account: Account, date: date, amount: int, direction: str, narration: str = "",
                    ref: str = "", merchant: str | None = None, kind: str | None = None, transfer_type: str | None = None,
                    category_id: int | None = None, category_ids: list[int] | None = None, notes: str = "", tags: list[str] | None = None, source: str,
                    import_id: int | None = None, provisional: bool = False,
                    ctx: engine.Context | None = None) -> Transaction:
    if amount <= 0:
        raise HTTPException(422, "amount must be greater than zero")
    narration = clean_text(narration)
    auto_kind, auto_type = classify_kind(account.type, direction, narration)
    k = kind or auto_kind
    info = describe(narration, ref, k)
    if merchant:
        info["merchant"], info["merchant_key"] = merchant.strip()[:120], merchant_key(merchant)
    t = Transaction(
        account_id=account.id, date=date, amount=amount, direction=direction, narration=narration, kind=k,
        kind_source="manual" if kind else "auto",
        transfer_type=(transfer_type or (auto_type if auto_kind == "transfer" else "")) if k == "transfer" else "",
        notes=notes, source=source, import_id=import_id, provisional=provisional,
        fingerprint=fingerprint(date, amount, direction, narration),
        ref_key=ref_key(info["ref"], amount, direction), category_source="none", **info)
    if category_id is not None:
        check_category(db, category_id)
        t.category_id, t.category_source, t.category_confidence = category_id, "manual", 1.0
    db.add(t)
    db.flush()
    if tags:
        set_tags(db, t, tags)
    if category_ids:
        set_categories(db, t, category_ids)
    engine.categorize(db, t, ctx)
    engine.auto_tag(db, t)
    audit(db, t, "created", {"source": source})
    return t


def check_category(db: Session, category_id: int | None):
    if category_id is not None and not db.get(Category, category_id):
        raise HTTPException(422, f"category {category_id} does not exist")


def get_account(db: Session, account_id: int) -> Account:
    a = db.get(Account, account_id)
    if not a:
        raise HTTPException(422, f"account {account_id} does not exist")
    return a


def get_txn(db: Session, txn_id: int, deleted_ok: bool = False) -> Transaction:
    t = db.get(Transaction, txn_id)
    if not t or (t.deleted_at and not deleted_ok):
        raise HTTPException(404, f"transaction {txn_id} not found")
    return t


def set_tags(db: Session, t: Transaction, names: list[str]):
    out = []
    for name in dict.fromkeys(n.strip() for n in names if n.strip()):
        tag = db.scalar(select(Tag).where(Tag.name == name))
        if not tag:
            tag = Tag(name=name[:60])
            db.add(tag)
        out.append(tag)
    db.flush()
    t.tags = out
    confirm_tags(db, t)


def confirm_tags(db: Session, t: Transaction):
    db.flush()
    db.execute(update(TransactionTag).where(TransactionTag.transaction_id == t.id).values(source="manual", confidence=1.0))
    db.expire(t, ["tag_links"])


def set_categories(db: Session, t: Transaction, ids: list[int]):
    """Several categories share the amount evenly, so totals stay right. PUT .../splits sets exact shares."""
    ids = list(dict.fromkeys(ids))
    if t.kind not in engine.CATEGORISABLE:
        raise HTTPException(422, "A transfer has no category")
    for i in ids:
        check_category(db, i)
    if len(ids) > t.amount:
        raise HTTPException(422, "The amount is too small to divide between these categories")
    if len(ids) < 2:
        t.splits = []
        t.category_id = ids[0] if ids else None
    else:
        share, extra = divmod(t.amount, len(ids))
        t.splits = [Split(category_id=c, amount=share + (n < extra), note="") for n, c in enumerate(ids)]
        t.category_id = None
    t.category_source, t.category_confidence = ("manual", 1.0) if ids else ("none", None)
    db.flush()


def touch(t: Transaction):
    t.user_edited = True
    t.version += 1


def update_transaction(db: Session, t: Transaction, fields: dict, version: int | None = None,
                       ctx: engine.Context | None = None) -> Transaction:
    if version is not None and version != t.version:
        raise HTTPException(409, {"message": "This transaction changed since you loaded it", "current_version": t.version})
    before = snapshot(t)
    old_tags = [x.name for x in t.tags]
    if "account_id" in fields:
        get_account(db, fields["account_id"])
    if fields.get("emi_plan_id") is not None and not db.get(EmiPlan, fields["emi_plan_id"]):
        raise HTTPException(422, "EMI plan does not exist")
    if "amount" in fields and t.splits and fields["amount"] != t.amount:
        raise HTTPException(422, "Remove the splits before changing the amount")
    recat = False
    for f in ("account_id", "date", "amount", "direction", "notes", "emi_plan_id"):
        if f in fields:
            setattr(t, f, fields[f])
    if "narration" in fields:
        t.narration = clean_text(fields["narration"])
        info = describe(t.narration, t.ref, t.kind)
        t.merchant, t.merchant_key, t.vpa = info["merchant"], info["merchant_key"], info["vpa"]
        recat = True
    if "merchant" in fields:
        t.merchant, t.merchant_key = fields["merchant"].strip(), merchant_key(fields["merchant"])
        recat = True
    if "kind" in fields:
        t.kind, t.kind_source = fields["kind"], "manual"
        if t.kind != "transfer":
            t.transfer_type = ""
        recat = True
    if "transfer_type" in fields and t.kind == "transfer":
        t.transfer_type, t.kind_source = fields["transfer_type"], "manual"
    if "category_id" in fields:
        check_category(db, fields["category_id"])
        if t.splits and fields["category_id"] is not None:
            t.splits = []
        t.category_id = fields["category_id"]
        t.category_source = "manual" if fields["category_id"] is not None else "none"
        t.category_confidence = 1.0 if t.category_source == "manual" else None
        recat = True
    if "category_ids" in fields:
        old_split = [[s.category_id, s.amount] for s in t.splits]
        set_categories(db, t, fields["category_ids"])
        recat = True
    if "tags" in fields:
        set_tags(db, t, fields["tags"])
    if recat:
        engine.categorize(db, t, ctx, queue_llm=fields.get("category_id", 0) is not None)
    changes = diff(before, t)
    if "tags" in fields and (new := [x.name for x in t.tags]) != old_tags:
        changes["tags"] = [old_tags, new]
    if "category_ids" in fields and (now := [[s.category_id, s.amount] for s in t.splits]) != old_split:
        changes["splits"] = [old_split, now]
    if changes:
        touch(t)
        audit(db, t, "edited", changes)
    db.flush()
    return t


def delete_transaction(db: Session, t: Transaction, reason: str = "user"):
    t.deleted_at, t.deleted_reason = utcnow(), reason
    t.version += 1
    audit(db, t, "deleted", {"reason": reason})


def set_splits(db: Session, t: Transaction, splits: list[dict]):
    if splits:
        if t.kind not in engine.CATEGORISABLE:
            raise HTTPException(422, "A transfer cannot be split into categories")
        if sum(s["amount"] for s in splits) != t.amount:
            raise HTTPException(422, "Splits must add up to the transaction amount")
        for s in splits:
            check_category(db, s["category_id"])
    before = [[s.category_id, s.amount] for s in t.splits]
    t.splits = [Split(**s) for s in splits]
    if splits:
        t.category_id, t.category_source, t.category_confidence = None, "manual", 1.0
    elif before:
        t.category_source, t.category_confidence = "none", None
    db.flush()
    engine.categorize(db, t)
    touch(t)
    audit(db, t, "split", {"splits": [before, [[s.category_id, s.amount] for s in t.splits]]})


BANK_FIELDS = ("date", "narration", "ref", "vpa", "fingerprint", "ref_key", "import_id", "provisional", "merchant",
               "merchant_key", "amount", "direction", "source", "version", "kind", "transfer_type", "category_id",
               "category_source", "category_confidence")


def confirm_with(db: Session, t: Transaction, *, date: date, narration: str, ref: str, amount: int, direction: str,
                 import_id: int | None, ctx=None) -> dict:
    """A statement row confirms an SMS or manual entry: bank facts win, your category, tags and notes stay.
    Returns what `t` looked like before, so reverting the import can undo it."""
    snap = {f: (v.isoformat() if hasattr(v := getattr(t, f), "isoformat") else v) for f in BANK_FIELDS}
    had_merchant = t.merchant if t.source == "manual" and t.merchant else None
    before = snapshot(t)
    t.date, t.amount, t.direction, t.narration = date, amount, direction, clean_text(narration)
    info = describe(t.narration, ref, t.kind)
    if not had_merchant and info["merchant"]:
        t.merchant, t.merchant_key = info["merchant"], info["merchant_key"]
    t.vpa, t.ref = info["vpa"] or t.vpa, info["ref"] or t.ref
    t.fingerprint = fingerprint(date, amount, direction, narration)
    t.ref_key = ref_key(t.ref, amount, direction)
    t.import_id, t.provisional = import_id, False
    if t.kind_source == "auto":
        t.kind, t.transfer_type = classify_kind(db.get(Account, t.account_id).type, direction, t.narration)
    t.version += 1
    engine.categorize(db, t, ctx)
    audit(db, t, "confirmed by statement", diff(before, t))
    return snap


def unconfirm(db: Session, t: Transaction, snap: dict):
    keep_category = t.category_source == "manual"  # you may have chosen it after the merge
    for f, v in snap.items():
        if f == "version" or (keep_category and f.startswith("category")):
            continue
        setattr(t, f, date.fromisoformat(v) if f == "date" else v)
    t.version += 1
    audit(db, t, "confirmation reverted")
