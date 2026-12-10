import random
import time
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert
from sqlalchemy.orm import Session

from finanz.categorize import category_paths
from finanz.importing import AccountHint, NormalizedTransaction, ParseResult, run_import
from finanz.main import create_app
from finanz.models import Account, Bank, CategorySource, Source, Transaction

TR = AccountHint(bank=Bank.TRADE_REPUBLIC, name="Trade Republic")


def ntx(who, cents, day, raw_type="CARD_TRANSACTION", purpose=None, **kw):
    return NormalizedTransaction(
        booking_date=date(2026, 1, 1) + timedelta(days=day), amount_cents=cents,
        counterparty=who, purpose=purpose, raw_type=raw_type, external_id=f"{who}-{day}", **kw,
    )  # fmt: skip


@pytest.fixture
def client(engine):
    with Session(engine) as s:
        run_import(
            s,
            ParseResult(
                account=TR,
                transactions=[
                    ntx("REWE Markt", -2350, 0),
                    ntx("Bäckerei Müller", -480, 1, purpose="Brötchen 100%_frisch"),
                    ntx("Arbeitgeber GmbH", 350000, 2, "TRANSFER_INBOUND", "Gehalt Januar"),
                    ntx("Apple Inc", -50000, 31, "BUY", fee_cents=-100, symbol="US0378331005"),
                    ntx("Netflix", -1399, 40),
                    ntx("EDEKA", -6150, 45),
                ],
            ),
            Source.CSV,
        )  # fmt: skip
    return TestClient(create_app(engine=engine))


def get(client, **params):
    r = client.get("/api/transactions", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def names(page):
    return [t["counterparty"] for t in page["items"]]


def test_default_newest_first_with_sums(client) -> None:
    p = get(client)
    assert p["total"] == 6 and names(p)[0] == "EDEKA"
    assert p["sum_in_cents"] == 350000
    assert p["sum_out_cents"] == -(2350 + 480 + 50100 + 1399 + 6150)
    assert p["sum_cents"] == p["sum_in_cents"] + p["sum_out_cents"]
    apple = next(t for t in p["items"] if t["counterparty"] == "Apple Inc")
    assert (apple["amount_cents"], apple["fee_cents"], apple["net_cents"]) == (-50000, -100, -50100)
    assert apple["account"] == "Trade Republic"


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"q": "müller"}, ["Bäckerei Müller"]),
        ({"q": "MÜLLER"}, ["Bäckerei Müller"]),  # Groß-/Kleinschreibung auch bei Umlauten
        ({"q": "brötchen"}, ["Bäckerei Müller"]),  # Verwendungszweck
        ({"q": "100%_"}, ["Bäckerei Müller"]),  # % und _ sind kein Platzhalter
        ({"q": "50%"}, []),
        ({"q": "US0378"}, ["Apple Inc"]),  # ISIN
        ({"q": "gehalt arbeitgeber"}, ["Arbeitgeber GmbH"]),  # alle Wörter müssen passen
        ({"date_from": "2026-01-31", "date_to": "2026-02-10"}, ["Netflix", "Apple Inc"]),
        ({"direction": "in"}, ["Arbeitgeber GmbH"]),
        ({"min_cents": -2500, "max_cents": -1000}, ["Netflix", "REWE Markt"]),
        ({"sort": "amount_asc", "page_size": 2}, ["Apple Inc", "EDEKA"]),
        ({"sort": "date_asc", "page_size": 1, "page": 2}, ["Bäckerei Müller"]),
    ],
)
def test_filters(client, params, expected) -> None:
    assert names(get(client, **params)) == expected


def test_category_filter_includes_children_and_none(client, engine) -> None:
    with Session(engine) as s:
        lebensmittel = category_paths(s)["Lebensmittel"]
    assert sorted(names(get(client, category=lebensmittel))) == [
        "Bäckerei Müller",
        "EDEKA",
        "REWE Markt",
    ]
    assert names(get(client, category="none")) == ["Arbeitgeber GmbH"]
    assert client.get("/api/transactions", params={"category": "x"}).status_code == 422


def test_manual_assignment_shows_in_list(client, engine) -> None:
    with Session(engine) as s:
        gehalt = category_paths(s)["Einkommen/Gehalt"]
    tx = get(client, category="none")["items"][0]
    client.put(f"/api/transactions/{tx['id']}/category", json={"category_id": gehalt})
    t = get(client, q="arbeitgeber")["items"][0]
    assert (t["category_id"], t["category_source"]) == (gehalt, "manual")


def test_page_size_is_limited(client) -> None:
    assert client.get("/api/transactions", params={"page_size": 1000}).status_code == 422


def test_accounts(client) -> None:
    assert client.get("/api/accounts").json() == [
        {"id": 1, "name": "Trade Republic", "bank": "tr", "n_transactions": 6}
    ]


def test_buchungen_page_is_served(client) -> None:
    assert '<div id="root">' in client.get("/buchungen?q=x").text


def test_fast_with_20000_transactions(engine) -> None:
    rnd = random.Random(1)  # noqa: S311 – Testdaten, keine Kryptografie
    words = ["REWE", "EDEKA", "Aldi", "Müller", "Netflix", "Shell", "Amazon", "Café Zentral"]
    with Session(engine) as s:
        acc = Account(bank=Bank.TRADE_REPUBLIC, name="Test")
        s.add(acc)
        s.flush()
        cats = list(category_paths(s).values())
        s.execute(
            insert(Transaction),
            [
                {
                    "account_id": acc.id,
                    "booking_date": date(2020, 1, 1) + timedelta(days=i % 2000),
                    "amount_cents": rnd.randint(-20000, 5000),
                    "fee_cents": 0,
                    "tax_cents": 0,
                    "counterparty": f"{rnd.choice(words)} {i}",
                    "purpose": f"Zweck {i}",
                    "raw_type": "CARD_TRANSACTION",
                    "category_id": rnd.choice(cats),
                    "category_source": CategorySource.RULE,
                    "source": Source.CSV,
                    "import_hash": f"h{i}",
                }
                for i in range(20_000)
            ],
        )
        s.commit()
    client = TestClient(create_app(engine=engine))
    queries = [
        {},
        {"page": 300},
        {"q": "müller"},
        {"sort": "amount_asc"},
        {"date_from": "2022-01-01", "date_to": "2022-12-31", "direction": "out"},
        {"category": cats[0]},
    ]
    for params in queries:
        start = time.perf_counter()
        p = get(client, **params)
        elapsed = time.perf_counter() - start
        assert p["total"] > 0
        assert elapsed < 0.5, f"{params}: {elapsed:.2f}s"
