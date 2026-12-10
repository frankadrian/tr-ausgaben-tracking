import sqlite3
from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from finanz import config
from finanz.db import WrongKeyError, init_database, make_engine
from finanz.keystore import DB_KEY_NAME, SERVICE
from finanz.models import Account, Bank, Category, Source, Transaction
from finanz.seed import DEFAULT_CATEGORIES


def _add_tx(session: Session, account: Account, **kw) -> Transaction:
    tx = Transaction(
        account=account,
        booking_date=kw.pop("booking_date", date(2024, 1, 31)),
        amount_cents=kw.pop("amount_cents", -420),
        source=Source.CSV,
        import_hash=kw.pop("import_hash", "h1"),
        **kw,
    )
    session.add(tx)
    session.flush()
    return tx


def test_schema_and_roundtrip(engine) -> None:
    with Session(engine) as s:
        acc = Account(bank=Bank.TRADE_REPUBLIC, name="Trade Republic")
        s.add(acc)
        tx = _add_tx(s, acc, fee_cents=-100, tax_cents=-4744, amount_cents=33840)
        s.commit()
        assert tx.net_cents == 33840 - 100 - 4744
        assert s.get(Transaction, tx.id).account.bank is Bank.TRADE_REPUBLIC


def test_amounts_are_integer_cents(engine) -> None:
    with engine.connect() as c:
        cols = {r[1]: r[2] for r in c.exec_driver_sql('PRAGMA table_info("transaction")')}
    assert cols["amount_cents"] == "INTEGER"
    assert cols["fee_cents"] == "INTEGER"
    assert cols["tax_cents"] == "INTEGER"


def test_duplicate_import_hash_rejected(engine) -> None:
    with Session(engine) as s:
        acc = Account(bank=Bank.TRADE_REPUBLIC, name="TR")
        s.add(acc)
        _add_tx(s, acc, import_hash="same")
        with pytest.raises(IntegrityError):
            _add_tx(s, acc, import_hash="same")


def test_db_file_is_encrypted(tmp_path, db_key) -> None:
    eng = init_database(tmp_path / "enc", key=db_key)
    eng.dispose()
    path = tmp_path / "enc" / config.DB_FILENAME
    assert not path.read_bytes().startswith(b"SQLite format 3")
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(path).execute("SELECT * FROM sqlite_master").fetchall()


def test_wrong_key_fails(tmp_path, db_key) -> None:
    init_database(tmp_path / "enc", key=db_key).dispose()
    other = make_engine(tmp_path / "enc" / config.DB_FILENAME, "0" * 64)
    with pytest.raises(WrongKeyError):
        other.connect()


def test_key_must_be_hex() -> None:
    with pytest.raises(ValueError):
        make_engine(config.data_dir() / "x.db", "x'; DROP TABLE account; --")


def test_first_start_creates_key_in_keyring_and_reuses_it(isolated_env) -> None:
    init_database().dispose()
    key = isolated_env.get_password(SERVICE, DB_KEY_NAME)
    assert key is not None and len(key) == 64
    # zweiter Start: gleicher Schlüssel, DB öffnet sich
    init_database().dispose()
    assert isolated_env.get_password(SERVICE, DB_KEY_NAME) == key
    data = config.data_dir()
    assert (data / config.DB_FILENAME).exists()
    assert oct(data.stat().st_mode & 0o777) == "0o700"


def test_default_data_dir_is_app_support(monkeypatch) -> None:
    monkeypatch.delenv("FINANZ_DATA_DIR")
    assert config.data_dir().parts[-3:] == ("Library", "Application Support", "finanz-app")


def test_default_categories_seeded_once(tmp_path, db_key) -> None:
    init_database(tmp_path / "s", key=db_key).dispose()
    eng = init_database(tmp_path / "s", key=db_key)  # zweiter Start: keine Duplikate
    expected = sum(1 + len(children) for *_, children in DEFAULT_CATEGORIES)
    with Session(eng) as s:
        assert s.scalar(select(func.count()).select_from(Category)) == expected
        top = set(s.scalars(select(Category.name).where(Category.parent_id.is_(None))))
    eng.dispose()
    required = {
        "Wohnen", "Lebensmittel", "Mobilität", "Freizeit", "Abos", "Versicherungen",
        "Gesundheit", "Shopping", "Restaurants", "Reisen", "Sonstiges", "Einkommen",
        "Umbuchung", "Investment",
    }  # fmt: skip
    assert required <= top
