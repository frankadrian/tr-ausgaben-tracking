"""S-16: Budgets, CSV-Export, verschlüsseltes Backup + Restore."""

import csv
import io
import os
import sqlite3
import subprocess
from datetime import date
from pathlib import Path

import pytest
import sqlcipher3
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from finanz.categorize import category_paths, recompute_all
from finanz.importing import AccountHint, NormalizedTransaction, ParseResult, run_import
from finanz.main import create_app
from finanz.models import Bank, Budget, Source, Transaction

TR = AccountHint(bank=Bank.TRADE_REPUBLIC, name="Trade Republic")
_n = 0


def tx(day: str, who: str, cents: int, raw_type="CARD_TRANSACTION", **kw):
    global _n
    _n += 1
    return NormalizedTransaction(
        booking_date=date.fromisoformat(day), amount_cents=cents, counterparty=who,
        raw_type=raw_type, external_id=f"s{_n}", **kw,
    )  # fmt: skip


DATA = [
    # Lebensmittel: Sept–Nov je 300 €, Dezember 450 € (über Budget 400)
    *[tx(f"2026-{m:02d}-05", "REWE", -30000) for m in (9, 10, 11)],
    tx("2026-12-02", "REWE", -25000),
    tx("2026-12-09", "EDEKA", -20000),
    # Restaurants: Dezember 85 € bei Budget 100 → gelb
    tx("2026-12-03", "Lieferando", -8500),
    # Erstattung mindert die Ausgaben
    tx("2026-12-04", "Amazon", -6000),
    tx("2026-12-06", "Amazon", 2000),
    tx("2026-12-01", "Arbeitgeber", 300000, "TRANSFER_INBOUND"),
    tx("2026-12-07", '=HYPERLINK("http://evil")', -100, purpose="Zeile 1\nZeile 2"),
]


@pytest.fixture
def app(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # Standard-Backupordner im Test
    with Session(engine) as s:
        run_import(s, ParseResult(account=TR, transactions=DATA), Source.CSV)
        s.commit()
        recompute_all(s)
    application = create_app(engine=engine)
    yield application
    if application.state.engine is not engine:  # nach Restore neue Engine
        application.state.engine.dispose()


@pytest.fixture
def client(app):
    return TestClient(app)


def cat_id(engine, path: str) -> int:
    with Session(engine) as s:
        return category_paths(s)[path]


# --- Budgets ---------------------------------------------------------------------------


def test_budget_status_and_suggestions(client, engine) -> None:
    food = cat_id(engine, "Lebensmittel")
    food_child = cat_id(engine, "Lebensmittel/Supermarkt")
    resto = cat_id(engine, "Restaurants")
    shop = cat_id(engine, "Shopping")

    before = client.get("/api/budgets", params={"month": "2026-12"}).json()
    assert before["items"] == []
    sugg = {c["category_id"]: c["suggestion_cents"] for c in before["candidates"]}
    assert sugg[food] == 30000  # Ø September–November
    assert client.put(f"/api/budgets/{food}", json={"monthly_cents": 40000}).status_code == 200
    assert client.put(f"/api/budgets/{resto}", json={"monthly_cents": 10000}).status_code == 200
    assert client.put(f"/api/budgets/{shop}", json={"monthly_cents": 10000}).status_code == 200
    client.put(f"/api/budgets/{shop}", json={"monthly_cents": 5000})  # ändern statt doppelt

    data = client.get("/api/budgets", params={"month": "2026-12"}).json()
    items = {i["category_id"]: i for i in data["items"]}
    assert items[food]["spent_cents"] == 45000 and items[food]["status"] == "over"
    assert items[resto]["spent_cents"] == 8500 and items[resto]["status"] == "warn"
    assert (
        items[shop]["spent_cents"] == 4000 and items[shop]["status"] == "warn"
    )  # 60 − 20 Erstattung
    assert [i["category_id"] for i in data["items"]][0] == food  # höchste Auslastung zuerst
    assert data["total_budget_cents"] == 55000 and data["total_spent_cents"] == 57500
    assert food not in {c["category_id"] for c in data["candidates"]}

    # Unterkategorie, Einnahmen-Kategorie, ungültige Beträge
    assert client.put(f"/api/budgets/{food_child}", json={"monthly_cents": 100}).status_code == 422
    income = cat_id(engine, "Einkommen")
    assert client.put(f"/api/budgets/{income}", json={"monthly_cents": 100}).status_code == 422
    assert client.put(f"/api/budgets/{food}", json={"monthly_cents": 0}).status_code == 422
    assert client.put("/api/budgets/99999", json={"monthly_cents": 100}).status_code == 404
    assert client.get("/api/budgets", params={"month": "2026-13"}).status_code == 422

    assert client.delete(f"/api/budgets/{shop}").status_code == 204
    assert client.delete(f"/api/budgets/{shop}").status_code == 404
    assert len(client.get("/api/budgets", params={"month": "2026-12"}).json()["items"]) == 2


def test_overall_budget(client, engine) -> None:
    dec = {"month": "2026-12"}
    data = client.get("/api/budgets", params=dec).json()
    assert data["overall"] is None
    assert data["overall_suggestion_cents"] == 30000  # Ø Ausgaben September–November

    assert client.put("/api/budgets/total", json={"monthly_cents": 50000}).status_code == 200
    data = client.get("/api/budgets", params=dec).json()
    o = data["overall"]
    # wie Kachel „Ausgaben“: 450 + 85 + 40 (nach Erstattung) + 1 € ohne Kategorie
    assert o["spent_cents"] == 57600
    assert (
        client.get(
            "/api/analytics/summary", params={"date_from": "2026-12-01", "date_to": "2026-12-31"}
        ).json()["expense_cents"]
        == 57600
    )
    assert o["budget_cents"] == 50000 and o["status"] == "over" and o["ratio"] == 1.152
    assert data["items"] == []  # Gesamtbudget ist kein Kategorie-Budget

    client.put("/api/budgets/total", json={"monthly_cents": 60000})
    o = client.get("/api/budgets", params=dec).json()["overall"]
    assert o["budget_cents"] == 60000 and o["status"] == "warn"
    # November: 300 € von 600 €
    nov = client.get("/api/budgets", params={"month": "2026-11"}).json()["overall"]
    assert nov["spent_cents"] == 30000 and nov["status"] == "ok"

    assert client.put("/api/budgets/total", json={"monthly_cents": 0}).status_code == 422
    assert client.delete("/api/budgets/total").status_code == 204
    assert client.delete("/api/budgets/total").status_code == 404
    assert client.get("/api/budgets", params=dec).json()["overall"] is None


def test_budget_elapsed_ratio_for_running_month(client, engine) -> None:
    today = date.today()
    client.put(f"/api/budgets/{cat_id(engine, 'Lebensmittel')}", json={"monthly_cents": 100})
    data = client.get("/api/budgets", params={"month": f"{today:%Y-%m}"}).json()
    assert 0 < data["elapsed_ratio"] <= 1


def test_budget_removed_with_category(client, engine) -> None:
    food = cat_id(engine, "Lebensmittel")
    client.put(f"/api/budgets/{food}", json={"monthly_cents": 100})
    with Session(engine) as s:
        s.execute(text("DELETE FROM category WHERE id = :id"), {"id": food})
        s.commit()
        assert s.scalar(select(func.count()).select_from(Budget)) == 0  # FK-Kaskade
    assert client.get("/api/budgets").json()["items"] == []


# --- CSV-Export ------------------------------------------------------------------------


def read_csv(r) -> list[dict]:
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    text = r.content.decode("utf-8")
    assert text.startswith("﻿")
    return list(csv.DictReader(io.StringIO(text[1:]), delimiter=";"))


def test_export_uses_same_filters_as_list(client) -> None:
    params = {"date_from": "2026-12-01", "date_to": "2026-12-31", "direction": "out", "q": "rewe"}
    rows = read_csv(client.get("/api/transactions/export.csv", params=params))
    listed = client.get("/api/transactions", params=params).json()
    assert len(rows) == listed["total"] == 1
    r = rows[0]
    assert r["Datum"] == "2026-12-02" and r["Gegenpartei"] == "REWE"
    assert r["Betrag"] == "-250,00" and r["Kontowirkung"] == "-250,00"
    assert r["Kategorie"].startswith("Lebensmittel")


def test_export_all_pages_sorted_and_filename(client) -> None:
    r = client.get(
        "/api/transactions/export.csv", params={"sort": "amount_asc", "date_from": "2026-12-01"}
    )
    rows = read_csv(r)
    assert len(rows) == 7  # alle Dezember-Buchungen, nicht nur eine Seite
    assert rows[0]["Gegenpartei"] == "REWE" and rows[-1]["Gegenpartei"] == "Arbeitgeber"
    assert 'filename="buchungen_2026-12-01.csv"' in r.headers["content-disposition"]
    assert (
        "buchungen_alle.csv"
        in client.get("/api/transactions/export.csv").headers["content-disposition"]
    )


def test_export_blocks_formula_injection_and_newlines(client) -> None:
    rows = read_csv(client.get("/api/transactions/export.csv", params={"q": "hyperlink"}))
    assert rows[0]["Gegenpartei"].startswith("'=")
    assert rows[0]["Verwendungszweck"] == "Zeile 1 Zeile 2"
    assert rows[0]["Betrag"] == "-1,00"  # Zahlen bleiben Zahlen


# --- Backup & Restore ------------------------------------------------------------------

PW = "korrekt pferd batterie"


def backup(client, tmp_path) -> str:
    folder = tmp_path / "backups"
    assert client.put("/api/backup/folder", json={"path": str(folder)}).status_code == 200
    r = client.post("/api/backup", json={"password": PW})
    assert r.status_code == 200, r.text
    return r.json()["name"]


def test_backup_is_encrypted_with_password(client, tmp_path, db_key) -> None:
    name = backup(client, tmp_path)
    path = tmp_path / "backups" / name
    assert oct(path.stat().st_mode)[-3:] == "600"
    assert not path.read_bytes().startswith(b"SQLite format 3")
    assert b"REWE" not in path.read_bytes()
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(path).execute("SELECT * FROM sqlite_master").fetchall()
    # Nicht mit dem Schlüssel aus dem Schlüsselbund, nur mit dem Passwort
    c = sqlcipher3.connect(str(path))
    c.execute(f"PRAGMA key = \"x'{db_key}'\"")
    with pytest.raises(sqlcipher3.DatabaseError):
        c.execute("SELECT count(*) FROM sqlite_master").fetchall()
    c = sqlcipher3.connect(":memory:")
    c.execute("ATTACH DATABASE ? AS b KEY ?", (str(path), PW))
    assert c.execute('SELECT count(*) FROM b."transaction"').fetchone()[0] == len(DATA)

    info = client.get("/api/backup").json()
    assert info["folder"] == str(tmp_path / "backups") and info["backups"][0]["name"] == name
    assert not list((tmp_path / "backups").glob(".*.tmp"))


def test_restore_roundtrip(app, client, engine, tmp_path) -> None:
    food = cat_id(engine, "Lebensmittel")
    client.put(f"/api/budgets/{food}", json={"monthly_cents": 40000})
    name = backup(client, tmp_path)

    # Daten danach verändern
    with Session(engine) as s:
        s.execute(Transaction.__table__.delete())
        s.execute(Budget.__table__.delete())
        s.commit()
    assert client.get("/api/transactions").json()["total"] == 0

    r = client.post("/api/backup/restore", json={"name": name, "password": PW})
    assert r.status_code == 200, r.text
    assert app.state.engine is not engine
    assert client.get("/api/transactions").json()["total"] == len(DATA)
    assert client.get("/api/budgets").json()["items"][0]["category_id"] == food
    # Sicherheitskopie der vorherigen Datenbank liegt neben der DB
    db_dir = tmp_path / "db"
    assert (db_dir / r.json()["safety_copy"]).is_file()
    # App funktioniert weiter (schreibend)
    assert client.put(f"/api/budgets/{food}", json={"monthly_cents": 1}).status_code == 200
    with Session(app.state.engine) as s:
        assert s.scalar(select(func.count()).select_from(Transaction)) == len(DATA)


def test_restore_wrong_password_keeps_data(app, client, engine, tmp_path) -> None:
    name = backup(client, tmp_path)
    r = client.post("/api/backup/restore", json={"name": name, "password": "falsches passwort"})
    assert r.status_code == 400 and "Passwort" in r.json()["detail"]
    assert app.state.engine is engine
    assert client.get("/api/transactions").json()["total"] == len(DATA)
    assert not list((tmp_path / "db").glob("*vor-wiederherstellung*"))


def test_restore_only_from_backup_folder(client, tmp_path) -> None:
    backup(client, tmp_path)
    for name in ("../db/finanz.db", "/etc/passwd", "fehlt.finanzbackup", "x.db"):
        assert (
            client.post("/api/backup/restore", json={"name": name, "password": PW}).status_code
            == 404
        )


def test_restore_rejects_newer_schema(client, tmp_path) -> None:
    name = backup(client, tmp_path)
    c = sqlcipher3.connect(":memory:")
    c.execute("ATTACH DATABASE ? AS b KEY ?", (str(tmp_path / "backups" / name), PW))
    c.execute("UPDATE b.alembic_version SET version_num = '9999'")
    c.commit()
    r = client.post("/api/backup/restore", json={"name": name, "password": PW})
    assert r.status_code == 400 and "neueren Version" in r.json()["detail"]


def test_password_and_folder_validation(client, tmp_path) -> None:
    assert client.post("/api/backup", json={"password": "kurz"}).status_code == 400
    assert client.put("/api/backup/folder", json={"path": "relativ/ordner"}).status_code == 400
    ro = tmp_path / "readonly"
    ro.mkdir()
    ro.chmod(0o500)
    try:
        if not os.access(ro, os.W_OK):
            assert client.put("/api/backup/folder", json={"path": str(ro)}).status_code == 400
    finally:
        ro.chmod(0o700)


def test_default_folder_and_sync_warning(client, tmp_path) -> None:
    info = client.get("/api/backup").json()
    assert info["folder"] == str(tmp_path / "home" / "Finanz-Backups")
    assert info["sync_warning"] is None and info["backups"] == []
    docs = tmp_path / "home" / "Documents" / "Backups"
    info = client.put("/api/backup/folder", json={"path": str(docs)}).json()
    assert "iCloud" in info["sync_warning"] and Path(info["folder"]).is_dir()


def test_choose_folder_dialog(client, monkeypatch) -> None:
    import finanz.api_backup as mod

    monkeypatch.setattr(mod.sys, "platform", "darwin")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="/Volumes/Stick/Backups/\n")

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    assert client.post("/api/backup/choose-folder").json() == {"path": "/Volumes/Stick/Backups"}
    assert calls[0][0] == "/usr/bin/osascript"
    monkeypatch.setattr(
        mod.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="")
    )
    assert client.post("/api/backup/choose-folder").json() == {"path": None}
