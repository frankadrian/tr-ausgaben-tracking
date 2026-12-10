from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from finanz.categorize import (
    FALLBACK_PRIORITY,
    OWN_IBANS,
    OWN_NAMES,
    Categorizer,
    category_paths,
    recompute_all,
    seed_default_rules,
    set_setting,
)
from finanz.importing import AccountHint, NormalizedTransaction, ParseResult, run_import
from finanz.main import create_app
from finanz.models import (
    Bank,
    CategorySource,
    Rule,
    RuleField,
    RuleOperator,
    Source,
    Transaction,
)

TR = AccountHint(bank=Bank.TRADE_REPUBLIC, name="Trade Republic")


def ntx(who, cents=-1000, raw_type="CARD_TRANSACTION", mcc=None, purpose=None, iban=None, day=1):
    return NormalizedTransaction(
        booking_date=date(2026, 1, day), amount_cents=cents, counterparty=who, purpose=purpose,
        raw_type=raw_type, mcc_code=mcc, counterparty_iban=iban, external_id=f"{who}-{day}-{cents}",
    )  # fmt: skip


def load(engine, *txs) -> None:
    with Session(engine) as s:
        run_import(s, ParseResult(account=TR, transactions=list(txs)), Source.CSV)


def cats(engine) -> dict[str, tuple[str | None, str]]:
    """Gegenpartei → (Kategoriepfad, Quelle)"""
    with Session(engine) as s:
        paths = {v: k for k, v in category_paths(s).items()}
        return {
            t.counterparty: (paths.get(t.category_id), str(t.category_source))
            for t in s.scalars(select(Transaction))
        }


def add_rule(engine, value, path, field=RuleField.ANY_TEXT, op=RuleOperator.CONTAINS, **kw):
    with Session(engine) as s:
        s.add(
            Rule(field=field, operator=op, value=value, category_id=category_paths(s)[path], **kw)
        )
        s.commit()
        recompute_all(s)


# --- automatische Zuordnung beim Import ------------------------------------------


def test_import_categorizes_by_merchant_type_and_mcc(engine) -> None:
    load(
        engine,
        ntx("REWE Markt GmbH"),
        ntx("Netflix.com"),
        ntx("Kleiner Laden", mcc="5411"),
        ntx("Pizzeria Roma", mcc="5812"),
        ntx("Apple Inc", cents=-50000, raw_type="BUY"),
        ntx("Trade Republic", cents=150, raw_type="INTEREST_PAYMENT"),
        ntx("Trade Republic Saveback", cents=1500, raw_type="BENEFITS_SAVEBACK"),
        ntx("Unbekannt XY"),
    )
    c = cats(engine)
    assert c["REWE Markt GmbH"] == ("Lebensmittel/Supermarkt", "rule")
    assert c["Netflix.com"] == ("Abos/Streaming", "rule")
    assert c["Kleiner Laden"] == ("Lebensmittel/Supermarkt", "mcc")
    assert c["Pizzeria Roma"] == ("Restaurants/Restaurant & Café", "mcc")
    assert c["Apple Inc"] == ("Investment/Kauf", "type")
    assert c["Trade Republic"] == ("Einkommen/Kapitalerträge", "type")
    assert c["Trade Republic Saveback"] == ("Einkommen/Cashback", "type")
    assert c["Unbekannt XY"] == (None, "none")


def test_merchant_rule_beats_mcc_but_fallback_does_not(engine) -> None:
    # dm hat MCC 5912 (Apotheke) – die Händlerregel ist genauer
    load(engine, ntx("dm-drogerie markt", mcc="5912"), ntx("PayPal *Bioladen", mcc="5411"),
         ntx("PayPal *Irgendwas"))  # fmt: skip
    c = cats(engine)
    assert c["dm-drogerie markt"] == ("Lebensmittel/Drogerie", "rule")
    assert c["PayPal *Bioladen"] == ("Lebensmittel/Supermarkt", "mcc")
    assert c["PayPal *Irgendwas"] == ("Shopping/Online", "rule")  # ohne MCC greift die Auffangregel


def test_contains_respects_word_boundaries(engine) -> None:
    load(engine, ntx("Mobilfunk Laden"), ntx("OBI Baumarkt"), ntx("Total Tankstelle"))
    c = cats(engine)
    assert c["Mobilfunk Laden"][0] is None  # 'obi' steckt in 'Mobil', ist aber kein Wort
    assert c["OBI Baumarkt"][0] == "Shopping/Baumarkt & Garten"


def test_system_rules_do_not_apply_to_transfers(engine) -> None:
    load(engine, ntx("Otto Müller", raw_type="TRANSFER_OUTBOUND"), ntx("Otto Versand"))
    c = cats(engine)
    assert c["Otto Müller"] == (None, "none")
    assert c["Otto Versand"] == ("Shopping/Online", "rule")


# --- Regeln ---------------------------------------------------------------------


def test_priority_decides_between_matching_rules(engine) -> None:
    load(engine, ntx("REWE To Go"))
    assert cats(engine)["REWE To Go"][0] == "Lebensmittel/Supermarkt"
    add_rule(engine, "rewe to go", "Restaurants/Fast Food", priority=50)
    assert cats(engine)["REWE To Go"] == ("Restaurants/Fast Food", "rule")
    add_rule(engine, "to go", "Freizeit", priority=10)
    assert cats(engine)["REWE To Go"][0] == "Freizeit"


@pytest.mark.parametrize(
    ("field", "op", "value", "hit"),
    [
        (RuleField.COUNTERPARTY, RuleOperator.EQUALS, "  hausverwaltung   meier ", True),
        (RuleField.COUNTERPARTY, RuleOperator.EQUALS, "hausverwaltung", False),
        (RuleField.COUNTERPARTY, RuleOperator.CONTAINS, "verwaltung meier", True),  # Teilwort ok
        (RuleField.PURPOSE, RuleOperator.CONTAINS, "miete", True),
        (RuleField.COUNTERPARTY, RuleOperator.CONTAINS, "miete", False),
        (RuleField.PURPOSE, RuleOperator.REGEX, r"^miete\s+\d{2}/\d{4}$", True),
        (RuleField.RAW_TYPE, RuleOperator.EQUALS, "transfer_outbound", True),
        (RuleField.AMOUNT, RuleOperator.AMOUNT_RANGE, "-1000..-800", True),
        (RuleField.AMOUNT, RuleOperator.AMOUNT_RANGE, "..-1000", False),
    ],
)
def test_rule_operators(engine, field, op, value, hit) -> None:
    load(engine, ntx("Hausverwaltung Meier", cents=-95000, raw_type="TRANSFER_OUTBOUND",
                     purpose="Miete 01/2026"))  # fmt: skip
    add_rule(engine, value, "Wohnen/Miete", field=field, op=op)
    assert (cats(engine)["Hausverwaltung Meier"][0] == "Wohnen/Miete") is hit


def test_rule_amount_bounds(engine) -> None:
    load(engine, ntx("Amazon klein", cents=-1500, day=1), ntx("Amazon gross", cents=-60000, day=2))
    add_rule(engine, "amazon", "Shopping/Elektronik", amount_max_cents=-50000, priority=10)
    c = cats(engine)
    assert c["Amazon gross"][0] == "Shopping/Elektronik"
    assert c["Amazon klein"][0] == "Shopping/Online"


def test_disabled_rule_is_ignored(engine) -> None:
    load(engine, ntx("Spotify AB"))
    with Session(engine) as s:
        for r in s.scalars(select(Rule).where(Rule.value == "spotify")):
            r.enabled = False
        s.commit()
        recompute_all(s)
    assert cats(engine)["Spotify AB"] == (None, "none")


# --- Umbuchungen ----------------------------------------------------------------


def test_own_iban_and_name_become_transfer(engine) -> None:
    load(
        engine,
        ntx("Girokonto", cents=100000, raw_type="TRANSFER_INBOUND", iban="DE02120300000000202051"),
        ntx("Max Mustermann", cents=-5000, raw_type="TRANSFER_INSTANT_OUTBOUND"),
        ntx("Max Mustermann GmbH", cents=-5000, raw_type="TRANSFER_OUTBOUND"),
        ntx("max mustermann", cents=-700, mcc="5411"),  # Kartenzahlung, keine Umbuchung
    )
    with Session(engine) as s:
        set_setting(s, OWN_IBANS, ["DE02 1203 0000 0000 2020 51"])
        set_setting(s, OWN_NAMES, ["Max  Mustermann"])
        s.commit()
        recompute_all(s)
    c = cats(engine)
    assert c["Girokonto"] == ("Umbuchung", "type")
    assert c["Max Mustermann"] == ("Umbuchung", "type")
    assert c["Max Mustermann GmbH"][0] is None
    assert c["max mustermann"][0] == "Lebensmittel/Supermarkt"


# --- manuell, Neuberechnung, Zusammenführung -------------------------------------


def test_manual_category_survives_recompute(engine) -> None:
    load(engine, ntx("REWE"))
    with Session(engine) as s:
        t = s.scalar(select(Transaction))
        t.category_id = category_paths(s)["Freizeit"]
        t.category_source = CategorySource.MANUAL
        s.commit()
        assert recompute_all(s)["changed"] == 0
    assert cats(engine)["REWE"] == ("Freizeit", "manual")


def test_merge_adds_mcc_and_recategorizes(engine) -> None:
    """API-Buchung ohne MCC wird beim CSV-Import ergänzt → MCC-Kategorie."""
    with Session(engine) as s:
        api = NormalizedTransaction(
            booking_date=date(2026, 1, 1),
            amount_cents=-990,
            counterparty="Laden 42",
            raw_type="CARD_TRANSACTION",
            api_id="a1",
        )
        run_import(s, ParseResult(account=TR, transactions=[api]), Source.API)
    assert cats(engine)["Laden 42"] == (None, "none")
    load(engine, ntx("LADEN 42 SAGT DANKE", cents=-990, mcc="5812"))
    assert cats(engine)["Laden 42"] == ("Restaurants/Restaurant & Café", "mcc")


def test_seed_default_rules_is_idempotent_and_syncs_priority(engine) -> None:
    with Session(engine) as s:
        n = s.query(Rule).count()
        assert seed_default_rules(s) == 0
        paypal = s.scalar(select(Rule).where(Rule.value == "paypal"))
        paypal.priority, paypal.enabled = 500, False
        s.flush()
        seed_default_rules(s)
        assert (paypal.priority, paypal.enabled) == (FALLBACK_PRIORITY, False)
        assert s.query(Rule).count() == n


def test_categorizer_never_touches_manual(engine) -> None:
    with Session(engine) as s:
        t = Transaction(category_source=CategorySource.MANUAL, category_id=None, raw_type="BUY",
                        amount_cents=-1, fee_cents=0, tax_cents=0)  # fmt: skip
        assert Categorizer(s).apply(t) is False


# --- HTTP -----------------------------------------------------------------------


@pytest.fixture
def client(engine):
    return TestClient(create_app(engine=engine))


def cat_id(client, path):
    cs = client.get("/api/categories").json()
    parent, _, child = path.partition("/")
    p = next(c for c in cs if c["name"] == parent and c["parent_id"] is None)
    return (
        p["id"]
        if not child
        else next(c["id"] for c in cs if c["name"] == child and c["parent_id"] == p["id"])
    )


def test_api_uncategorized_rule_from_group_and_stats(client, engine) -> None:
    load(engine, ntx("Hausverwaltung", -95000, "TRANSFER_OUTBOUND", day=1),
         ntx("Hausverwaltung", -95000, "TRANSFER_OUTBOUND", day=2), ntx("REWE"))  # fmt: skip
    groups = client.get("/api/categorize/uncategorized").json()
    assert [(g["counterparty"], g["count"], g["sum_cents"]) for g in groups] == [
        ("Hausverwaltung", 2, -190000)
    ]
    rule = {"field": "counterparty", "operator": "equals", "value": "Hausverwaltung",
            "category_id": cat_id(client, "Wohnen/Miete")}  # fmt: skip
    test = client.post("/api/rules/test", json=rule).json()
    assert (test["n_matches"], test["n_would_change"]) == (2, 2)
    r = client.post("/api/rules", json=rule)
    assert r.status_code == 201 and r.json()["changed"] == 2
    assert client.get("/api/categorize/uncategorized").json() == []
    stats = client.get("/api/categorize/stats").json()
    assert (stats["total"], stats["uncategorized"]) == (3, 0)
    assert stats["by_source"]["rule"] == 3

    own = [x for x in client.get("/api/rules").json() if not x["is_system"]]
    assert own[0]["category"] == "Wohnen / Miete"
    assert client.delete(f"/api/rules/{own[0]['id']}").json()["changed"] == 2


def test_api_rejects_invalid_rules(client) -> None:
    base = {"category_id": cat_id(client, "Freizeit")}
    bad = [
        {"field": "any_text", "operator": "regex", "value": "(", **base},
        {"field": "any_text", "operator": "contains", "value": "  ", **base},
        {"field": "amount", "operator": "amount_range", "value": "abc", **base},
        {"field": "counterparty", "operator": "amount_range", "value": "1..2", **base},
        {"field": "any_text", "operator": "contains", "value": "x", "category_id": 99999},
    ]
    assert [client.post("/api/rules", json=b).status_code for b in bad] == [422, 422, 422, 422, 400]
    system = next(r for r in client.get("/api/rules").json() if r["is_system"])
    assert client.delete(f"/api/rules/{system['id']}").status_code == 400
    r = client.patch(f"/api/rules/{system['id']}", json={"enabled": False})
    assert r.status_code == 200 and r.json()["rule"]["enabled"] is False


def test_api_manual_assign_suggests_rule(client, engine) -> None:
    load(engine, ntx("Sportverein", -2000, "TRANSFER_DIRECT_DEBIT_INBOUND", day=1),
         ntx("Sportverein", -2000, "TRANSFER_DIRECT_DEBIT_INBOUND", day=2))  # fmt: skip
    with Session(engine) as s:
        tx_id = s.scalars(select(Transaction.id)).first()
    sport = cat_id(client, "Freizeit/Sport")
    r = client.put(f"/api/transactions/{tx_id}/category", json={"category_id": sport}).json()
    assert r["category_source"] == "manual"
    assert r["suggestion"] == {
        "field": "counterparty",
        "operator": "equals",
        "value": "Sportverein",
        "category_id": sport,
        "n_similar": 1,
    }
    r = client.put(f"/api/transactions/{tx_id}/category", json={"category_id": None}).json()
    assert (r["category_id"], r["category_source"]) == (None, "none")


def test_api_own_accounts(client, engine) -> None:
    load(engine, ntx("Ich", 5000, "TRANSFER_INBOUND", iban="DE02120300000000202051"))
    body = {"ibans": ["de02 1203 0000 0000 2020 51", ""], "names": [" Max  M "]}
    r = client.put("/api/settings/own-accounts", json=body)
    assert r.status_code == 200 and r.json()["changed"] == 1
    assert client.get("/api/settings/own-accounts").json() == {
        "ibans": ["DE02120300000000202051"],
        "names": ["Max M"],
    }
    assert client.put("/api/settings/own-accounts", json={"ibans": ["12345"]}).status_code == 422


def test_kategorien_page_is_served(client) -> None:
    assert '<div id="root">' in client.get("/kategorien").text
