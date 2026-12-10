"""HTTP-Endpunkte für Backup und Wiederherstellung (/api/backup)."""

import subprocess
import sys
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from finanz.backup import (
    SUFFIX,
    BackupError,
    check_folder,
    create_backup,
    list_backups,
    restore_backup,
    sync_warning,
)
from finanz.categorize import get_setting, set_setting

router = APIRouter(prefix="/api/backup", tags=["backup"])

FOLDER_KEY = "backup_folder"


def default_folder() -> Path:
    return Path.home() / "Finanz-Backups"  # nicht in ~/Documents (oft iCloud)


class BackupFileOut(BaseModel):
    name: str
    size: int
    created: datetime


class BackupInfoOut(BaseModel):
    folder: str
    folder_exists: bool
    sync_warning: str | None
    can_choose_folder: bool
    backups: list[BackupFileOut]


class FolderIn(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


class PasswordIn(BaseModel):
    password: str = Field(max_length=500)


class RestoreIn(PasswordIn):
    name: str = Field(min_length=1, max_length=300)


def _folder(request: Request) -> Path:
    with Session(request.app.state.engine) as s:
        return Path(get_setting(s, FOLDER_KEY) or default_folder())


def _fail(e: BackupError) -> HTTPException:
    return HTTPException(400, str(e))


@router.get("")
def info(request: Request) -> BackupInfoOut:
    folder = _folder(request)
    return BackupInfoOut(
        folder=str(folder),
        folder_exists=folder.is_dir(),
        sync_warning=sync_warning(folder),
        can_choose_folder=sys.platform == "darwin",
        backups=[
            BackupFileOut(name=b.name, size=b.size, created=b.created) for b in list_backups(folder)
        ],
    )


@router.put("/folder")
def set_folder(body: FolderIn, request: Request) -> BackupInfoOut:
    try:
        folder = check_folder(body.path.strip())
    except BackupError as e:
        raise _fail(e) from e
    with Session(request.app.state.engine) as s:
        set_setting(s, FOLDER_KEY, str(folder))
        s.commit()
    return info(request)


@router.post("/choose-folder")
def choose_folder() -> dict:
    """Öffnet den macOS-Ordnerdialog (lokal, über AppleScript). None = abgebrochen."""
    if sys.platform != "darwin":
        raise HTTPException(501, "Ordnerauswahl gibt es nur unter macOS")
    script = 'POSIX path of (choose folder with prompt "Ordner für Finanz-Backups wählen")'
    try:
        r = subprocess.run(  # noqa: S603 – fester Befehl, keine Nutzereingabe
            ["/usr/bin/osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"path": None}
    path = r.stdout.strip()
    if r.returncode != 0 or not path:  # abgebrochen
        return {"path": None}
    return {"path": path.rstrip("/") or "/"}


@router.post("")
def backup_now(body: PasswordIn, request: Request) -> BackupFileOut:
    try:
        b = create_backup(request.app.state.engine, _folder(request), body.password)
    except BackupError as e:
        raise _fail(e) from e
    return BackupFileOut(name=b.name, size=b.size, created=b.created)


@router.post("/restore")
def restore(body: RestoreIn, request: Request) -> dict:
    folder = _folder(request)
    path = folder / body.name
    # nur Backups aus dem gewählten Ordner, keine Pfade von außen
    if Path(body.name).name != body.name or not body.name.endswith(SUFFIX) or not path.is_file():
        raise HTTPException(404, "Backup nicht gefunden")
    try:
        engine, safety = restore_backup(request.app.state.engine, path, body.password)
    except BackupError as e:
        raise _fail(e) from e
    request.app.state.engine = engine
    return {"restored": body.name, "safety_copy": safety.name}
