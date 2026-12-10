from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from finanz.categorize import OWN_NAMES, category_paths, recompute_all, set_setting
from finanz.importing import AccountHint, NormalizedTransaction, ParseResult, run_import
from finanz.main import create_app
from finanz.models import Bank, Source

TR = AccountHint(bank=Bank.TRADE_REPUBLIC, name="Trade Republic")
_n = 0


def tx(day: str, who: str, cents: int, raw_type="CARD_TRANSACTION", **kw):
    global _n
    _n += 1
    return NormalizedTransaction(
        booking_date=date.fromisoformat(day), amount_cents=cents, counterparty=who,
        raw_type=raw_type, external_id=f"t{_n}", **kw,
    )  # fmt: skip


DATA = [
    # Juni–November 2026: je 100 € Supermarkt (Vergleichsbasis)
    *[tx(f"2026-{m:02d}-10", "REWE", -10000) for m in range(6, 12)],
    # Dezember 2026
    tx("2026-12-01", "Arbeitgeber", 300000, "TRANSFER_INBOUND"),
    tx("2026-12-02", "REWE", -25000),
    tx("2026-12-03", "EDEKA", -5000),
    tx("2026-12-04", "Netflix", -1500),
    tx("2026-12-05", "Amazon", -8000),
    tx("2026-12-06", "Amazon", 3000),  # Erstattung mindert Ausgaben
    tx("2026-12-07", "Max Muster", -50000, "TRANSFER_OUTBOUND"),  # eigene Umbuchung
    tx("2026-12-08", "Apple", -40000, "BUY", fee_cents=-100),  # Investment
    tx("2026-12-09", "Trade Republic", 500, "INTEREST_PAYMENT"),
    tx("2026-12-10", "Unbekannt GmbH", -2000),  # ohne Kategorie
    tx("2027-01-05", "REWE", -9999),  # außerhalb
]


@pytest.fixture
def client(engine):
    with Session(engine) as s:
        run_import(s, ParseResult(account=TR, transactions=DATA), Source.CSV)
        set_setting(s, OWN_NAMES, ["Max Muster"])
        s.commit()
        recompute_all(s)
    return TestClient(create_app(engine=engine))


DEC = {"date_from": "2026-12-01", "date_to": "2026-12-31"}


def get(client, path, **params):
    r = client.get(f"/api/analytics/{path}", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_summary_excludes_transfers_and_investments(client) -> None:
    s = get(client, "summary", **DEC)
    # Einnahmen: Gehalt (ohne Kategorie, positiv) + Zinsen
    assert s["income_cents"] == 300000 + 500
    # Ausgaben: 250 + 50 + 15 + (80 − 30) + 20 (ohne Kategorie)
    assert s["expense_cents"] == 25000 + 5000 + 1500 + 5000 + 2000
    assert s["savings_cents"] == s["income_cents"] - s["expense_cents"]
    assert s["savings_rate"] == pytest.approx(s["savings_cents"] / s["income_cents"])
    assert (s["transfer_cents"], s["investment_cents"]) == (-50000, -40100)
    assert (
        s["uncategorized_count"],
        s["uncategorized_in_cents"],
        s["uncategorized_out_cents"],
    ) == (
        2,
        300000,
        -2000,
    )


def test_summary_parts_add_up_to_balance(client) -> None:
    s = get(client, "summary")
    total = sum(t.amount_cents + t.fee_cents + t.tax_cents for t in DATA)
    assert (
        s["income_cents"] - s["expense_cents"] + s["transfer_cents"] + s["investment_cents"]
        == total
    )


def test_month_comparison(client) -> None:
    s = get(client, "summary", **DEC)
    assert s["previous"] == {"label": "Vormonat", "income_cents": 0, "expense_cents": 10000}
    assert s["average"]["expense_cents"] == 10000  # Juni–November je 100 €
    assert get(client, "summary", date_from="2026-12-01", date_to="2026-12-15")["previous"] is None


def test_categories_sorted_with_children_and_comparison(client, engine) -> None:
    rows = get(client, "categories", **DEC)
    names = [(r["name"], r["expense_cents"]) for r in rows]
    assert names == [
        ("Lebensmittel", 30000),
        ("Shopping", 5000),
        ("Ohne Kategorie", 2000),
        ("Abos", 1500),
    ]
    food = rows[0]
    with Session(engine) as s:
        assert food["id"] == category_paths(s)["Lebensmittel"]
    assert food["children"] == [
        {"id": food["children"][0]["id"], "name": "Supermarkt", "expense_cents": 30000}
    ]
    assert (food["previous_cents"], food["average_cents"]) == (10000, 10000)
    assert food["share"] == pytest.approx(30000 / 38500)
    assert rows[2]["id"] is None
    # Ohne Monat kein Vergleich
    assert (
        get(client, "categories", date_from="2026-01-01", date_to="2026-12-31")[0]["previous_cents"]
        is None
    )


def test_monthly_stack(client) -> None:
    m = get(client, "monthly", end="2026-12", months=3)
    assert [x["month"] for x in m["months"]] == ["2026-10", "2026-11", "2026-12"]
    dec = m["months"][-1]
    assert dec["expense_cents"] == 38500 and sum(dec["by_category"].values()) == 38500
    assert dec["by_category"]["0"] == 2000  # ohne Kategorie
    assert m["categories"][0]["name"] == "Lebensmittel"  # größte Summe zuerst
    assert get(client, "monthly", end="2027-01", months=1)["months"][0]["expense_cents"] == 9999


def test_monthly_validation(client) -> None:
    assert client.get("/api/analytics/monthly", params={"end": "2026-13"}).status_code == 422
    assert client.get("/api/analytics/monthly", params={"months": 100}).status_code == 422


def test_top_merchants(client) -> None:
    m = get(client, "merchants", **DEC, limit=3)
    assert [(x["counterparty"], x["expense_cents"], x["count"]) for x in m] == [
        ("REWE", 25000, 1),
        ("Amazon", 5000, 2),  # netto nach Erstattung
        ("EDEKA", 5000, 1),
    ]
    assert m[0]["category"] == "Lebensmittel"
    names = {x["counterparty"] for x in get(client, "merchants", **DEC)}
    assert "Max Muster" not in names and "Apple" not in names and "Arbeitgeber" not in names


def test_range_and_validation(client) -> None:
    assert get(client, "range") == {"first": "2026-06-10", "last": "2027-01-05"}
    bad = client.get(
        "/api/analytics/summary", params={"date_from": "2026-12-31", "date_to": "2026-12-01"}
    )
    assert bad.status_code == 422


def test_empty_database(engine) -> None:
    c = TestClient(create_app(engine=engine))
    s = c.get("/api/analytics/summary").json()
    assert (s["income_cents"], s["expense_cents"], s["savings_rate"]) == (0, 0, None)
    assert c.get("/api/analytics/categories").json() == []
    assert c.get("/api/analytics/range").json() == {"first": None, "last": None}


def test_parallel_requests(client) -> None:
    """Das Dashboard fragt mehrere Endpunkte gleichzeitig ab (früher: geteilte Verbindung)."""
    from concurrent.futures import ThreadPoolExecutor

    paths = ["summary", "categories", "merchants", "monthly", "range"] * 8
    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(lambda p: client.get(f"/api/analytics/{p}").status_code, paths))
    assert codes == [200] * len(paths)
