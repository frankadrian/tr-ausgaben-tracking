from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from finanz import api_import
from finanz.main import create_app

FIXTURE = (
    Path(__file__).parents[1] / "fixtures" / "trade_republic" / "transaction_export_sample.csv"
)


@pytest.fixture
def client(engine):
    return TestClient(create_app(engine=engine))


def upload(data: bytes, name="export.csv", importer=None):
    files = {"file": (name, data, "text/csv")}
    return files, ({"importer": importer} if importer else {})


def test_lists_importers(client) -> None:
    assert client.get("/api/import/importers").json() == [
        {"key": "tr_csv", "label": "Trade Republic – Transaktionsexport (CSV)"}
    ]


def test_preview_writes_nothing(client) -> None:
    files, data = upload(FIXTURE.read_bytes())
    p = client.post("/api/import/preview", files=files, data=data).json()
    assert p["importer"] == "tr_csv" and p["account"] == "Trade Republic"
    assert (p["n_rows"], p["n_new"], p["n_dupes"]) == (164, 164, 0)
    assert p["account_exists"] is False
    assert p["date_from"] == "2024-01-29" and p["date_to"] >= p["date_from"]
    assert len(p["rows"]) == 20
    assert p["rows"][0]["booking_date"] >= p["rows"][-1]["booking_date"]  # neueste zuerst
    assert client.get("/api/import/runs").json() == []


def test_import_then_preview_shows_duplicates(client) -> None:
    files, data = upload(FIXTURE.read_bytes(), "tr.csv")
    run = client.post("/api/import", files=files, data=data).json()
    assert (run["n_new"], run["n_dupes"], run["source"], run["filename"]) == (
        164,
        0,
        "csv",
        "tr.csv",
    )
    p = client.post("/api/import/preview", files=files, data=data).json()
    assert (p["n_new"], p["n_dupes"], p["account_exists"]) == (0, 164, True)
    again = client.post("/api/import", files=files, data=data).json()
    assert again["n_new"] == 0
    runs = client.get("/api/import/runs").json()
    assert [r["n_new"] for r in runs] == [0, 164]  # neueste zuerst
    assert runs[0]["account"] == "Trade Republic"


def test_manual_importer_choice(client) -> None:
    files, data = upload(FIXTURE.read_bytes(), importer="tr_csv")
    assert client.post("/api/import/preview", files=files, data=data).status_code == 200
    files, data = upload(FIXTURE.read_bytes(), importer="gibtsnicht")
    assert client.post("/api/import/preview", files=files, data=data).status_code == 400


@pytest.mark.parametrize(
    ("content", "status", "text"),
    [
        (b"Buchung;Betrag\n1;2\n", 422, "nicht erkannt"),
        (b"", 400, "leer"),
    ],
)
def test_bad_files_give_readable_errors(client, content, status, text) -> None:
    files, data = upload(content)
    r = client.post("/api/import/preview", files=files, data=data)
    assert r.status_code == status and text in r.json()["detail"]


def test_broken_tr_file_reports_line(client) -> None:
    lines = FIXTURE.read_text().splitlines()
    broken = lines[1].replace('"2024-01-31","DEFAULT"', '"31.01.2024","DEFAULT"')
    files, data = upload(("\n".join([lines[0], broken]) + "\n").encode())
    r = client.post("/api/import", files=files, data=data)
    assert r.status_code == 422 and "Zeile 2" in r.json()["detail"]


def test_upload_size_limit(client, monkeypatch) -> None:
    monkeypatch.setattr(api_import, "MAX_UPLOAD_BYTES", 100)
    files, data = upload(FIXTURE.read_bytes())
    assert client.post("/api/import/preview", files=files, data=data).status_code == 413


def test_import_page_is_served_by_spa(client) -> None:
    r = client.get("/import")
    assert r.status_code == 200 and '<div id="root">' in r.text
