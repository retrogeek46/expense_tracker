from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import service
from ..auth import Db
from ..config import get_settings
from ..ingest import pipeline
from ..ingest.normalize import rupees
from ..models import Import, ImportProfile, ImportRow
from ..schemas import CommitIn, MappingIn, ProfileIn, RevertIn, RowPatch

router = APIRouter(tags=["imports"])


def out(db: Session, i: Import) -> dict:
    counts = dict(db.execute(select(ImportRow.status, func.count()).where(ImportRow.import_id == i.id).group_by(ImportRow.status)).all())
    return dict(id=i.id, account_id=i.account_id, filename=i.filename, file_type=i.file_type, parser=i.parser, status=i.status,
                message=i.message, period_start=i.period_start, period_end=i.period_end, opening_balance_paise=i.opening_balance,
                closing_balance_paise=i.closing_balance, reconciliation=i.reconciliation, difference_paise=i.reconciliation_diff,
                counts=counts, mapping=i.mapping, preview=i.meta.get("preview") if i.status == "needs_mapping" else None,
                created_at=i.created_at.isoformat() + "Z", edited=pipeline.edited_in(db, i) if i.status == "committed" else 0)


def get(db: Session, import_id: int) -> Import:
    i = db.get(Import, import_id)
    if not i:
        raise HTTPException(404, "import not found")
    return i


@router.post("/imports", status_code=201)
def upload(files: Annotated[list[UploadFile], File()], account_id: Annotated[int, Form()],
           password: Annotated[str | None, Form()] = None, db: Session = Db):
    """Each file is judged on its own: clean ones commit, the rest wait for review or explain what went wrong."""
    acc = service.get_account(db, account_id)
    limit = get_settings().max_upload_mb * 1024 * 1024
    results = []
    for f in files[:50]:
        data = f.file.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(413, f"{f.filename} is larger than {get_settings().max_upload_mb} MB")
        imp, seen = pipeline.receive(db, acc, f.filename or "", data, password)
        db.flush()
        results.append({**out(db, imp), "already_imported": seen})
    return results


@router.get("/imports")
def list_imports(db: Session = Db):
    return [out(db, i) for i in db.scalars(select(Import).order_by(Import.id.desc()).limit(300))]


@router.get("/imports/{import_id}")
def get_import(import_id: int, db: Session = Db):
    return out(db, get(db, import_id))


@router.get("/imports/{import_id}/rows")
def rows(import_id: int, status: str | None = None, db: Session = Db):
    res = []
    for r in pipeline.rows_of(db, get(db, import_id)):
        if status and r.status != status:
            continue
        e = {**(r.parsed or {}), **(r.corrections or {})}
        res.append(dict(id=r.id, row_no=r.row_no, raw=r.raw, status=r.status, message=r.message, decided=r.decided,
                        date=e.get("date"), amount=rupees(e["amount"]) if e.get("amount") else None, amount_paise=e.get("amount"),
                        direction=e.get("direction"), narration=e.get("narration", ""), ref=e.get("ref", ""),
                        corrected=bool(r.corrections), target_transaction_id=r.target_txn_id, transaction_id=r.txn_id))
    return res


@router.patch("/imports/{import_id}/rows/{row_id}")
def patch_row(import_id: int, row_id: int, body: RowPatch, db: Session = Db):
    """Correct a row or decide about it. What was read from the file is kept unchanged."""
    imp, row = get(db, import_id), db.get(ImportRow, row_id)
    if not row or row.import_id != imp.id:
        raise HTTPException(404, "row not found")
    fixes = body.model_dump(mode="json", exclude_none=True, exclude={"decision", "merge_into"})
    pipeline.decide_row(db, imp, row, fixes, body.decision, body.merge_into)
    return out(db, imp)


@router.put("/imports/{import_id}/mapping")
def set_mapping(import_id: int, body: MappingIn, db: Session = Db):
    imp = get(db, import_id)
    pipeline.remap(db, imp, body.mapping(), body.save_as)
    return out(db, imp)


@router.post("/imports/{import_id}/commit")
def commit(import_id: int, body: CommitIn = CommitIn(), db: Session = Db):
    return out(db, pipeline.commit(db, get(db, import_id), body.accept_mismatch))


@router.post("/imports/{import_id}/discard")
def discard(import_id: int, db: Session = Db):
    imp = get(db, import_id)
    if imp.status not in (*pipeline.OPEN, "failed"):
        raise HTTPException(409, f"This import is {imp.status}")
    imp.status, imp.message = "discarded", ""
    return out(db, imp)


@router.post("/imports/{import_id}/revert")
def revert(import_id: int, body: RevertIn = RevertIn(), db: Session = Db):
    imp = get(db, import_id)
    pipeline.revert(db, imp, body.force)
    return out(db, imp)


@router.get("/import-profiles")
def profiles(db: Session = Db):
    return [dict(id=p.id, name=p.name, mapping=p.mapping) for p in db.scalars(select(ImportProfile).order_by(ImportProfile.name))]


@router.patch("/import-profiles/{profile_id}")
def rename_profile(profile_id: int, body: ProfileIn, db: Session = Db):
    p = db.get(ImportProfile, profile_id)
    if not p:
        raise HTTPException(404, "profile not found")
    p.name = body.name
    return dict(id=p.id, name=p.name, mapping=p.mapping)


@router.delete("/import-profiles/{profile_id}", status_code=204)
def delete_profile(profile_id: int, db: Session = Db):
    p = db.get(ImportProfile, profile_id)
    if not p:
        raise HTTPException(404, "profile not found")
    db.delete(p)
