import asyncio
from datetime import date, datetime
from pathlib import Path

import pytest
import requests
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from finanz.connectors import tr_session as trs
from finanz.connectors.tr_mapping import (
    event_to_transaction,
    event_to_transactions,
    parse_de_number,
)
from finanz.connectors.tr_session import LoginState, TrLoginError, TrSession
from finanz.connectors.tr_sync import (
    build_result,
    remap_known_types,
    repair_saveback,
    sync_trade_republic,
)
from finanz.connectors.tr_timeline import TimelineEvent, fetch_events, parse_ts
from finanz.importing import NormalizedTransaction, ParseResult, run_import
from finanz.importing.trade_republic_csv import TradeRepublicCsvImporter
from finanz.keystore import SERVICE
from finanz.main import create_app
from finanz.models import Source, Transaction
from tests.tr_fakes import FakeTrApi, FakeWsApi, detail, item

SRC = Path(__file__).parents[1] / "src" / "finanz"


def ev(it, rows=None) -> TimelineEvent:
    return TimelineEvent(it, detail(it["id"], rows) if rows is not None else None)


# --- Hilfsfunktionen --------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "value"),
    [("1,17 €", 1.17), ("1.234,56 €", 1234.56), ("0,59545 ×  83,97 €", 0.59545), ("-5 €", -5.0)],
)
def test_parse_de_number(text, value) -> None:
    assert parse_de_number(text) == pytest.approx(value)


def test_parse_de_number_handles_text() -> None:
    assert parse_de_number("Kostenlos") is None
    assert parse_de_number(None) is None


def test_parse_ts() -> None:
    assert parse_ts("2026-12-09T12:00:14.143+0000") == datetime(2026, 12, 9, 12, 0, 14, 143000)
    assert parse_ts("2026-12-09T13:00:00.000+0100") == datetime(2026, 12, 9, 12, 0)


# --- Mapping ----------------------------------------------------------------


def test_card_payment() -> None:
    tx, warn = event_to_transaction(
        ev(
            item("c1", "2026-12-01T10:00:00.000+0000", "CARD_TRANSACTION", -12.5, "Bäcker"),
            {"Händler": "Bäckerei Beispiel", "Gesamt": "12,50 €"},
        )  # fmt: skip
    )
    assert warn is None
    assert (tx.raw_type, tx.amount_cents, tx.counterparty) == (
        "CARD_TRANSACTION",
        -1250,
        "Bäckerei Beispiel",
    )
    assert tx.api_id == "c1" and tx.external_id is None


def test_booking_date_uses_berlin_time() -> None:
    tx, _ = event_to_transaction(
        ev(item("c2", "2026-11-30T23:30:00.000+0000", "CARD_TRANSACTION", -1.0, "X"), {})
    )
    assert tx.booking_date == date(2026, 12, 1)  # 00:30 Uhr in Berlin


def test_card_refund_is_positive_card_transaction() -> None:
    tx, _ = event_to_transaction(
        ev(item("r1", "2026-12-01T10:00:00.000+0000", "CARD_REFUND", 49.0, "Shop"), {})
    )
    assert (tx.raw_type, tx.amount_cents) == ("CARD_TRANSACTION", 4900)


def test_interest_net_to_gross() -> None:
    tx, _ = event_to_transaction(
        ev(
            item("i1", "2026-12-01T03:00:00.000+0000", "INTEREST_PAYOUT", 3.33),
            {"Zinsen": "4,50 €", "Steuern": "1,17 €", "Gesamt": "3,33 €"},
        )  # fmt: skip
    )
    assert (tx.raw_type, tx.amount_cents, tx.tax_cents) == ("INTEREST_PAYMENT", 450, -117)
    assert tx.counterparty == "Trade Republic"


def test_sell_with_tax_fee_shares_isin() -> None:
    tx, _ = event_to_transaction(
        ev(
            item(
                "t1",
                "2026-11-20T09:00:00.000+0000",
                "TRADING_TRADE_EXECUTED",
                3952.73,
                "ETF",
                icon="logos/IE00B8GKDB10/v2",
            ),
            {
                "Asset": "Ein ETF",
                "Transaktion": "50 × 82,88 €",
                "Steuer": "190,27 €",
                "Gebühr": "1,00 €",
            },
        )  # fmt: skip
    )
    assert tx.raw_type == "SELL"
    assert (tx.amount_cents, tx.fee_cents, tx.tax_cents) == (414400, -100, -19027)
    assert tx.shares == -50.0 and tx.symbol == "IE00B8GKDB10"
    assert tx.counterparty == "Ein ETF"


def test_savings_plan_is_buy() -> None:
    tx, _ = event_to_transaction(
        ev(
            item("s1", "2026-12-02T09:00:00.000+0000", "TRADING_SAVINGSPLAN_EXECUTED", -50.0),
            {"Asset": "Ein ETF", "Transaktion": "0,59545 × 83,97 €", "Gebühr": "Kostenlos"},
        )  # fmt: skip
    )
    assert (tx.raw_type, tx.amount_cents, tx.fee_cents, tx.shares) == ("BUY", -5000, 0, 0.59545)


def test_saveback_is_credit_plus_buy() -> None:
    """Ein Timeline-Eintrag = Gutschrift (+X) und Kauf (−X), wie zwei Zeilen in der CSV."""
    txs, _ = event_to_transactions(
        ev(
            item(
                "sb",
                "2026-12-02T10:00:00.000+0000",
                "SAVEBACK_AGGREGATE",
                -15.0,
                "Alphabet",
                icon="logos/US02079K3059/v2",
            ),
            {"Asset": "Alphabet (A)", "Transaktion": "0,05 × 300,00 €"},
        )  # fmt: skip
    )
    credit, buy = txs
    assert (credit.raw_type, credit.amount_cents, credit.api_id) == (
        "BENEFITS_SAVEBACK",
        1500,
        "sb:saveback",
    )
    assert (buy.raw_type, buy.amount_cents, buy.api_id) == ("BUY", -1500, "sb")
    assert (buy.counterparty, buy.symbol, buy.shares) == ("Alphabet (A)", "US02079K3059", 0.05)
    assert credit.counterparty == "Trade Republic" and credit.shares is None
    assert sum(t.amount_cents for t in txs) == 0  # kontoneutral


def test_repair_old_saveback_rows(engine) -> None:
    old = _api_tx("sb1", "2026-12-02", 1500, raw_type="BENEFITS_SAVEBACK",
                  raw={"item": {"title": "Alphabet"}})  # fmt: skip
    with Session(engine) as s:
        run_import(s, _result(old), Source.API)
        assert repair_saveback(s) == 1
        rows = {t.api_id: t for t in s.scalars(select(Transaction))}
        assert rows["sb1:saveback"].amount_cents == 1500
        assert rows["sb1"].raw_type == "BUY" and rows["sb1"].amount_cents == -1500
        assert rows["sb1"].counterparty == "Alphabet"
        assert repair_saveback(s) == 0  # idempotent
        # Nächster Abruf desselben Timeline-Eintrags erzeugt nichts Neues
        again = build_result([ev(item("sb1", "2026-12-02T10:00:00.000+0000",
                                      "SAVEBACK_AGGREGATE", -15.0, "Alphabet"), {})])  # fmt: skip
        assert run_import(s, again, Source.API).n_new == 0


def test_direct_debit_with_creditor_and_iban() -> None:
    tx, _ = event_to_transaction(
        ev(
            item(
                "d1",
                "2026-12-03T09:00:00.000+0000",
                "BANK_TRANSACTION_OUTGOING_DIRECT_DEBIT",
                -189.31,
                "Strom GmbH",
            ),
            {"Empfänger": "Strom GmbH", "IBAN": "DE00 1234 5678 9012 3456 78"},
        )  # fmt: skip
    )
    assert tx.raw_type == "TRANSFER_DIRECT_DEBIT_INBOUND" and tx.amount_cents == -18931
    assert (tx.counterparty, tx.counterparty_iban) == ("Strom GmbH", "DE00123456789012345678")


@pytest.mark.parametrize(
    "it",
    [
        item("x1", "2026-12-01T10:00:00.000+0000", "CARD_TRANSACTION", -5.0, status="CANCELED"),
        item("x2", "2026-12-01T10:00:00.000+0000", "CARD_VERIFICATION", 0.0),
        item("x3", "2026-12-01T10:00:00.000+0000", "DOCUMENTS_CREATED", None),
    ],
)
def test_events_without_cash_effect_are_skipped(it) -> None:
    assert event_to_transaction(ev(it)) == (None, None)


def test_unknown_type_with_amount_warns() -> None:
    tx, warn = event_to_transaction(
        ev(item("u1", "2026-12-01T10:00:00.000+0000", "SHINY_NEW_THING", 7.0, "?"))
    )
    assert tx.raw_type == "SHINY_NEW_THING" and "SHINY_NEW_THING" in warn


# --- Timeline-Abruf -----------------------------------------------------------


def _pages():
    return [
        [
            item("a", "2026-12-05T10:00:00.000+0000", "CARD_TRANSACTION", -1.0, "A"),
            item("b", "2026-12-04T10:00:00.000+0000", "CARD_TRANSACTION", -2.0, "B"),
        ],
        [
            item("c", "2026-12-03T10:00:00.000+0000", "CARD_TRANSACTION", -3.0, "C"),
            item("d", "2026-11-01T10:00:00.000+0000", "CARD_TRANSACTION", -4.0, "D"),
        ],
    ]


def test_fetch_all_pages_with_details() -> None:
    api = FakeWsApi(_pages(), {"a": detail("a", {"Händler": "A GmbH"})})
    res = asyncio.run(fetch_events(api))
    assert [e.id for e in res.events] == ["a", "b", "c", "d"]
    assert res.events[0].detail["sections"]
    assert api.closed


def test_fetch_stops_at_since_and_skips_known_details() -> None:
    api = FakeWsApi(_pages(), {})
    res = asyncio.run(fetch_events(api, since=datetime(2026, 12, 1), known_ids={"a"}))
    assert [e.id for e in res.events] == ["a", "b", "c"]
    assert api.detail_requests == ["b", "c"]


def test_failed_detail_is_reported_not_fatal() -> None:
    api = FakeWsApi(_pages(), {}, fail_detail={"b"})
    res = asyncio.run(fetch_events(api))
    assert len(res.events) == 4 and any("b" in e for e in res.errors)


# --- Session / Login ----------------------------------------------------------


@pytest.fixture
def fake_pytr(monkeypatch):
    FakeTrApi.reset()
    monkeypatch.setattr(trs, "_make_api", lambda phone, pin: FakeTrApi(phone, pin))
    yield FakeTrApi
    FakeTrApi.reset()


@pytest.mark.parametrize(("phone", "pin"), [("0151", "1234"), ("+49151", "12a4"), ("+49151", "12")])
def test_login_input_validation(fake_pytr, phone, pin) -> None:
    with pytest.raises(TrLoginError):
        TrSession().start_login(phone, pin)


def test_login_stores_cookies_not_pin(fake_pytr, isolated_env) -> None:
    s = TrSession()
    assert s.start_login("+49 151 000000", "1234").state is LoginState.WAITING_FOR_APP
    assert s.wait_for_confirmation().state is LoginState.LOGGED_IN
    store = isolated_env.store
    assert store[(SERVICE, "tr-phone")] == "+49151000000"
    cookies = store[(SERVICE, "tr-session-cookies")]
    assert "geheim-123" in cookies and "example.com" not in cookies
    assert not any("1234" in v for v in store.values())  # PIN nie gespeichert


def test_authenticator_code_flow(fake_pytr) -> None:
    fake_pytr.needs_code = True
    s = TrSession()
    assert s.start_login("+49151000000", "1234").state is LoginState.NEEDS_CODE
    s.submit_code(" 654321 ")
    assert fake_pytr.instances[-1].completed_with == "654321"


def test_login_timeout_gives_readable_error(fake_pytr) -> None:
    fake_pytr.confirm_error = TimeoutError()
    s = TrSession()
    s.start_login("+49151000000", "1234")
    with pytest.raises(TrLoginError, match="nicht rechtzeitig"):
        s.wait_for_confirmation()
    assert s.status.state is LoginState.FAILED


def test_wrong_pin_gives_readable_error(fake_pytr) -> None:
    resp = requests.Response()
    resp.status_code = 401
    fake_pytr.login_error = requests.HTTPError(response=resp)
    with pytest.raises(TrLoginError, match="PIN falsch"):
        TrSession().start_login("+49151000000", "1234")


def test_resume_and_expired_session(fake_pytr) -> None:
    s = TrSession()
    s.start_login("+49151000000", "1234")
    s.wait_for_confirmation()
    fresh = TrSession()
    assert fresh.resume() and fresh.status.state is LoginState.LOGGED_IN
    assert fake_pytr.instances[-1].pin != "1234"  # beim Fortsetzen wird keine PIN verwendet
    cookie_names = {c.name for c in fake_pytr.instances[-1]._websession.cookies}
    assert "tr_session" in cookie_names
    fake_pytr.session_valid = False
    expired = TrSession()
    assert not expired.resume() and "abgelaufen" in expired.status.message


def test_logout_removes_cookies(fake_pytr, isolated_env) -> None:
    s = TrSession()
    s.start_login("+49151000000", "1234")
    s.wait_for_confirmation()
    s.logout()
    assert (SERVICE, "tr-session-cookies") not in isolated_env.store
    assert not TrSession().resume()


def test_api_requires_login() -> None:
    with pytest.raises(TrLoginError):
        TrSession().api()


def test_connector_never_uses_trading_functions() -> None:
    """pytr kann handeln – unser Code darf diese Funktionen nie aufrufen."""
    forbidden = ("market_order", "limit_order", "stop_market_order", "cancel_order",
                 "create_savings_plan", "change_savings_plan", "cancel_savings_plan",
                 "add_watchlist", "remove_watchlist", "_fetch_waf_token")  # fmt: skip
    for f in (SRC / "connectors").glob("*.py"):
        text = f.read_text()
        assert not [w for w in forbidden if w in text], f.name


# --- Sync zusammen mit CSV ------------------------------------------------------

CSV_FIXTURE = (
    Path(__file__).parents[1] / "fixtures" / "trade_republic" / "transaction_export_sample.csv"
)


def _api_tx(api_id, day, cents, **kw) -> NormalizedTransaction:
    return NormalizedTransaction(
        booking_date=date.fromisoformat(day), amount_cents=cents, api_id=api_id,
        counterparty=kw.pop("counterparty", "Bereinigter Name"), **kw,
    )  # fmt: skip


def _result(*txs):
    return ParseResult(account=build_result([]).account, transactions=list(txs))


def test_api_merges_into_csv_rows(engine) -> None:
    csv_res = TradeRepublicCsvImporter().parse(CSV_FIXTURE.read_bytes())
    card = next(t for t in csv_res.transactions if t.raw_type == "CARD_TRANSACTION" and t.mcc_code)
    interest = next(
        t for t in csv_res.transactions if t.raw_type == "INTEREST_PAYMENT" and t.tax_cents
    )
    with Session(engine) as s:
        run_import(s, csv_res, Source.CSV)
        run = run_import(
            s,
            _result(
                # Kartenzahlung: Timeline-Datum 2 Tage vor der CSV-Buchung, anderer Händlername
                _api_tx(
                    "api-card",
                    str(date.fromordinal(card.booking_date.toordinal() - 2)),
                    card.amount_cents,
                ),  # fmt: skip
                # Zinsen: Timeline liefert netto + Steuer aus den Details
                _api_tx(
                    "api-int",
                    str(interest.booking_date),
                    interest.amount_cents + interest.tax_cents,
                    counterparty="Trade Republic",
                ),  # fmt: skip
                _api_tx("api-new", "2030-01-01", -999),
            ),
            Source.API,
        )
        assert (run.n_new, run.n_merged) == (1, 2)
        merged = s.scalar(select(Transaction).where(Transaction.api_id == "api-card"))
        assert merged.external_id == card.external_id
        assert merged.mcc_code == card.mcc_code  # CSV-Daten bleiben erhalten
        assert merged.booking_date == card.booking_date  # CSV-Datum bleibt maßgeblich
        assert s.scalar(select(func.count()).select_from(Transaction)) == 165


def test_csv_after_api_overwrites_amount_split_and_date(engine) -> None:
    csv_res = TradeRepublicCsvImporter().parse(CSV_FIXTURE.read_bytes())
    interest = next(
        t for t in csv_res.transactions if t.raw_type == "INTEREST_PAYMENT" and t.tax_cents
    )
    net = interest.amount_cents + interest.tax_cents
    with Session(engine) as s:
        run_import(s, _result(_api_tx("i", str(interest.booking_date), net)), Source.API)
        run = run_import(s, csv_res, Source.CSV)
        assert run.n_merged == 1 and run.n_new == 163
        t = s.scalar(select(Transaction).where(Transaction.api_id == "i"))
        assert (t.amount_cents, t.tax_cents) == (interest.amount_cents, interest.tax_cents)
        assert t.external_id == interest.external_id


def test_cross_source_window_and_one_to_one(engine) -> None:
    csv_like = [
        NormalizedTransaction(
            booking_date=date(2026, 1, d),
            amount_cents=-250,
            external_id=f"e{d}",
            counterparty="Bäcker lang",
        )  # fmt: skip
        for d in (10, 11)
    ]
    with Session(engine) as s:
        run_import(s, _result(*csv_like), Source.CSV)
        run = run_import(
            s,
            _result(
                _api_tx("a1", "2026-01-10", -250),
                _api_tx("a2", "2026-01-10", -250),
                _api_tx("a3", "2026-01-10", -250),  # drittes Gegenstück gibt es nicht → neu
                _api_tx("far", "2026-01-30", -250),  # außerhalb des Fensters → neu
            ),
            Source.API,
        )
        assert (run.n_merged, run.n_new) == (2, 2)


def test_sync_end_to_end_incremental(engine, monkeypatch) -> None:
    calls = []

    async def fake_fetch(api, since=None, known_ids=None, with_details=True):
        calls.append((since, set(known_ids or ())))
        from finanz.connectors.tr_timeline import FetchResult

        return FetchResult([ev(item("z1", "2026-12-05T10:00:00.000+0000", "CARD_TRANSACTION",
                                    -3.0, "Z"), {"Händler": "Z"})])  # fmt: skip

    class LoggedIn:
        def api(self):
            return object()

    monkeypatch.setattr("finanz.connectors.tr_sync.fetch_events", fake_fetch)
    with Session(engine) as s:
        first = sync_trade_republic(s, LoggedIn()).n_new
        second = sync_trade_republic(s, LoggedIn())
        assert (first, second.n_new, second.n_dupes) == (1, 0, 1)
    assert calls[0] == (None, set())  # erster Sync: komplette Historie
    assert calls[1][0] == datetime(2026, 11, 21, 10, 0) and calls[1][1] == {"z1"}


# --- HTTP-Endpunkte -------------------------------------------------------------


def test_endpoints_login_and_sync(engine, fake_pytr, monkeypatch) -> None:
    async def fake_fetch(api, since=None, known_ids=None, with_details=True):
        from finanz.connectors.tr_timeline import FetchResult

        return FetchResult([ev(item("h1", "2026-12-05T10:00:00.000+0000", "CARD_TRANSACTION",
                                    -3.0, "H"), {})])  # fmt: skip

    monkeypatch.setattr("finanz.connectors.tr_sync.fetch_events", fake_fetch)
    client = TestClient(create_app(engine=engine, tr_session=TrSession()))
    assert client.get("/api/tr/status").json()["state"] == "logged_out"
    assert client.post("/api/tr/sync").status_code == 401
    bad = client.post("/api/tr/login", json={"phone": "0151", "pin": "1234"})
    assert bad.status_code == 400 and "+49" in bad.json()["detail"]
    assert (
        client.post("/api/tr/login", json={"phone": "+49151000000", "pin": "1234"}).json()["state"]
        == "waiting_for_app"
    )
    status = client.post("/api/tr/login/confirm").json()
    assert status["state"] == "logged_in" and status["phone"] == "+49…000"
    assert client.post("/api/tr/sync").json() == {
        "n_new": 1, "n_dupes": 0, "n_merged": 0, "warnings": [],
    }  # fmt: skip
    assert client.get("/api/tr/status").json()["last_sync"] is not None
    assert client.post("/api/tr/logout").json()["state"] == "logged_out"


def test_sync_failure_keeps_app_running(engine, fake_pytr, monkeypatch) -> None:
    async def broken(*a, **kw):
        raise RuntimeError("API geändert")

    monkeypatch.setattr("finanz.connectors.tr_sync.fetch_events", broken)
    tr = TrSession()
    tr.start_login("+49151000000", "1234")
    tr.wait_for_confirmation()
    client = TestClient(create_app(engine=engine, tr_session=tr))
    r = client.post("/api/tr/sync")
    assert r.status_code == 502 and "CSV-Import" in r.json()["detail"]
    assert client.get("/api/health").status_code == 200


def test_scheduled_transfer_is_outbound() -> None:
    tx, warn = event_to_transaction(
        ev(
            item(
                "st",
                "2026-12-01T06:00:00.000+0000",
                "BANK_TRANSACTION_OUTGOING_SCHEDULED",
                -500.0,
                "Vermieter",
            ),
            {"Empfänger": "Vermieter GmbH", "IBAN": "DE00 1"},
        )  # fmt: skip
    )
    assert warn is None
    assert (tx.raw_type, tx.counterparty) == ("TRANSFER_OUTBOUND", "Vermieter GmbH")


def test_remap_previously_unknown_types(engine) -> None:
    with Session(engine) as s:
        run_import(
            s,
            _result(
                _api_tx("old", "2026-12-01", -500, raw_type="BANK_TRANSACTION_OUTGOING_SCHEDULED"),
                _api_tx("card", "2026-12-02", -100, raw_type="CARD_TRANSACTION"),
            ),
            Source.API,
        )
        assert remap_known_types(s) == 1  # die Kartenzahlung zählt nicht als geändert
        old = select(Transaction.raw_type).where(Transaction.api_id == "old")
        assert s.scalar(old) == "TRANSFER_OUTBOUND"
        assert remap_known_types(s) == 0
