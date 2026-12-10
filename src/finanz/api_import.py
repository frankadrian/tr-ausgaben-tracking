"""HTTP-Endpunkte für den Datei-Import (Vorschau, Import, Verlauf).

Zustandslos: Für Vorschau und Import wird die Datei jeweils hochgeladen. Sie wird nur im
Arbeitsspeicher verarbeitet und nie auf Platte abgelegt.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from finanz.importing import ImportFormatError, plan_import, run_import
from finanz.importing.base import Importer
from finanz.importing.registry import IMPORTERS, detect_importer
from finanz.models import Account, ImportRun, Source

router = APIRouter(prefix="/api/import", tags=["import"])

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
PREVIEW_ROWS = 20


def get_db(request: Request):
    with Session(request.app.state.engine) as session:
        yield session


DbDep = Annotated[Session, Depends(get_db)]


class ImporterOut(BaseModel):
    key: str
    label: str


class PreviewRow(BaseModel):
    booking_date: str
    counterparty: str | None
    purpose: str | None
    raw_type: str | None
    amount_cents: int
    net_cents: int


class PreviewOut(BaseModel):
    importer: str
    label: str
    filename: str | None
    account: str
    account_exists: bool
    n_rows: int
    n_new: int
    n_dupes: int
    n_merged: int
    date_from: str | None
    date_to: str | None
    warnings: list[str]
    rows: list[PreviewRow]


class RunOut(BaseModel):
    id: int
    account: str | None
    source: Source
    filename: str | None
    started_at: datetime
    finished_at: datetime | None
    n_new: int
    n_dupes: int
    n_merged: int
    warnings: list[str]
    error: str | None


async def _read(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Datei ist zu groß (max. 20 MB)")
    if not data:
        raise HTTPException(400, "Die Datei ist leer")
    return data


def _choose(data: bytes, key: str | None) -> tuple[str, Importer]:
    if key:
        if key not in IMPORTERS:
            raise HTTPException(400, f"Unbekanntes Format '{key}'")
        return key, IMPORTERS[key]
    try:
        return detect_importer(data)
    except ImportFormatError as e:
        raise HTTPException(422, str(e)) from e


def _parse(importer: Importer, data: bytes):
    try:
        return importer.parse(data)
    except ImportFormatError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/importers")
def importers() -> list[ImporterOut]:
    return [ImporterOut(key=k, label=i.label) for k, i in IMPORTERS.items()]


@router.post("/preview")
async def preview(
    db: DbDep,
    file: Annotated[UploadFile, File()],
    importer: Annotated[str | None, Form()] = None,
) -> PreviewOut:
    data = await _read(file)
    key, imp = _choose(data, importer)
    result = _parse(imp, data)
    plan = plan_import(db, result)
    new = [tx for tx, _ in plan.new]
    truly_new = len(new) - plan.n_group_inserted
    dates = [tx.booking_date for tx in result.transactions]
    rows = sorted(result.transactions, key=lambda t: t.booking_date, reverse=True)[:PREVIEW_ROWS]
    return PreviewOut(
        importer=key,
        label=imp.label,
        filename=file.filename,
        account=result.account.name,
        account_exists=plan.account is not None,
        n_rows=len(result.transactions),
        n_new=truly_new,
        n_dupes=plan.n_dupes,
        n_merged=len(plan.merges) + plan.n_group_inserted,
        date_from=min(dates).isoformat() if dates else None,
        date_to=max(dates).isoformat() if dates else None,
        warnings=plan.warnings,
        rows=[
            PreviewRow(
                booking_date=t.booking_date.isoformat(),
                counterparty=t.counterparty,
                purpose=t.purpose,
                raw_type=t.raw_type,
                amount_cents=t.amount_cents,
                net_cents=t.amount_cents + t.fee_cents + t.tax_cents,
            )
            for t in rows
        ],
    )


@router.post("")
async def do_import(
    db: DbDep,
    file: Annotated[UploadFile, File()],
    importer: Annotated[str | None, Form()] = None,
) -> RunOut:
    data = await _read(file)
    _, imp = _choose(data, importer)
    result = _parse(imp, data)
    try:
        run = run_import(db, result, Source.CSV, filename=file.filename)
    except Exception as e:
        raise HTTPException(500, f"Import fehlgeschlagen: {type(e).__name__}: {e}") from e
    return _run_out(db, run)


@router.get("/runs")
def runs(db: DbDep, limit: int = 20) -> list[RunOut]:
    rows = db.scalars(select(ImportRun).order_by(ImportRun.id.desc()).limit(min(limit, 100)))
    return [_run_out(db, r) for r in rows]


def _run_out(db: Session, r: ImportRun) -> RunOut:
    account = db.get(Account, r.account_id) if r.account_id else None
    return RunOut(
        id=r.id,
        account=account.name if account else None,
        source=r.source,
        filename=r.filename,
        started_at=r.started_at,
        finished_at=r.finished_at,
        n_new=r.n_new,
        n_dupes=r.n_dupes,
        n_merged=r.n_merged,
        warnings=r.warnings or [],
        error=r.error,
    )
