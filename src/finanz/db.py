"""Verschlüsselte SQLite-Datenbank (SQLCipher) + Initialisierung."""

import re
import weakref
from dataclasses import dataclass
from pathlib import Path

import sqlcipher3
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import QueuePool

from finanz import config

_HEX_KEY = re.compile(r"^[0-9a-f]{64}$")
MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def _fold(text: str | None) -> str | None:
    return text.casefold() if text is not None else None


@dataclass(frozen=True)
class DbLocation:
    path: Path
    key: str


_locations: "weakref.WeakKeyDictionary[Engine, DbLocation]" = weakref.WeakKeyDictionary()


def db_location(engine: Engine) -> DbLocation:
    """Datei und Schlüssel einer mit make_engine erzeugten Engine (für Backup/Restore)."""
    return _locations[engine]


class WrongKeyError(RuntimeError):
    """Die Datenbank lässt sich mit dem Schlüssel nicht öffnen."""


def make_engine(db_path: Path, key: str) -> Engine:
    """Engine auf eine SQLCipher-Datei. `key` sind 64 Hex-Zeichen (Rohschlüssel)."""
    if not _HEX_KEY.match(key):
        raise ValueError("DB-Schlüssel muss aus 64 Hex-Zeichen bestehen")

    def connect() -> sqlcipher3.Connection:
        conn = sqlcipher3.connect(str(db_path), check_same_thread=False)
        # Rohschlüssel (kein Passwort-Hashing nötig, da zufällig erzeugt). Format ist geprüft.
        conn.execute(f"PRAGMA key = \"x'{key}'\"")
        return conn

    # module=sqlcipher3, damit SQLAlchemy dessen Fehler (IntegrityError …) korrekt übersetzt.
    # QueuePool: Die URL "sqlite://" würde sonst als In-Memory-DB behandelt (eine Verbindung je
    # Thread). FastAPI wechselt innerhalb einer Anfrage den Thread → parallele Anfragen würden
    # sich eine Verbindung teilen.
    engine = create_engine(
        "sqlite://",
        module=sqlcipher3,
        creator=connect,
        poolclass=QueuePool,
        pool_size=5,
        max_overflow=10,
    )

    _locations[engine] = DbLocation(Path(db_path), key)

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _record) -> None:  # noqa: ANN001
        cur = dbapi_conn.cursor()
        try:
            cur.execute("SELECT count(*) FROM sqlite_master")
        except sqlcipher3.DatabaseError as e:
            raise WrongKeyError("Datenbank kann nicht entschlüsselt werden") from e
        cur.execute("PRAGMA foreign_keys = ON")
        cur.execute("PRAGMA journal_mode = WAL")
        cur.close()
        # SQLite's lower() kennt nur ASCII – für die Suche nach „Müller“ eigene Funktion
        dbapi_conn.create_function("fold", 1, _fold, deterministic=True)

    return engine


def migrate(engine: Engine) -> None:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")


def init_database(data_dir: Path | None = None, key: str | None = None) -> Engine:
    """Öffnet (bzw. erzeugt) die Datenbank, migriert und legt Standarddaten an."""
    from finanz.categorize import (
        categorize_uncategorized,
        post_import_hook,
        seed_default_rules,
    )
    from finanz.importing import register_post_import_hook
    from finanz.keystore import get_or_create_db_key
    from finanz.seed import seed_defaults

    data_dir = data_dir or config.data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    data_dir.chmod(0o700)
    engine = make_engine(data_dir / config.DB_FILENAME, key or get_or_create_db_key())
    migrate(engine)
    with Session(engine) as session:
        seed_defaults(session)
        seed_default_rules(session)
        session.commit()
        # Buchungen ohne Kategorie (z. B. aus älteren Versionen) einmalig zuordnen
        categorize_uncategorized(session)
    register_post_import_hook(post_import_hook)
    return engine


def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)
