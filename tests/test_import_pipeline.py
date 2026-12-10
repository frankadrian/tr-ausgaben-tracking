from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from finanz.importing import (
    AccountHint,
    NormalizedTransaction,
    ParseResult,
    plan_import,
    register_post_import_hook,
    run_import,
    unregister_post_import_hook,
)
from finanz.importing.dedupe import compute_hashes, normalize_text
from finanz.models import Account, Bank, ImportRun, Source, Transaction

TR = AccountHint(bank=Bank.TRADE_REPUBLIC, name="Trade Republic")


def tx(day: str, cents: int, who: str = "REWE", ext: str | None = None, **kw):
    return NormalizedTransaction(
        booking_date=date.fromisoformat(day),
        amount_cents=cents,
        counterparty=who,
        external_id=ext,
        **kw,
    )


def result(*txs, hint: AccountHint = TR, warnings=None) -> ParseResult:
    return ParseResult(account=hint, transactions=list(txs), warnings=warnings or [])


def count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(Transaction))


# --- Hashing -----------------------------------------------------------------


def test_normalize_text() -> None:
    assert normalize_text("  REWE   Markt\nGmbH ") == "rewe markt gmbh"
    assert normalize_text(None) == ""


def test_identical_same_day_transactions_get_distinct_hashes() -> None:
    a, b = tx("2024-02-01", -250, "Bäcker"), tx("2024-02-01", -250, "Bäcker")
    h = compute_hashes(1, [a, b])
    assert h[0] != h[1]
    assert compute_hashes(1, [a, b]) == h  # deterministisch


def test_hash_ignores_case_and_whitespace() -> None:
    assert compute_hashes(1, [tx("2024-01-01", -1, "EDEKA  X")]) == compute_hashes(
        1, [tx("2024-01-01", -1, "edeka x")]
    )


# --- Pipeline ----------------------------------------------------------------


def test_reimport_same_file_creates_nothing_new(engine) -> None:
    data = result(tx("2024-01-05", -420), tx("2024-01-05", -420), tx("2024-01-06", 1000, "Gehalt"))
    with Session(engine) as s:
        first = run_import(s, data, Source.CSV, "a.csv")
        assert (first.n_new, first.n_dupes) == (3, 0)
        second = run_import(s, data, Source.CSV, "a.csv")
        assert (second.n_new, second.n_dupes) == (0, 3)
        assert count(s) == 3
        assert s.scalar(select(func.count()).select_from(Account)) == 1


def test_overlapping_periods_are_merged(engine) -> None:
    jan_feb = result(tx("2024-01-10", -100), tx("2024-02-01", -250), tx("2024-02-01", -250))
    feb_mar = result(tx("2024-02-01", -250), tx("2024-02-01", -250), tx("2024-03-03", -999))
    with Session(engine) as s:
        run_import(s, jan_feb, Source.CSV)
        run = run_import(s, feb_mar, Source.CSV)
        assert (run.n_new, run.n_dupes) == (1, 2)
        assert count(s) == 4


def test_external_id_dedupes_even_if_text_changed(engine) -> None:
    with Session(engine) as s:
        run_import(s, result(tx("2024-01-05", -420, "REWE Markt", ext="abc")), Source.CSV)
        # Gleiche ID, anderer Text (z. B. API liefert anderen Händlernamen als die CSV)
        run = run_import(
            s, result(tx("2024-01-05", -420, "REWE SAGT DANKE", ext="abc")), Source.API
        )
        assert (run.n_new, run.n_dupes) == (0, 1)


def test_csv_without_id_and_api_with_id_dedupe_by_content(engine) -> None:
    with Session(engine) as s:
        run_import(s, result(tx("2024-01-05", -420)), Source.CSV)
        run = run_import(s, result(tx("2024-01-05", -420, ext="xyz")), Source.API)
        assert run.n_dupes == 1


def test_duplicate_external_id_within_one_file(engine) -> None:
    with Session(engine) as s:
        run = run_import(
            s,
            result(tx("2024-01-05", -1, ext="same"), tx("2024-01-06", -2, ext="same")),
            Source.CSV,
        )
        assert (run.n_new, run.n_dupes) == (1, 1)


def test_accounts_are_separated(engine) -> None:
    other = AccountHint(bank=Bank.TRADE_REPUBLIC, name="TR Depot 2", iban="DE00123")
    with Session(engine) as s:
        run_import(s, result(tx("2024-01-05", -420)), Source.CSV)
        run = run_import(s, result(tx("2024-01-05", -420), hint=other), Source.CSV)
        assert run.n_new == 1
        assert s.scalar(select(func.count()).select_from(Account)) == 2


def test_account_found_by_iban(engine) -> None:
    hint = AccountHint(bank=Bank.TRADE_REPUBLIC, name="TR", iban="DE001")
    renamed = AccountHint(bank=Bank.TRADE_REPUBLIC, name="Anderer Name", iban="DE001")
    with Session(engine) as s:
        run_import(s, result(tx("2024-01-05", -1), hint=hint), Source.CSV)
        run_import(s, result(tx("2024-01-06", -1), hint=renamed), Source.CSV)
        assert s.scalar(select(func.count()).select_from(Account)) == 1


def test_all_fields_are_stored(engine) -> None:
    full = NormalizedTransaction(
        booking_date=date(2024, 5, 2),
        amount_cents=33840,
        fee_cents=-100,
        tax_cents=-4744,
        counterparty="Alphabet (A)",
        purpose="Sell trade",
        raw_type="SELL",
        external_id="id-1",
        symbol="US02079K3059",
        shares=-1.0,
        original_amount_cents=1732,
        original_currency="USD",
        fx_rate=0.89823,
        mcc_code="5411",
        raw={"type": "SELL"},
    )
    with Session(engine) as s:
        run = run_import(s, result(full), Source.CSV, "x.csv")
        t = s.scalar(select(Transaction))
        assert t.net_cents == 33840 - 100 - 4744
        assert (t.symbol, t.shares, t.fx_rate) == ("US02079K3059", -1.0, 0.89823)
        assert t.raw_json == {"type": "SELL"}
        assert t.import_run_id == run.id
        assert t.source is Source.CSV


def test_import_run_records_warnings_and_dates(engine) -> None:
    with Session(engine) as s:
        run = run_import(
            s, result(tx("2024-01-05", -1), warnings=["Typ FOO unbekannt"]), Source.CSV
        )
        assert run.warnings == ["Typ FOO unbekannt"]
        assert run.finished_at is not None and run.error is None


def test_plan_import_writes_nothing(engine) -> None:
    data = result(tx("2024-01-05", -1), tx("2024-01-09", -2))
    with Session(engine) as s:
        plan = plan_import(s, data)
        assert plan.account is None and len(plan.new) == 2
        assert plan.date_range == (date(2024, 1, 5), date(2024, 1, 9))
        assert count(s) == 0
        run_import(s, data, Source.CSV)
        plan = plan_import(s, data)
        assert (len(plan.new), plan.n_dupes) == (0, 2)


def test_post_import_hook_receives_new_transactions(engine) -> None:
    seen: list[int] = []

    def hook(session, created) -> None:
        seen.append(len(created))

    register_post_import_hook(hook)
    try:
        with Session(engine) as s:
            run_import(s, result(tx("2024-01-05", -1), tx("2024-01-06", -1)), Source.CSV)
            run_import(s, result(tx("2024-01-05", -1)), Source.CSV)
    finally:
        unregister_post_import_hook(hook)
    assert seen == [2, 0]


def test_failed_import_rolls_back_and_logs_error(engine) -> None:
    def broken(session, created) -> None:
        raise RuntimeError("kaputt")

    register_post_import_hook(broken)
    try:
        with Session(engine) as s, pytest.raises(RuntimeError):
            run_import(s, result(tx("2024-01-05", -1)), Source.CSV, "bad.csv")
    finally:
        unregister_post_import_hook(broken)
    with Session(engine) as s:
        assert count(s) == 0
        run = s.scalar(select(ImportRun))
        assert run.filename == "bad.csv"
        assert "kaputt" in run.error


# --- Gruppen-Zuordnung bei Wertpapieren (Teilausführungen, IPO) ---------------

ISIN = "DE0000000001"


def _csv(ext, day, cents, fee=0, symbol=ISIN, raw_type="BUY"):
    return NormalizedTransaction(
        booking_date=date.fromisoformat(day), amount_cents=cents, fee_cents=fee,
        external_id=ext, symbol=symbol, raw_type=raw_type, counterparty="Aktie AG",
    )  # fmt: skip


def _api(api_id, day, cents, fee=0, symbol=ISIN):
    return NormalizedTransaction(
        booking_date=date.fromisoformat(day), amount_cents=cents, fee_cents=fee,
        api_id=api_id, symbol=symbol, raw_type="BUY", counterparty="Aktie",
    )  # fmt: skip


PARTIAL_FILLS = [_csv("f1", "2026-03-16", -46640, fee=-100), _csv("f2", "2026-03-16", -3360)]
IPO = [
    _csv("p1", "2026-06-06", -50000, fee=-100, raw_type="IPO_SUBSCRIPTION"),
    _csv("p2", "2026-06-12", 43534, raw_type="IPO_SUBSCRIPTION"),
    _csv("p3", "2026-06-12", 0),
]


@pytest.mark.parametrize(
    ("csv_rows", "api_tx"),
    [
        (PARTIAL_FILLS, _api("order", "2026-03-16", -50000, fee=-100)),
        (IPO, _api("order", "2026-06-06", -6466, fee=-100)),
    ],
    ids=["teilausfuehrung", "ipo"],
)
@pytest.mark.parametrize("csv_first", [True, False], ids=["csv-zuerst", "api-zuerst"])
def test_group_matching_both_directions(engine, csv_rows, api_tx, csv_first) -> None:
    steps = [(result(*csv_rows), Source.CSV), (result(api_tx), Source.API)]
    if not csv_first:
        steps.reverse()
    with Session(engine) as s:
        run_import(s, *steps[0])
        second = run_import(s, *steps[1])
        assert second.n_new == 0
        rows = s.scalars(select(Transaction).order_by(Transaction.id)).all()
        # Ergebnis ist in beiden Richtungen gleich: die detaillierten CSV-Zeilen, mit API-IDs
        assert sorted(t.external_id for t in rows) == sorted(t.external_id for t in csv_rows)
        assert sorted(t.api_id for t in rows) == sorted(
            ["order"] + [f"order#{i}" for i in range(2, len(csv_rows) + 1)]
        )
        assert sum(t.net_cents for t in rows) == api_tx.amount_cents + api_tx.fee_cents
        # Nächster Abruf derselben API-Buchung erzeugt nichts Neues
        assert run_import(s, result(api_tx), Source.API).n_new == 0


def test_group_requires_same_symbol_and_exact_sum(engine) -> None:
    with Session(engine) as s:
        run_import(s, result(*PARTIAL_FILLS), Source.CSV)
        other_isin = run_import(
            s, result(_api("x", "2026-03-16", -50000, -100, "XX000")), Source.API
        )
        wrong_sum = run_import(s, result(_api("y", "2026-03-16", -50001, -100)), Source.API)
        too_far = run_import(s, result(_api("z", "2026-04-16", -50000, -100)), Source.API)
        assert (other_isin.n_new, wrong_sum.n_new, too_far.n_new) == (1, 1, 1)
