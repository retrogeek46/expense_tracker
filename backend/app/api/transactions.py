import csv
import hashlib
import io
import json
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, selectinload

from .. import service
from ..auth import Db
from ..config import get_settings
from ..categorize import classifier, engine
from ..ingest import dedupe
from ..ingest.normalize import parse_narration, rupees
from ..models import AuditLog, Category, IdempotencyRecord, Split, Transaction, TransactionTag
from ..reconcile import settlement
from ..reconcile import run as reconcile
from ..schemas import (BulkIn, BulkPatch, Filter, MergeIn, Selection, SplitsIn, TxnIn, TxnPatch, confidence, txn_out)

router = APIRouter(tags=["transactions"])
IdemKey = Annotated[str | None, Header(alias="Idempotency-Key", max_length=100)]


EAGER = (selectinload(Transaction.tags), selectinload(Transaction.splits),
         selectinload(Transaction.tag_links).selectinload(TransactionTag.tag))


def idempotent(db: Session, request: Request, response: Response, key: str | None, body, fn):
    """Same key + same body returns the first answer; same key + different body is an error."""
    if not key:
        return fn()
    digest = hashlib.sha256(f"{request.url.path}|{body.model_dump_json()}".encode()).hexdigest()
    old = db.get(IdempotencyRecord, key)
    if old:
        if old.request_hash != digest:
            raise HTTPException(422, "This Idempotency-Key was used for a different request")
        response.headers["Idempotent-Replay"] = "true"
        response.status_code = old.status_code
        return old.response
    out = json.loads(json.dumps(fn(), default=str))
    db.add(IdempotencyRecord(key=key, request_hash=digest, status_code=201, response=out))
    return out


def apply_filter(stmt, f: Filter):
    T = Transaction
    stmt = stmt.where(T.deleted_at.is_not(None) if f.deleted else T.deleted_at.is_(None))
    for name in ("account_id", "kind", "direction", "import_id", "source", "category_source", "provisional", "merchant_key"):
        if (v := getattr(f, name)) is not None:
            stmt = stmt.where(getattr(T, name) == v)
    if f.category_id == 0:
        stmt = stmt.where(T.category_id.is_(None), T.kind.in_(["expense", "refund"]), ~T.splits.any())
    elif f.category_id is not None:
        stmt = stmt.where(or_(T.category_id == f.category_id, T.splits.any(Split.category_id == f.category_id)))
    if f.tag_id is not None:
        stmt = stmt.where(T.id.in_(select(TransactionTag.transaction_id).where(TransactionTag.tag_id == f.tag_id)))
    if f.needs_review:
        low = get_settings().review_below
        shaky_tag = T.id.in_(select(TransactionTag.transaction_id).where(TransactionTag.confidence < low))
        stmt = stmt.where(or_(shaky_tag, and_(T.kind != "transfer", ~T.splits.any(), or_(
            T.category_id.is_(None), func.coalesce(T.category_confidence, 0) < low))))
    if f.start:
        stmt = stmt.where(T.date >= f.start)
    if f.end:
        stmt = stmt.where(T.date <= f.end)
    if f.min_amount:
        stmt = stmt.where(T.amount >= f.min_amount)
    if f.max_amount:
        stmt = stmt.where(T.amount <= f.max_amount)
    if f.q:
        stmt = stmt.where(or_(*(c.icontains(f.q, autoescape=True) for c in (T.narration, T.merchant, T.notes, T.ref))))
    return stmt


def selected(db: Session, sel: Selection) -> list[Transaction]:
    if sel.ids is not None:
        found = {t.id: t for t in db.scalars(select(Transaction).where(Transaction.id.in_(sel.ids), Transaction.deleted_at.is_(None)))}
        if missing := [i for i in sel.ids if i not in found]:
            raise HTTPException(404, {"message": "Some transactions were not found", "ids": missing[:50]})
        return list(found.values())
    return list(db.scalars(apply_filter(select(Transaction), sel.filter)))


class ListQuery(Filter):
    page: int = 1
    per_page: int = 50
    sort: str = "-date"


@router.get("/transactions")
def list_transactions(f: Annotated[ListQuery, Query()], db: Session = Db):
    if not (1 <= f.per_page <= 500 and f.page >= 1):
        raise HTTPException(422, "page must be >= 1 and per_page between 1 and 500")
    col = {"date": Transaction.date, "amount": Transaction.amount, "merchant": Transaction.merchant}.get(f.sort.lstrip("-"))
    if col is None:
        raise HTTPException(422, "sort by date, amount or merchant")
    total, debit, credit = db.execute(apply_filter(select(
        func.count(), func.coalesce(func.sum(Transaction.amount).filter(Transaction.direction == "debit"), 0),
        func.coalesce(func.sum(Transaction.amount).filter(Transaction.direction == "credit"), 0)).select_from(Transaction), f)).one()
    down = f.sort.startswith("-")
    stmt = apply_filter(select(Transaction), f).options(*EAGER)
    stmt = stmt.order_by(col.desc() if down else col, Transaction.id.desc() if down else Transaction.id)
    rows = db.scalars(stmt.offset((f.page - 1) * f.per_page).limit(f.per_page))
    return dict(items=[txn_out(t) for t in rows], total=total, page=f.page, per_page=f.per_page,
                debit_paise=debit, credit_paise=credit)


@router.post("/transactions", status_code=201)
def create(body: TxnIn, request: Request, response: Response, idempotency_key: IdemKey = None, db: Session = Db):
    def go():
        fields = body.model_dump()
        acc = service.get_account(db, fields.pop("account_id"))
        twin = dedupe.find_existing(db, acc.id, body.date, body.amount, body.direction, parse_narration(body.narration, body.ref).ref)
        t = service.new_transaction(db, account=acc, source="manual", **fields)
        reconcile(db)
        return {**txn_out(t), "possible_duplicate_of": twin.id if twin and twin.deleted_at is None else None}
    return idempotent(db, request, response, idempotency_key, body, go)


@router.post("/transactions/bulk", status_code=201)
def bulk_create(body: BulkIn, request: Request, response: Response, idempotency_key: IdemKey = None, db: Session = Db):
    """atomic: any bad row rejects them all. partial: good rows are saved, bad rows are reported."""
    def go():
        results: list[dict] = []
        valid: list[TxnIn | None] = []
        for i, raw in enumerate(body.transactions):
            try:
                valid.append(TxnIn.model_validate(raw))
                results.append({"index": i})
            except ValidationError as e:
                valid.append(None)
                results.append({"index": i, "status": "error", "errors": [
                    f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()]})
        if body.on_duplicate == "skip":
            for acc_id in {v.account_id for v in valid if v}:
                idx = [i for i, v in enumerate(valid) if v and v.account_id == acc_id]
                rows = [dict(date=valid[i].date.isoformat(), amount=valid[i].amount, direction=valid[i].direction,
                             narration=valid[i].narration, ref=valid[i].ref) for i in idx]
                for i, v in zip(idx, dedupe.judge(db, acc_id, rows)):
                    if v.status in ("duplicate", "merge"):
                        results[i].update(status="duplicate", id=v.target)
                    elif v.status == "flagged":
                        results[i]["possible_duplicate_of"] = v.target
        ctx = engine.build_context(db)
        outer = db.begin_nested()
        for i, v in enumerate(valid):
            if v is None or results[i].get("status"):
                continue
            point = db.begin_nested()
            try:
                f = v.model_dump()
                t = service.new_transaction(db, account=service.get_account(db, f.pop("account_id")), source="manual", ctx=ctx, **f)
                point.commit()
                results[i].update(status="created", id=None if body.dry_run else t.id)
            except HTTPException as e:
                point.rollback()
                results[i].update(status="error", errors=[str(e.detail)])
        failed = [r for r in results if r["status"] == "error"]
        if body.mode == "atomic" and failed and not body.dry_run:
            raise HTTPException(422, {"message": f"{len(failed)} row(s) are invalid; nothing was saved", "results": failed})
        if body.dry_run:
            outer.rollback()
        else:
            outer.commit()
            reconcile(db)
        n = {s: sum(r["status"] == s for r in results) for s in ("created", "duplicate", "error")}
        return dict(dry_run=body.dry_run, created=n["created"], duplicates=n["duplicate"], errors=n["error"], results=results)
    return idempotent(db, request, response, idempotency_key, body, go)


@router.patch("/transactions/bulk")
def bulk_edit(body: BulkPatch, db: Session = Db):
    fields = {k: v for k, v in body.set.model_dump(exclude_unset=True).items() if v is not None or k == "category_id"}
    if not (fields or body.add_tags or body.remove_tags):
        raise HTTPException(422, "Nothing to change")
    ctx, txns = engine.build_context(db), selected(db, body)
    for t in txns:
        change = dict(fields)
        if body.add_tags or body.remove_tags:
            change["tags"] = [x.name for x in t.tags if x.name not in body.remove_tags] + body.add_tags
        service.update_transaction(db, t, change, ctx=ctx)
    reconcile(db)
    return {"updated": len(txns)}


@router.post("/transactions/bulk-delete")
def bulk_delete(body: Selection, db: Session = Db):
    txns = selected(db, body)
    for t in txns:
        service.delete_transaction(db, t)
    reconcile(db)
    return {"deleted": len(txns)}


@router.get("/transactions/{txn_id}")
def get_one(txn_id: int, db: Session = Db):
    return txn_out(service.get_txn(db, txn_id, deleted_ok=True))


@router.patch("/transactions/{txn_id}")
def edit(txn_id: int, body: TxnPatch, db: Session = Db):
    t = service.update_transaction(db, service.get_txn(db, txn_id), body.changes(), body.version)
    reconcile(db)
    return txn_out(t)


@router.delete("/transactions/{txn_id}", status_code=204)
def delete(txn_id: int, db: Session = Db):
    service.delete_transaction(db, service.get_txn(db, txn_id))
    reconcile(db)


@router.post("/transactions/{txn_id}/restore")
def restore(txn_id: int, db: Session = Db):
    t = service.get_txn(db, txn_id, deleted_ok=True)
    if not t.deleted_at:
        raise HTTPException(409, "This transaction is not deleted")
    if t.deleted_reason == "revert":
        raise HTTPException(409, "Its import was reverted; upload the statement again instead")
    t.deleted_at, t.deleted_reason = None, ""
    t.version += 1
    service.audit(db, t, "restored")
    reconcile(db)
    return txn_out(t)


@router.put("/transactions/{txn_id}/splits")
def splits(txn_id: int, body: SplitsIn, db: Session = Db):
    """An empty list removes the splits."""
    t = service.get_txn(db, txn_id)
    service.set_splits(db, t, [s.model_dump() for s in body.splits])
    return txn_out(t)


@router.post("/transactions/{txn_id}/merge")
def merge(txn_id: int, body: MergeIn, db: Session = Db):
    keep, drop = service.get_txn(db, txn_id), service.get_txn(db, body.duplicate_id)
    if keep.id == drop.id or keep.account_id != drop.account_id or keep.direction != drop.direction or keep.amount != drop.amount:
        raise HTTPException(422, "Only two entries with the same account, amount and direction can be merged")
    before = service.snapshot(keep)
    if drop.import_id and not keep.import_id:  # the bank's own record is the better source of facts
        keep.date, keep.narration, keep.fingerprint, keep.ref_key = drop.date, drop.narration, drop.fingerprint, drop.ref_key
        keep.provisional = False
    keep.ref, keep.vpa, keep.notes = keep.ref or drop.ref, keep.vpa or drop.vpa, keep.notes or drop.notes
    if drop.category_source == "manual" and keep.category_source != "manual" and not drop.splits:
        keep.category_id, keep.category_source, keep.category_confidence = drop.category_id, "manual", 1.0
    service.set_tags(db, keep, [x.name for x in keep.tags + drop.tags])
    service.touch(keep)
    service.audit(db, keep, "merged", {**service.diff(before, keep), "absorbed": drop.id})
    service.delete_transaction(db, drop, "merged")
    reconcile(db)
    return txn_out(keep)


@router.get("/transactions/{txn_id}/history")
def history(txn_id: int, db: Session = Db):
    service.get_txn(db, txn_id, deleted_ok=True)
    return [dict(action=a.action, changes=a.changes, at=a.at.isoformat() + "Z") for a in db.scalars(
        select(AuditLog).where(AuditLog.entity == "transaction", AuditLog.entity_id == txn_id).order_by(AuditLog.id))]


@router.post("/transactions/{txn_id}/confirm-category")
def confirm_category(txn_id: int, db: Session = Db):
    """Accept the suggested category and tags as your own; they then teach the classifier."""
    t = service.get_txn(db, txn_id)
    if t.kind != "transfer" and t.category_id is None and not t.splits:
        raise HTTPException(409, "There is no category to confirm")
    if t.category_id is not None and t.category_source != "manual":
        t.category_source, t.category_confidence = "manual", 1.0
    service.confirm_tags(db, t)
    service.touch(t)
    service.audit(db, t, "confirmed", {"category_id": t.category_id, "tags": [x.name for x in t.tags]})
    return txn_out(t)


@router.get("/review", tags=["review"])
def review(limit: int = 50, db: Session = Db):
    """Low-confidence transactions grouped by merchant, most money first, each with suggestions.
    Decide a whole group at once through PATCH /transactions/bulk."""
    stmt = apply_filter(select(Transaction), Filter(needs_review=True)).options(*EAGER)
    groups: dict[tuple, list[Transaction]] = {}
    for t in db.scalars(stmt.order_by(Transaction.date.desc(), Transaction.id.desc())):
        # Without a merchant name there is nothing to say two transactions belong together.
        groups.setdefault((t.merchant_key or t.id, t.direction, t.kind), []).append(t)
    ordered = sorted(groups.values(), key=lambda g: -sum(t.amount for t in g))
    out = []
    for g in ordered[:min(max(limit, 1), 200)]:
        first = g[0]
        cats: dict[int, tuple[float, str]] = {}
        for t in g:
            if t.category_id and (t.category_confidence or 0) > cats.get(t.category_id, (0, ""))[0]:
                cats[t.category_id] = (t.category_confidence or 0, t.category_source)
        if first.kind in ("expense", "refund"):
            for cat, p in classifier.top(first.narration, first.merchant):
                cats.setdefault(cat, (p, "classifier"))
        out.append(dict(
            merchant=first.merchant, merchant_key=first.merchant_key, direction=first.direction, kind=first.kind, count=len(g),
            amount_paise=sum(t.amount for t in g), confidence=min(confidence(t) or 0 for t in g),
            category_suggestions=[dict(category_id=c, confidence=p, source=s) for c, (p, s) in
                                  sorted(cats.items(), key=lambda x: -x[1][0])[:4]],
            tag_suggestions=[dict(name=n, confidence=p) for _, n, p in engine.tag_guesses(db, first)],
            transactions=[txn_out(t) for t in g]))
    return dict(total=sum(map(len, groups.values())), groups_total=len(groups), review_below=get_settings().review_below, groups=out)


@router.get("/transactions/{txn_id}/settlement")
def settlement_view(txn_id: int, db: Session = Db):
    """Expand a card payment into the purchases it paid for."""
    s = settlement.settlement_of(db, service.get_txn(db, txn_id))
    if s is None:
        raise HTTPException(404, "This transaction is not a card payment")
    return settlement_out(db, s)


def settlement_out(db: Session, s: dict) -> dict:
    cats = {c.id: c.name for c in db.scalars(select(Category))}
    totals: dict[str, int] = {}
    for i in s["items"]:
        t = i["txn"]
        label = "Earlier balance" if t is None else "EMI instalments" if t.transfer_type == "emi_principal" else \
            "Split" if t.splits else cats.get(t.category_id, "Uncategorized")
        totals[label] = totals.get(label, 0) + i["amount"]
    return dict(
        status=s["status"], bank=txn_out(s["bank"]) if s["bank"] else None, card=txn_out(s["card"]) if s["card"] else None,
        link_id=s["link"].id if s["link"] else None, link_status=s["link"].status if s["link"] else None,
        allocated_paise=s["allocated"], carried_forward_paise=s["carried_forward"], link_difference_paise=s["link_difference"],
        by_category=sorted((dict(name=k, amount_paise=v) for k, v in totals.items()), key=lambda x: -x["amount_paise"]),
        items=[dict(transaction=txn_out(i["txn"]) if i["txn"] else None, paid_paise=i["amount"],
                    statement_id=i["statement"].id if i["statement"] else None,
                    statement_end=i["statement"].period_end if i["statement"] else None) for i in s["items"]])


@router.get("/export.csv")
def export(f: Annotated[Filter, Query()], db: Session = Db):
    cats = {c.id: c.name for c in db.scalars(select(Category))}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "account", "direction", "amount", "kind", "category", "merchant", "narration", "reference", "tags", "notes"])

    def safe(v):  # a cell starting with = would run as a formula in Excel
        return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v
    stmt = apply_filter(select(Transaction), f).options(
        selectinload(Transaction.tags), selectinload(Transaction.splits), selectinload(Transaction.account))
    for t in db.scalars(stmt.order_by(Transaction.date, Transaction.id)):
        for cat, amount in [(s.category_id, s.amount) for s in t.splits] or [(t.category_id, t.amount)]:
            w.writerow([t.date, safe(t.account.name), t.direction, rupees(amount), t.kind, safe(cats.get(cat, "")), safe(t.merchant),
                        safe(t.narration), safe(t.ref), safe(", ".join(x.name for x in t.tags)), safe(t.notes)])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="expenses.csv"'})
