"""S-15: Erkennung wiederkehrender Zahlungen mit synthetischen Daten."""

import random
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from finanz.categorize import OWN_NAMES, recompute_all, set_setting
from finanz.importing import AccountHint, NormalizedTransaction, ParseResult, run_import
from finanz.main import create_app
from finanz.models import Bank, Source
from finanz.recurring import add_months, detect_recurring, normalize

TR = AccountHint(bank=Bank.TRADE_REPUBLIC, name="Trade Republic")
REF = date(2026, 12, 9)  # jüngste Buchung = Bezugsdatum
_n = 0


def tx(day: date, who: str, cents: int, raw_type="CARD_TRANSACTION", **kw):
    global _n
    _n += 1
    return NormalizedTransaction(
        booking_date=day, amount_cents=cents, counterparty=who, raw_type=raw_type,
        external_id=f"r{_n}", **kw,
    )  # fmt: skip


def monthly(who: str, cents: list[int], start: date, raw_type="CARD_TRANSACTION", jitter=0):
    rnd = random.Random(who)  # noqa: S311 – nur Testdaten
    return [
        tx(add_months(start, i) + timedelta(days=rnd.randint(-jitter, jitter)), who, c, raw_type)
        for i, c in enumerate(cents)
    ]


def build() -> list[NormalizedTransaction]:
    rnd = random.Random(42)  # noqa: S311
    data = [
        # Abo mit Preiserhöhung, Kartenzahlung mit wechselnder Referenznummer
        *[
            tx(add_months(date(2026, 2, 15), i), f"NETFLIX.COM {4029357700 + i}", c)
            for i, c in enumerate([-1299] * 5 + [-1399] * 5)
        ],
        # Lastschrift mit leicht verschobenen Abbuchungstagen (Wochenende)
        *monthly("Vodafone GmbH", [-3999] * 9, date(2026, 4, 1), "DIRECT_DEBIT", jitter=3),
        # Strom: schwankender Betrag
        *monthly("Stadtwerke", [-8000, -8800, -7500, -9100, -8200, -7900], date(2026, 7, 5)),
        # Jahresabo: 2 Zahlungen mit gleichem Betrag
        tx(date(2025, 11, 20), "ADAC e.V.", -12000, "DIRECT_DEBIT"),
        tx(date(2026, 11, 22), "ADAC e.V.", -12000, "DIRECT_DEBIT"),
        # Händler mit Abo und Einzelkäufen
        *monthly("Amazon", [-899] * 6, date(2026, 6, 3)),
        *[
            tx(date(2026, 6, 1) + timedelta(days=d), "Amazon", -rnd.randint(1500, 9000))
            for d in (4, 19, 47, 80, 133)
        ],
        # Beendetes Abo (letzte Zahlung im Juli)
        *monthly("Fitnessstudio", [-2990] * 5, date(2026, 3, 1), "DIRECT_DEBIT"),
        # Wöchentlicher Einkauf: kein Abo
        *[
            tx(date(2026, 6, 6) + timedelta(weeks=w), "REWE", -rnd.randint(2000, 9000))
            for w in range(26)
        ],
        # Zufällige Einzelkäufe
        tx(date(2026, 2, 3), "Ikea", -24900),
        tx(date(2026, 8, 3), "Ikea", -3100),
        # Nicht wiederkehrende Beträge im Jahresabstand
        tx(date(2025, 12, 1), "Mediamarkt", -49900),
        tx(date(2026, 12, 1), "Mediamarkt", -2999),
        # Ausgeschlossen: eigene Umbuchung und Sparplan
        *monthly("Max Muster", [-50000] * 6, date(2026, 6, 2), "TRANSFER_OUTBOUND"),
        *monthly("iShares MSCI World", [-10000] * 6, date(2026, 6, 2), "BUY"),
        # Einnahmen zählen nicht
        *monthly("Arbeitgeber", [300000] * 6, date(2026, 7, 1), "TRANSFER_INBOUND"),
        tx(REF, "Bäckerei", -350),
    ]
    return data


@pytest.fixture
def db(engine):
    with Session(engine) as s:
        run_import(s, ParseResult(account=TR, transactions=build()), Source.CSV)
        set_setting(s, OWN_NAMES, ["Max Muster"])
        s.commit()
        recompute_all(s)
        yield s


@pytest.fixture
def found(db):
    items, ref = detect_recurring(db)
    assert ref == REF
    return {r.key: r for r in items}


def test_detects_expected_series_only(found) -> None:
    names = {r.counterparty.split()[0] for r in found.values()}
    assert names == {"NETFLIX.COM", "Vodafone", "Stadtwerke", "ADAC", "Amazon", "Fitnessstudio"}


def test_price_change_and_reference_numbers(found) -> None:
    r = found["netflix com"]
    assert r.interval.key == "monthly" and len(r.payments) == 10
    assert r.amount_cents == 1399 and not r.variable
    assert [(c.day, c.old_cents, c.new_cents) for c in r.price_changes] == [
        (date(2026, 7, 15), 1299, 1399)
    ]
    assert r.next_date == date(2026, 12, 15) and r.active


def test_shifted_debit_days_still_monthly(found) -> None:
    r = found["vodafone gmbh"]
    assert r.interval.key == "monthly" and r.monthly_cents == 3999 and not r.price_changes


def test_variable_amount(found) -> None:
    r = found["stadtwerke"]
    assert r.variable and r.price_changes == []
    assert r.amount_cents == 8200  # Median der letzten drei (9100, 8200, 7900)


def test_yearly_is_spread_per_month(found) -> None:
    r = found["adac e v"]
    assert r.interval.key == "yearly" and r.amount_cents == 12000
    assert r.monthly_cents == 1000
    assert r.next_date == date(2027, 11, 22) and r.active


def test_subscription_separated_from_single_purchases(found) -> None:
    (r,) = [r for k, r in found.items() if k.startswith("amazon")]
    assert r.interval.key == "monthly" and len(r.payments) == 6
    assert {p.cents for p in r.payments} == {899}


def test_ended_subscription_is_inactive(found) -> None:
    r = found["fitnessstudio"]
    assert not r.active and r.payments[-1].day == date(2026, 7, 1)


def test_excludes_groceries_transfers_investments_income(found) -> None:
    for key in ("rewe", "max muster", "ishares msci world", "arbeitgeber", "ikea", "mediamarkt"):
        assert key not in found


def test_api_overview(engine, db) -> None:
    data = TestClient(create_app(engine=engine)).get("/api/recurring").json()
    assert data["reference_date"] == "2026-12-09"
    assert data["active_count"] == 5
    # 13,99 + 39,99 + 82,00 + 10,00 (ADAC/12) + 8,99
    assert data["monthly_total_cents"] == 1399 + 3999 + 8200 + 1000 + 899
    first = data["items"][0]
    assert first["counterparty"] == "Stadtwerke" and first["variable"] is True
    assert data["items"][-1]["counterparty"] == "Fitnessstudio" and not data["items"][-1]["active"]
    netflix = next(i for i in data["items"] if i["counterparty"] == "NETFLIX.COM")
    assert netflix["price_changes"] == [
        {"date": "2026-07-15", "old_cents": 1299, "new_cents": 1399}
    ]
    assert netflix["interval_label"] == "monatlich" and netflix["next_date"] == "2026-12-15"


def test_empty_database(engine) -> None:
    data = TestClient(create_app(engine=engine)).get("/api/recurring").json()
    assert data["items"] == [] and data["monthly_total_cents"] == 0


@pytest.mark.parametrize(
    ("raw", "key"),
    [
        ("PAYPAL *Netflix 4029357733", "paypal netflix"),
        ("Spotify P1A2B3C4D5", "spotify"),
        ("  Vodafone GmbH ", "vodafone gmbh"),
        ("1&1", "1 1"),
        ("12345678", "12345678"),
    ],
)
def test_normalize(raw, key) -> None:
    assert normalize(raw) == key


def test_add_months_clamps_month_end() -> None:
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 11, 30), 3) == date(2027, 2, 28)
    assert add_months(date(2026, 12, 15), 12) == date(2027, 12, 15)
