from collections import Counter
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from finanz.importing import ImportFormatError, run_import
from finanz.importing.registry import detect_importer
from finanz.importing.trade_republic_csv import (
    COLUMNS,
    TYPE_KINDS,
    TradeRepublicCsvImporter,
    TrKind,
)
from finanz.models import Bank, Source, Transaction

FIXTURE = (
    Path(__file__).parents[1] / "fixtures" / "trade_republic" / "transaction_export_sample.csv"
)
HEADER = ",".join(f'"{c}"' for c in COLUMNS)


@pytest.fixture(scope="module")
def parsed():
    return TradeRepublicCsvImporter().parse(FIXTURE.read_bytes())


def by_type(parsed, t):
    return [tx for tx in parsed.transactions if tx.raw_type == t]


def row(**values) -> str:
    return ",".join(f'"{values.get(c, "")}"' for c in COLUMNS)


def csv_bytes(*rows: str) -> bytes:
    return ("\n".join([HEADER, *rows]) + "\n").encode()


# --- Erkennung & Format ------------------------------------------------------


def test_detects_tr_export() -> None:
    key, importer = detect_importer(FIXTURE.read_bytes())
    assert key == "tr_csv" and importer.bank is Bank.TRADE_REPUBLIC


def test_detect_with_bom() -> None:
    assert TradeRepublicCsvImporter().detect(b"\xef\xbb\xbf" + FIXTURE.read_bytes())


@pytest.mark.parametrize(
    "data",
    [b"", b"Buchung;Valuta;Betrag\n1;2;3\n", "Datum;Betrag\n".encode("latin-1"), b"\xff\xfe\x00"],
)
def test_unknown_format_is_rejected(data: bytes) -> None:
    with pytest.raises(ImportFormatError):
        detect_importer(data)


def test_missing_required_column_gives_readable_error() -> None:
    data = b'"date","amount"\n"2024-01-01","1.00"\n'
    with pytest.raises(ImportFormatError, match="Fehlende Spalten"):
        TradeRepublicCsvImporter().parse(data)


def test_extra_column_only_warns() -> None:
    data = (HEADER + ',"neu"\n' + row(**_minimal()) + ',"x"\n').encode()
    result = TradeRepublicCsvImporter().parse(data)
    assert len(result.transactions) == 1
    assert any("neu" in w for w in result.warnings)


def test_bad_number_reports_line() -> None:
    data = csv_bytes(row(**_minimal()), row(**_minimal(amount="abc", transaction_id="2")))
    with pytest.raises(ImportFormatError, match="Zeile 3"):
        TradeRepublicCsvImporter().parse(data)


def test_bad_date_reports_line() -> None:
    with pytest.raises(ImportFormatError, match="Datum"):
        TradeRepublicCsvImporter().parse(csv_bytes(row(**_minimal(date="31.01.2024"))))


def test_unknown_type_warns_but_imports() -> None:
    result = TradeRepublicCsvImporter().parse(csv_bytes(row(**_minimal(type="NEW_FANCY"))))
    assert len(result.transactions) == 1
    assert any("NEW_FANCY" in w for w in result.warnings)


def _minimal(**kw) -> dict:
    base = {
        "datetime": "2024-01-31T10:53:45.520082Z",
        "date": "2024-01-31",
        "type": "CARD_TRANSACTION",
        "name": "REWE",
        "amount": "-4.20",
        "currency": "EUR",
        "transaction_id": "1",
    }
    return base | kw


# --- Inhalt der Testdatei ----------------------------------------------------


def test_fixture_row_count_and_all_types_known(parsed) -> None:
    assert len(parsed.transactions) == 164
    types = Counter(tx.raw_type for tx in parsed.transactions)
    assert set(types) == set(TYPE_KINDS)  # alle 16 Typen kommen vor und sind bekannt
    assert parsed.warnings == []
    assert parsed.account.bank is Bank.TRADE_REPUBLIC


def test_unsorted_input_is_fine(parsed) -> None:
    dates = [tx.booked_at for tx in parsed.transactions]
    assert dates != sorted(dates)  # Testdatei ist (wie ein echter Export) unsortiert
    assert all(isinstance(d, datetime) and d.tzinfo is None for d in dates)


def test_amounts_in_cents(parsed) -> None:
    first = parsed.transactions[0]
    assert first.booking_date == date(2024, 1, 31)
    assert first.amount_cents == 109  # "1.090000"
    assert isinstance(first.amount_cents, int)


def test_sell_is_gross_with_fee_and_tax(parsed) -> None:
    sells = by_type(parsed, "SELL")
    s = next(tx for tx in sells if tx.fee_cents)
    assert (s.amount_cents, s.fee_cents, s.tax_cents) == (20150, -100, -2318)
    assert s.symbol == "US0378331005" and s.shares == -1.0
    assert s.counterparty == "Apple"


def test_dividend_has_fx(parsed) -> None:
    d = by_type(parsed, "DIVIDEND")[0]
    assert d.original_currency == "USD"
    assert d.original_amount_cents == 1250 and d.fx_rate == pytest.approx(0.9)


def test_interest_tax_and_counterparty(parsed) -> None:
    i = by_type(parsed, "INTEREST_PAYMENT")[0]
    assert i.amount_cents > 0 and i.tax_cents <= 0
    assert i.counterparty == "Trade Republic"


def test_card_transactions(parsed) -> None:
    cards = by_type(parsed, "CARD_TRANSACTION")
    with_mcc = [tx for tx in cards if tx.mcc_code]
    assert len(with_mcc) >= len(cards) - 2
    assert all(len(tx.mcc_code) == 4 and tx.mcc_code.isdigit() for tx in with_mcc)
    assert sum(1 for tx in cards if tx.amount_cents > 0) >= 1  # Erstattungen bleiben positiv
    assert all(tx.counterparty for tx in cards)


def test_null_suffix_is_removed(parsed) -> None:
    purposes = [tx.purpose or "" for tx in parsed.transactions]
    assert not any(p.endswith("null") for p in purposes)
    assert "REWE MARKT GMBH" in purposes


def test_direct_debit_is_negative_with_creditor(parsed) -> None:
    debits = by_type(parsed, "TRANSFER_DIRECT_DEBIT_INBOUND")
    assert debits and all(tx.amount_cents < 0 for tx in debits)
    # Auch wenn counterparty_name/-iban den Zahler (Kontoinhaber) enthalten: Empfänger zählt
    assert {tx.counterparty for tx in debits} == {"Gegenpartei 1 GmbH"}
    assert {tx.counterparty_iban for tx in debits} == {"DE57500000006564659605"}
    d = debits[0]
    assert TYPE_KINDS[d.raw_type] is TrKind.DIRECT_DEBIT


def test_transfer_counterparty_from_description(parsed) -> None:
    outs = by_type(parsed, "TRANSFER_OUTBOUND")
    assert {tx.counterparty for tx in outs} == {"Max Mustermann"}


def test_multiline_counterparty_is_flattened(parsed) -> None:
    names = {tx.counterparty for tx in parsed.transactions}
    assert "Erika Beispiel, Hans Beispiel, Grete Beispiel" in names


def test_external_ids_unique(parsed) -> None:
    ids = [tx.external_id for tx in parsed.transactions]
    assert all(ids) and len(set(ids)) == len(ids)


# --- Zusammen mit der Pipeline ----------------------------------------------


def test_import_and_reimport(engine) -> None:
    result = TradeRepublicCsvImporter().parse(FIXTURE.read_bytes())
    with Session(engine) as s:
        first = run_import(s, result, Source.CSV, FIXTURE.name)
        assert (first.n_new, first.n_dupes) == (164, 0)
        again = run_import(s, TradeRepublicCsvImporter().parse(FIXTURE.read_bytes()), Source.CSV)
        assert (again.n_new, again.n_dupes) == (0, 164)
        assert s.scalar(select(func.count()).select_from(Transaction)) == 164


def test_buy_without_amount_is_zero_with_warning() -> None:
    """IPO-Zuteilung: BUY ohne Betrag (Geld floss schon über IPO_SUBSCRIPTION)."""
    data = csv_bytes(
        row(**_minimal(type="BUY", amount="", shares="0.55", price="116.76", symbol="US0000000001"))
    )
    result = TradeRepublicCsvImporter().parse(data)
    tx = result.transactions[0]
    assert tx.amount_cents == 0 and tx.shares == 0.55
    assert any("ohne Betrag" in w for w in result.warnings)
