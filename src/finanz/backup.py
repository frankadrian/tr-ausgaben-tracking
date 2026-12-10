"""Verschlüsseltes Backup der Datenbank in einen lokalen Ordner + Wiederherstellung.

- Das Backup ist eine eigenständige SQLCipher-Datei, verschlüsselt mit einem **Passwort**
  (SQLCipher leitet daraus per PBKDF2-HMAC-SHA512 den Schlüssel ab). Es hängt also nicht am
  Schlüsselbund dieses Macs und lässt sich auch nach einer Neuinstallation zurückspielen.
- Das Passwort wird nie gespeichert oder protokolliert und nur als SQL-Parameter übergeben.
- Wiederherstellen ersetzt die aktuelle Datenbank. Die bisherige Datei bleibt als
  `finanz.db.vor-wiederherstellung-<Zeit>` im Datenordner liegen.
"""

import os
import shutil
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import sqlcipher3
from sqlalchemy import Engine

from finanz.db import db_location, init_database

SUFFIX = ".finanzbackup"
MIN_PASSWORD = 8
_lock = threading.Lock()

# Ordner, die macOS ggf. in iCloud synchronisiert – Backups dort verlassen den Rechner
_SYNCED = ("Library/Mobile Documents", "Library/CloudStorage", "Documents", "Desktop")


class BackupError(Exception):
    """Fehler mit verständlicher Meldung für die Oberfläche."""


@dataclass
class BackupFile:
    name: str
    path: Path
    size: int
    created: datetime


def sync_warning(folder: Path) -> str | None:
    """Hinweis, wenn der Ordner vermutlich mit einer Cloud synchronisiert wird."""
    try:
        rel = folder.resolve().relative_to(Path.home().resolve())
    except ValueError:
        return None
    for s in _SYNCED:
        if rel == Path(s) or Path(s) in rel.parents:
            return (
                "Dieser Ordner wird unter macOS oft mit iCloud oder einem anderen Cloud-Dienst "
                "synchronisiert. Das Backup ist verschlüsselt, würde den Rechner aber verlassen."
            )
    return None


def check_folder(folder: str | Path) -> Path:
    p = Path(folder).expanduser()
    if not p.is_absolute():
        raise BackupError("Bitte einen vollständigen Pfad angeben, z. B. /Volumes/Stick/Backups.")
    try:
        p.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as e:
        raise BackupError(f"Ordner kann nicht angelegt werden: {e.strerror}") from e
    if not os.access(p, os.W_OK):
        raise BackupError("In diesen Ordner darf die App nicht schreiben.")
    return p


def list_backups(folder: Path) -> list[BackupFile]:
    if not folder.is_dir():
        return []
    out = [
        BackupFile(f.name, f, f.stat().st_size, datetime.fromtimestamp(f.stat().st_mtime))
        for f in folder.glob(f"*{SUFFIX}")
        if f.is_file()
    ]
    return sorted(out, key=lambda b: b.created, reverse=True)


def _check_password(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise BackupError(f"Das Passwort braucht mindestens {MIN_PASSWORD} Zeichen.")


def create_backup(engine: Engine, folder: Path, password: str) -> BackupFile:
    _check_password(password)
    folder = check_folder(folder)
    name = f"finanz-backup-{datetime.now():%Y-%m-%d_%H%M%S}{SUFFIX}"
    target = folder / name
    tmp = folder / f".{name}.tmp"
    tmp.unlink(missing_ok=True)
    with _lock:
        raw = engine.raw_connection()
        try:
            cur = raw.cursor()
            cur.execute("ATTACH DATABASE ? AS backup KEY ?", (str(tmp), password))
            try:
                cur.execute("SELECT sqlcipher_export('backup')")
            finally:
                cur.execute("DETACH DATABASE backup")
            cur.close()
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        finally:
            raw.close()
    tmp.chmod(0o600)
    _verify(tmp, password)
    tmp.rename(target)
    stat = target.stat()
    return BackupFile(name, target, stat.st_size, datetime.fromtimestamp(stat.st_mtime))


def _verify(path: Path, password: str) -> str:
    """Öffnet ein Backup und liefert dessen Schema-Version (Alembic)."""
    conn = sqlcipher3.connect(":memory:")
    try:
        try:
            conn.execute("ATTACH DATABASE ? AS src KEY ?", (str(path), password))
            tables = {r[0] for r in conn.execute("SELECT name FROM src.sqlite_master")}
        except sqlcipher3.DatabaseError as e:
            raise BackupError("Passwort falsch oder Datei beschädigt.") from e
        if not {"transaction", "alembic_version"} <= tables:
            raise BackupError("Die Datei ist kein Backup dieser App.")
        row = conn.execute("SELECT version_num FROM src.alembic_version").fetchone()
        return row[0] if row else ""
    finally:
        conn.close()


def _known_revisions() -> set[str]:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    from finanz.db import MIGRATIONS_DIR

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    return {r.revision for r in ScriptDirectory.from_config(cfg).walk_revisions()}


def restore_backup(engine: Engine, backup: Path, password: str) -> tuple[Engine, Path]:
    """Spielt ein Backup zurück. Liefert die neue Engine und die Sicherheitskopie."""
    revision = _verify(backup, password)
    if revision not in _known_revisions():
        raise BackupError("Das Backup stammt aus einer neueren Version der App.")

    loc = db_location(engine)
    staged = loc.path.with_name(f".{loc.path.name}.restore")
    for f in (staged, Path(f"{staged}-wal"), Path(f"{staged}-shm")):
        f.unlink(missing_ok=True)

    # 1. Backup in eine neue Datei mit dem Schlüssel dieser Installation umschlüsseln
    conn = sqlcipher3.connect(str(staged))
    try:
        conn.execute(f"PRAGMA key = \"x'{loc.key}'\"")  # Format von make_engine geprüft
        conn.execute("ATTACH DATABASE ? AS src KEY ?", (str(backup), password))
        conn.execute("SELECT sqlcipher_export('main', 'src')")
        conn.execute("DETACH DATABASE src")
        conn.commit()
    except Exception:
        conn.close()
        staged.unlink(missing_ok=True)
        raise
    conn.close()
    staged.chmod(0o600)

    # 2. Austauschen: alte Datei als Sicherheitskopie behalten
    safety = loc.path.with_name(
        f"{loc.path.name}.vor-wiederherstellung-{datetime.now():%Y%m%d-%H%M%S}"
    )
    with _lock:
        with engine.connect() as c:
            c.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
        engine.dispose()
        shutil.move(loc.path, safety)
        for ext in ("-wal", "-shm"):
            Path(f"{loc.path}{ext}").unlink(missing_ok=True)
        staged.rename(loc.path)
    # 3. Neu öffnen und ggf. auf den aktuellen Schema-Stand bringen
    return init_database(loc.path.parent, key=loc.key), safety
