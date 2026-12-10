"""HTTP-Endpunkte für Trade Republic (Login + Sync). Nur lokal erreichbar (127.0.0.1)."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from finanz.connectors.tr_session import LoginState, TrLoginError, TrSession
from finanz.connectors.tr_sync import sync_trade_republic
from finanz.models import ImportRun, Source

router = APIRouter(prefix="/api/tr", tags=["trade-republic"])


def get_tr(request: Request) -> TrSession:
    tr = getattr(request.app.state, "tr", None)
    if tr is None:
        tr = request.app.state.tr = TrSession()
        tr.resume()  # gespeicherte Session aus dem Schlüsselbund fortsetzen
    return tr


def get_db(request: Request):
    with Session(request.app.state.engine) as session:
        yield session


TrDep = Annotated[TrSession, Depends(get_tr)]
DbDep = Annotated[Session, Depends(get_db)]


class StatusOut(BaseModel):
    state: LoginState
    message: str | None = None
    phone: str | None = None  # maskiert
    last_sync: str | None = None


class LoginIn(BaseModel):
    phone: str
    pin: str


class CodeIn(BaseModel):
    code: str


class SyncOut(BaseModel):
    n_new: int
    n_dupes: int
    n_merged: int
    warnings: list[str]


def _mask(phone: str | None) -> str | None:
    return f"{phone[:3]}…{phone[-3:]}" if phone and len(phone) > 6 else phone


def _status(tr: TrSession, db: Session | None = None) -> StatusOut:
    s = tr.status
    last = None
    if db is not None:
        last = db.scalar(
            select(ImportRun.finished_at)
            .where(ImportRun.source == Source.API, ImportRun.error.is_(None))
            .order_by(ImportRun.id.desc())
            .limit(1)
        )
    return StatusOut(
        state=s.state,
        message=s.message,
        phone=_mask(s.phone),
        last_sync=last.isoformat() + "Z" if last else None,
    )


def _login_error(e: TrLoginError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


@router.get("/status")
def status(tr: TrDep, db: DbDep) -> StatusOut:
    return _status(tr, db)


@router.post("/login")
def login(body: LoginIn, tr: TrDep) -> StatusOut:
    try:
        tr.start_login(body.phone, body.pin)
    except TrLoginError as e:
        raise _login_error(e) from e
    return _status(tr)


@router.post("/login/confirm")
def confirm(tr: TrDep) -> StatusOut:
    """Wartet (blockierend, max. ~2 Min.) auf die Bestätigung in der TR-App."""
    try:
        tr.wait_for_confirmation()
    except TrLoginError as e:
        raise _login_error(e) from e
    return _status(tr)


@router.post("/login/code")
def code(body: CodeIn, tr: TrDep) -> StatusOut:
    try:
        tr.submit_code(body.code)
    except TrLoginError as e:
        raise _login_error(e) from e
    return _status(tr)


@router.post("/logout")
def logout(tr: TrDep) -> StatusOut:
    tr.logout()
    return _status(tr)


@router.post("/sync")
def sync(tr: TrDep, db: DbDep, full: bool = False) -> SyncOut:
    if tr.status.state is not LoginState.LOGGED_IN and not tr.resume():
        raise HTTPException(status_code=401, detail="Bitte zuerst bei Trade Republic anmelden")
    try:
        run = sync_trade_republic(db, tr, full=full)
    except TrLoginError as e:
        raise HTTPException(status_code=401, detail=str(e)) from e
    except Exception as e:  # pytr/inoffizielle API kann sich ändern – App läuft weiter
        raise HTTPException(
            status_code=502,
            detail=f"Abruf bei Trade Republic fehlgeschlagen ({type(e).__name__}: {e}). "
            "Die CSV-Import-Funktion bleibt verfügbar.",
        ) from e
    return SyncOut(
        n_new=run.n_new, n_dupes=run.n_dupes, n_merged=run.n_merged, warnings=run.warnings or []
    )
