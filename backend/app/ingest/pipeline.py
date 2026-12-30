"""receive -> extract -> normalize -> dedupe -> categorize -> decide -> commit"""
import hashlib
import os
from datetime import date

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import service
from ..auth import decrypt
from ..categorize import engine, seed_rules
from ..config import get_settings, utcnow
from ..models import Account, CardStatement, Import, ImportProfile, ImportRow, Transaction
from ..reconcile import run as reconcile
from . import dedupe, spreadsheet
from .detect import IngestError, detect
from .grid import Statement
from .normalize import inr
from .pdf import parser as pdf

OPEN = ("needs_mapping", "needs_review")


def receive(db: Session, account: Account, filename: str, data: bytes, password: str | None = None) -> tuple[Import, bool]:
    """-> (import, True if this exact file was already here)."""
    digest = hashlib.sha256(data).hexdigest()
    existing = db.scalar(select(Import).where(Import.sha256 == digest, Import.status.in_([*OPEN, "committed"])))
    if existing:
        return existing, True
    imp = Import(account_id=account.id, filename=os.path.basename(filename or "statement")[:255], sha256=digest,
                 status="failed", meta={})
    imp.account = account
    db.add(imp)
    db.flush()
    try:
        imp.file_type = detect(data)
        st = _extract(db, imp, account, data, password)
    except IngestError as e:
        imp.message = str(e)
        return imp, False
    path = get_settings().files_dir / digest
    path.write_bytes(data)
    path.chmod(0o600)
    _load(db, imp, st)
    return imp, False


def _extract(db: Session, imp: Import, account: Account, data: bytes, password: str | None, mapping=None) -> Statement:
    if account.type == "cash":
        raise IngestError("Statements belong to a bank or card account, not the cash wallet.")
    profiles = {p.header_signature: p.mapping for p in db.scalars(select(ImportProfile))}
    if imp.file_type == "pdf":
        saved = decrypt(account.pdf_password_enc) if account.pdf_password_enc else ""
        return pdf.parse(data, account.type, [password or "", saved], profiles)
    return spreadsheet.parse(data, imp.file_type, account.type, profiles, mapping)


def remap(db: Session, imp: Import, mapping: dict, save_as: str | None):
    if imp.status not in OPEN:
        raise HTTPException(409, f"This import is already {imp.status}")
    if imp.file_type == "pdf":
        raise HTTPException(422, "Column mapping applies to Excel, CSV and HTML files")
    data = (get_settings().files_dir / imp.sha256).read_bytes()
    try:
        st = _extract(db, imp, imp.account, data, None, mapping)
    except IngestError as e:
        raise HTTPException(422, str(e)) from e
    if st.needs_mapping:
        raise HTTPException(422, st.needs_mapping)
    if save_as:
        profile = db.scalar(select(ImportProfile).where(ImportProfile.header_signature == st.signature))
        if not profile:
            profile = ImportProfile(header_signature=st.signature)
            db.add(profile)
        profile.name, profile.mapping = save_as, {k: v for k, v in mapping.items() if k not in ("header_row", "sheet")}
    db.query(ImportRow).filter_by(import_id=imp.id).delete()
    _load(db, imp, st)


def _load(db: Session, imp: Import, st: Statement):
    imp.parser, imp.mapping = st.parser, st.mapping
    imp.period_start, imp.period_end = st.period_start, st.period_end
    imp.opening_balance, imp.closing_balance = st.opening, st.closing
    imp.meta = {**st.meta, "chain_ok": st.chain_ok, "chain_break": st.chain_break}
    if st.needs_mapping:
        imp.status, imp.message = "needs_mapping", st.needs_mapping
        imp.meta = {**imp.meta, "preview": st.preview}
        return
    verdicts = dedupe.judge(db, imp.account_id, [r.parsed for r in st.rows])
    for n, (r, v) in enumerate(zip(st.rows, verdicts), 1):
        db.add(ImportRow(import_id=imp.id, row_no=n, raw=r.raw, parsed=r.parsed,
                         status=v.status if v else "error", message=v.message if v else r.error,
                         target_txn_id=v.target if v else None))
    db.flush()
    imp.status = "needs_review"
    reasons = review_reasons(db, imp)
    if reasons:
        imp.message = " ".join(reasons)
    else:
        commit(db, imp)


def rows_of(db: Session, imp: Import) -> list[ImportRow]:
    return list(db.scalars(select(ImportRow).where(ImportRow.import_id == imp.id).order_by(ImportRow.row_no)))


def effective(row: ImportRow) -> dict | None:
    merged = {"ref": "", "narration": "", **(row.parsed or {}), **(row.corrections or {})}
    return merged if all(merged.get(k) for k in ("date", "amount", "direction")) else None


def check_balance(db: Session, imp: Import):
    rows = [effective(r) for r in rows_of(db, imp) if r.status not in ("error", "skipped")]
    diff = None
    if imp.opening_balance is not None and imp.closing_balance is not None:
        net = sum(r["amount"] * (1 if r["direction"] == "credit" else -1) for r in rows if r)
        sign = -1 if imp.account.type == "card" else 1
        diff = imp.closing_balance - (imp.opening_balance + sign * net)
    edited = any(r.corrections or r.decided for r in rows_of(db, imp))
    chain_break = imp.meta.get("chain_break") and not (edited and diff == 0)
    imp.reconciliation_diff = diff
    imp.reconciliation = "mismatch" if diff or chain_break else "ok" if diff == 0 or imp.meta.get("chain_ok") else "unverified"


def review_reasons(db: Session, imp: Import) -> list[str]:
    check_balance(db, imp)
    rows = rows_of(db, imp)
    out = []
    if n := sum(r.status == "error" for r in rows):
        out.append(f"{n} row(s) could not be read.")
    if n := sum(r.status == "flagged" for r in rows):
        out.append(f"{n} possible duplicate(s).")
    if imp.reconciliation == "mismatch":
        out.append(imp.meta.get("chain_break") or
                   f"Rows do not add up to the closing balance; off by {inr(imp.reconciliation_diff or 0)}.")
    if imp.reconciliation == "unverified" and imp.file_type == "pdf":
        out.append("No opening and closing balance was found, so this PDF cannot be checked automatically.")
    return out


def decide_row(db: Session, imp: Import, row: ImportRow, corrections: dict | None, decision: str | None, target: int | None):
    if imp.status != "needs_review":
        raise HTTPException(409, f"This import is {imp.status}; edit the transaction instead")
    if corrections:
        row.corrections = {**(row.corrections or {}), **corrections}
        if row.status == "error" and effective(row):
            v = dedupe.judge(db, imp.account_id, [effective(row)])[0]
            row.status, row.message, row.target_txn_id = v.status, v.message, v.target
    if decision:
        if decision in ("import", "merge", "duplicate") and not effective(row):
            raise HTTPException(422, "Fill in the date, amount and direction first")
        if decision == "merge":
            t = service.get_txn(db, target or row.target_txn_id or 0)
            if t.account_id != imp.account_id:
                raise HTTPException(422, "The merge target belongs to another account")
            row.target_txn_id = t.id
        row.status = {"import": "new", "merge": "merge", "duplicate": "duplicate", "skip": "skipped"}[decision]
        row.decided = True
    db.flush()
    imp.message = " ".join(review_reasons(db, imp))


def commit(db: Session, imp: Import, accept_mismatch: bool = False) -> Import:
    if imp.status != "needs_review":
        raise HTTPException(409, f"This import is {imp.status}")
    rows = rows_of(db, imp)
    left = sum(r.status in ("error", "flagged") for r in rows)
    if left:
        raise HTTPException(409, f"{left} row(s) still need a decision")
    check_balance(db, imp)
    if imp.reconciliation == "mismatch" and not accept_mismatch:
        raise HTTPException(409, "The balance does not add up. Fix the rows, or commit with accept_mismatch=true")
    ctx = engine.build_context(db)
    used: set[int] = set()
    for r in rows:
        if r.status not in ("new", "merge"):
            continue
        e = effective(r)
        d = date.fromisoformat(e["date"])
        target = db.get(Transaction, r.target_txn_id) if r.status == "merge" else None
        if target and target.deleted_at is None and target.id not in used:
            used.add(target.id)
            r.snapshot = service.confirm_with(db, target, date=d, narration=e["narration"], ref=e["ref"], amount=e["amount"],
                                              direction=e["direction"], import_id=imp.id, ctx=ctx)
            r.txn_id = target.id
            continue
        t = service.new_transaction(db, account=imp.account, date=d, amount=e["amount"], direction=e["direction"],
                                    narration=e["narration"], ref=e["ref"], source="import", import_id=imp.id, ctx=ctx)
        r.txn_id = t.id
    imp.status, imp.committed_at = "committed", utcnow()
    imp.message = "Imported without a balance check." if imp.reconciliation == "unverified" else ""
    _card_statement(db, imp, rows)
    db.flush()
    reconcile(db)
    return imp


def _card_statement(db: Session, imp: Import, rows: list[ImportRow]):
    if imp.account.type != "card" or imp.meta.get("total_due") is None:
        return
    end = date.fromisoformat(imp.meta["statement_date"]) if imp.meta.get("statement_date") else imp.period_end
    if end is None:
        return
    if db.scalar(select(CardStatement.id).where(CardStatement.account_id == imp.account_id, CardStatement.period_end == end)):
        return  # the same cycle from another file format
    s = CardStatement(account_id=imp.account_id, import_id=imp.id, period_start=imp.period_start, period_end=end,
                      due_date=date.fromisoformat(imp.meta["due_date"]) if imp.meta.get("due_date") else None,
                      previous_balance=imp.meta.get("previous_balance"), total_due=imp.meta["total_due"],
                      minimum_due=imp.meta.get("minimum_due"), purchases=0, fees=0, credits=0)
    for r in rows:
        e = effective(r)
        if not e or r.status in ("error", "skipped"):
            continue
        if e["direction"] == "credit":
            s.credits += e["amount"]
        elif (seed_rules.match(e["narration"], "expense") or ("", ""))[1] == "fees-interest":
            s.fees += e["amount"]
        else:
            s.purchases += e["amount"]
    db.add(s)


def edited_in(db: Session, imp: Import) -> int:
    return len(db.scalars(select(Transaction.id).where(Transaction.import_id == imp.id, Transaction.user_edited,
                                                       Transaction.deleted_at.is_(None))).all())


def revert(db: Session, imp: Import, force: bool = False):
    if imp.status != "committed":
        raise HTTPException(409, f"Only a committed import can be reverted; this one is {imp.status}")
    edited = edited_in(db, imp)
    if edited and not force:
        raise HTTPException(409, {"message": f"{edited} transaction(s) from this import have your edits", "edited": edited})
    for r in rows_of(db, imp):
        if not r.txn_id:
            continue
        t = db.get(Transaction, r.txn_id)
        if t is None:
            continue
        if r.snapshot:
            service.unconfirm(db, t, r.snapshot)
            r.snapshot = None
        elif t.deleted_reason in ("", "user"):
            service.delete_transaction(db, t, "revert")
        r.txn_id = None
    db.query(CardStatement).filter_by(import_id=imp.id).delete()
    imp.status, imp.message = "reverted", ""
    db.flush()
    reconcile(db)
