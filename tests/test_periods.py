"""Zeiträume von Gehalt zu Gehalt (periods.py, /api/periods und die Auswertungen darauf)."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from finanz.categorize import recompute_all
from finanz.importing import AccountHint, NormalizedTransaction, ParseResult, run_import
from finanz.main import create_app
from finanz.models import Bank, Category, CategorySource, Source, Transaction
from finanz.periods import Periods, expected_payday

TR = AccountHint(bank=Bank.TRADE_REPUBLIC, name="Trade Republic")
_n = 0


def tx(day: str, who: str, cents: int, raw_type="CARD_TRANSACTION"):
    global _n
    _n += 1
    return NormalizedTransaction(
        booking_date=date.fromisoformat(day), amount_cents=cents, counterparty=who,
        raw_type=raw_type, external_id=f"p{_n}",
    )  # fmt: skip


DATA = [
    # Gehalt (Zahltag 25.): 25.10. ist Sonntag → Freitag 23.10.; Dezember früher (22.12.)
    tx("2026-09-25", "Arbeitgeber", 250000, "TRANSFER_INBOUND"),
    tx("2026-10-23", "Arbeitgeber", 250000, "TRANSFER_INBOUND"),
    tx("2026-11-10", "Arbeitgeber", 50000, "TRANSFER_INBOUND"),  # Sonderzahlung, kein Zeitraum
    tx("2026-11-25", "Arbeitgeber", 250000, "TRANSFER_INBOUND"),
    tx("2026-12-22", "Arbeitgeber", 250000, "TRANSFER_INBOUND"),
    # Ausgaben über die Monatsgrenzen hinweg
    tx("2026-11-24", "REWE", -10000),  # noch Zeitraum ab 23.10.
    tx("2026-11-26", "REWE", -20000),  # Zeitraum ab 25.11.
    tx("2026-12-05", "REWE", -5000),  # Zeitraum ab 25.11.
    tx("2026-12-23", "REWE", -7000),  # Zeitraum ab 22.12.
]


@pytest.fixture
def engine_with_data(engine):
    with Session(engine) as s:
        run_import(s, ParseResult(account=TR, transactions=DATA), Source.CSV)
        s.commit()
        recompute_all(s)
        gehalt = s.scalar(select(Category.id).where(Category.name == "Gehalt"))
        s.execute(
            update(Transaction)
            .where(Transaction.counterparty == "Arbeitgeber")
            .values(category_id=gehalt, category_source=CategorySource.MANUAL)
        )
        s.commit()
    return engine


@pytest.fixture
def client(engine_with_data):
    return TestClient(create_app(engine=engine_with_data))


def salary(client) -> None:
    assert (
        client.put("/api/periods/settings", json={"mode": "salary", "payday": 25}).status_code
        == 200
    )


# --- Zahltag und Zeitraumgrenzen ----------------------------------------------------


def test_expected_payday_moves_to_previous_workday() -> None:
    assert expected_payday(2026, 11, 25) == date(2026, 11, 25)  # Mittwoch
    assert expected_payday(2026, 10, 25) == date(2026, 10, 23)  # Sonntag → Freitag
    assert expected_payday(2026, 12, 25) == date(2026, 12, 24)  # 1. Weihnachtstag → Donnerstag
    assert expected_payday(2027, 2, 31) == date(2027, 2, 26)  # 28.2. ist Sonntag
    assert expected_payday(2026, 8, 1) == date(2026, 7, 31)  # Samstag → Vormonat


def test_salary_periods_follow_salary_bookings(engine_with_data) -> None:
    with Session(engine_with_data) as s:
        p = Periods(s, "salary", 25)
        oct_, nov, dec = p.get(2026, 10), p.get(2026, 11), p.get(2026, 12)
    assert (oct_.date_from, oct_.date_to) == (date(2026, 10, 23), date(2026, 11, 24))
    assert (nov.date_from, nov.date_to) == (date(2026, 11, 25), date(2026, 12, 21))
    assert nov.label == "25.11. – 21.12.2026" and not nov.estimated_end
    # Januar-Gehalt noch nicht gebucht → erwarteter Zahltag (Mo 25.01.)
    assert (dec.date_from, dec.date_to) == (date(2026, 12, 22), date(2027, 1, 24))
    assert dec.label == "22.12.2026 – 24.01.2027" and dec.estimated_end


def test_key_of_and_match(engine_with_data) -> None:
    with Session(engine_with_data) as s:
        p = Periods(s, "salary", 25)
        assert p.key_of(date(2026, 11, 24)) == (2026, 10)
        assert p.key_of(date(2026, 11, 25)) == (2026, 11)
        assert p.key_of(date(2026, 12, 21)) == (2026, 11)
        assert p.key_of(date(2027, 1, 3)) == (2026, 12)  # über den Jahreswechsel
        assert p.match(date(2026, 11, 25), date(2026, 12, 21)).key == "2026-11"
        assert p.match(date(2026, 11, 1), date(2026, 11, 30)) is None
        assert [q.key for q in p.before(p.get(2027, 1), 3)] == ["2026-10", "2026-11", "2026-12"]

        cal = Periods(s, "calendar")
        assert cal.match(date(2026, 11, 1), date(2026, 11, 30)).label == "November 2026"
        assert cal.key_of(date(2026, 11, 24)) == (2026, 11)


def test_without_salary_bookings_uses_payday(engine) -> None:
    with Session(engine) as s:
        p = Periods(s, "salary", 26)
        nov = p.get(2026, 11)
    assert (nov.date_from, nov.date_to) == (date(2026, 11, 26), date(2026, 12, 23))


# --- API ----------------------------------------------------------------------------


def test_settings_default_and_validation(client) -> None:
    info = client.get("/api/periods").json()
    assert info["mode"] == "calendar" and info["payday"] == 25 and info["match"] is None
    assert client.put("/api/periods/settings", json={"mode": "x", "payday": 25}).status_code == 422
    assert (
        client.put("/api/periods/settings", json={"mode": "salary", "payday": 0}).status_code == 422
    )
    assert (
        client.put("/api/periods/settings", json={"mode": "salary", "payday": 32}).status_code
        == 422
    )
    salary(client)
    info = client.get("/api/periods").json()
    assert info["mode"] == "salary"
    today = date.today().isoformat()
    assert info["current"]["date_from"] <= today <= info["current"]["date_to"]


def test_navigation(client) -> None:
    salary(client)
    info = client.get(
        "/api/periods", params={"date_from": "2026-11-25", "date_to": "2026-12-21"}
    ).json()
    assert info["match"]["key"] == "2026-11"
    assert info["previous"]["date_from"] == "2026-10-23"
    assert info["next"]["date_from"] == "2026-12-22"
    # Kalendermonat ist im Gehaltsmodus kein Zeitraum
    nov = client.get("/api/periods", params={"date_from": "2026-11-01", "date_to": "2026-11-30"})
    assert nov.json()["match"] is None


def test_summary_compares_with_previous_salary_period(client) -> None:
    salary(client)
    s = client.get(
        "/api/analytics/summary", params={"date_from": "2026-11-25", "date_to": "2026-12-21"}
    ).json()
    assert s["expense_cents"] == 25000
    assert s["previous"] == {"label": "Vorzeitraum", "income_cents": 300000, "expense_cents": 10000}
    assert s["average"]["label"] == "Ø 6 Zeiträume davor"


def test_monthly_by_salary_period(client) -> None:
    salary(client)
    m = client.get("/api/analytics/monthly", params={"end_date": "2026-12-01", "months": 3}).json()
    assert m["mode"] == "salary"
    assert [(x["month"], x["date_from"], x["expense_cents"]) for x in m["months"]] == [
        ("2026-09", "2026-09-25", 0),
        ("2026-10", "2026-10-23", 10000),
        ("2026-11", "2026-11-25", 25000),
    ]
    # Kalendermodus unverändert
    client.put("/api/periods/settings", json={"mode": "calendar", "payday": 25})
    m = client.get("/api/analytics/monthly", params={"end": "2026-11", "months": 1}).json()
    assert m["months"][0]["date_from"] == "2026-11-01" and m["months"][0]["expense_cents"] == 30000


def test_budget_counts_salary_period(client) -> None:
    salary(client)
    client.put("/api/budgets/total", json={"monthly_cents": 200000})
    b = client.get("/api/budgets", params={"month": "2026-11"}).json()
    assert (b["date_from"], b["date_to"], b["mode"]) == ("2026-11-25", "2026-12-21", "salary")
    assert b["overall"]["spent_cents"] == 25000


def test_budget_days_left_in_running_period(client) -> None:
    salary(client)
    b = client.get("/api/budgets").json()  # laufender Zeitraum
    end = date.fromisoformat(b["date_to"])
    assert b["days_left"] == (end - date.today()).days + 1
    assert 0 < b["elapsed_ratio"] <= 1
