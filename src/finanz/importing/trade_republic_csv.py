"""Importer für den Transaktionsexport der Trade-Republic-App (CSV).

Format siehe PRD Abschnitt 8. Kurz: UTF-8, Komma, alles gequotet, 23 Spalten, Beträge brutto
mit Dezimalpunkt, `fee`/`tax` separat, Zeilen nicht chronologisch sortiert.
"""

import csv
import io
import re
from collections import Counter
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum

from finanz.importing.base import (
    AccountHint,
    ImportFormatError,
    NormalizedTransaction,
    ParseResult,
)
from finanz.models import AccountType, Bank

COLUMNS = [
    "datetime", "date", "account_type", "category", "type", "asset_class", "name", "symbol",
    "shares", "price", "amount", "fee", "tax", "currency", "original_amount",
    "original_currency", "fx_rate", "description", "transaction_id", "counterparty_name",
    "counterparty_iban", "payment_reference", "mcc_code",
]  # fmt: skip
REQUIRED = {"datetime", "date", "type", "amount", "currency", "transaction_id"}


class TrKind(StrEnum):
    """Grobe Bedeutung eines TR-Buchungstyps (Grundlage für die Kategorisierung in S-08)."""

    CARD = "card"  # Kartenzahlung (positiv = Erstattung)
    DIRECT_DEBIT = "direct_debit"  # SEPA-Lastschrift (Ausgabe)
    TRANSFER_IN = "transfer_in"
    TRANSFER_OUT = "transfer_out"
    INTEREST = "interest"
    DIVIDEND = "dividend"
    SAVEBACK = "saveback"
    TAX = "tax"
    TRADE = "trade"  # Kauf/Verkauf/Sparplan/IPO


TYPE_KINDS: dict[str, TrKind] = {
    "CARD_TRANSACTION": TrKind.CARD,
    "CARD_TRANSACTION_INTERNATIONAL": TrKind.CARD,
    "TRANSFER_DIRECT_DEBIT_INBOUND": TrKind.DIRECT_DEBIT,  # trotz "INBOUND" eine Lastschrift
    "TRANSFER_INBOUND": TrKind.TRANSFER_IN,
    "TRANSFER_INSTANT_INBOUND": TrKind.TRANSFER_IN,
    "CUSTOMER_INBOUND": TrKind.TRANSFER_IN,
    "TRANSFER_OUTBOUND": TrKind.TRANSFER_OUT,
    "TRANSFER_INSTANT_OUTBOUND": TrKind.TRANSFER_OUT,
    "CUSTOMER_OUTBOUND_REQUEST": TrKind.TRANSFER_OUT,
    "INTEREST_PAYMENT": TrKind.INTEREST,
    "DIVIDEND": TrKind.DIVIDEND,
    "BENEFITS_SAVEBACK": TrKind.SAVEBACK,
    "TAX_OPTIMIZATION": TrKind.TAX,
    "BUY": TrKind.TRADE,
    "SELL": TrKind.TRADE,
    "IPO_SUBSCRIPTION": TrKind.TRADE,
}

_IBAN_IN_PARENS = re.compile(r"\s*\(([A-Z]{2}\d{2}[A-Z0-9]{11,30})\)\s*$")
_DEBIT_RE = re.compile(r"^Sepa Direct Debit transfer to (?P<who>.+?)\s*(\([A-Z0-9]+\))?$")
_TRANSFER_RE = re.compile(r"^(?:Incoming transfer from|Outgoing transfer for) (?P<who>.+)$")
_CENT = Decimal("0.01")


def _cents(value: str, field: str, line: int) -> int | None:
    value = value.strip()
    if not value:
        return None
    try:
        return int((Decimal(value) / _CENT).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except InvalidOperation as e:
        raise ImportFormatError(f"Zeile {line}: '{field}' ist keine Zahl ({value!r})") from e


def _float(value: str, field: str, line: int) -> float | None:
    value = value.strip()
    if not value:
        return None
    try:
        return float(value)
    except ValueError as e:
        raise ImportFormatError(f"Zeile {line}: '{field}' ist keine Zahl ({value!r})") from e


def _clean_description(text: str) -> str:
    """TR hängt bei manchen Kartenzahlungen ein 'null' an (Export-Bug)."""
    text = text.strip()
    if text.endswith("null") and len(text) > 4 and not text[-5].isspace():
        text = text[:-4]
    return text


def _clean_name(text: str) -> str:
    return " ".join(text.split())  # Zeilenumbrüche/Mehrfachleerzeichen glätten


def _counterparty(row: dict[str, str], kind: TrKind | None, purpose: str) -> tuple[str, str]:
    """(Gegenpartei, IBAN) je nach Buchungstyp."""
    name = _clean_name(row.get("counterparty_name") or "")
    iban = (row.get("counterparty_iban") or "").strip()
    m = _IBAN_IN_PARENS.search(purpose)
    if kind is TrKind.DIRECT_DEBIT:
        # Bei Lastschriften stehen in counterparty_name/-iban teils die Daten des Zahlers
        # (also des Kontoinhabers). Der Empfänger steht verlässlich in der Beschreibung.
        d = _DEBIT_RE.match(purpose)
        who = d.group("who").strip() if d else (name or purpose)
        return who, (m.group(1) if m else iban)
    if m and not iban:
        iban = m.group(1)
    if kind is TrKind.CARD:
        return _clean_name(row.get("name") or "") or purpose, iban
    if kind in (TrKind.TRANSFER_IN, TrKind.TRANSFER_OUT) and not name:
        m = _TRANSFER_RE.match(_IBAN_IN_PARENS.sub("", purpose))
        return (m.group("who").strip() if m else _clean_name(row.get("name") or "")), iban
    if kind in (TrKind.INTEREST, TrKind.TAX) or (kind is TrKind.SAVEBACK and not row.get("name")):
        return "Trade Republic", iban
    return name or _clean_name(row.get("name") or ""), iban


class TradeRepublicCsvImporter:
    bank = Bank.TRADE_REPUBLIC
    label = "Trade Republic – Transaktionsexport (CSV)"

    @staticmethod
    def _decode(data: bytes) -> str:
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError as e:
            raise ImportFormatError("Datei ist nicht UTF-8-kodiert – ist das ein TR-Export?") from e

    def detect(self, data: bytes) -> bool:
        try:
            first = self._decode(data[:4096]).splitlines()[0]
        except (ImportFormatError, IndexError):
            return False
        header = next(csv.reader([first]), [])
        return REQUIRED <= set(header) and {"transaction_id", "mcc_code"} <= set(header)

    def parse(self, data: bytes) -> ParseResult:
        text = self._decode(data)
        reader = csv.DictReader(io.StringIO(text, newline=""))
        header = reader.fieldnames or []
        missing = [c for c in COLUMNS if c not in header]
        if not header or REQUIRED - set(header):
            raise ImportFormatError(
                "Kein Trade-Republic-Export erkannt. Fehlende Spalten: " + ", ".join(missing)
            )
        warnings: list[str] = []
        if missing:
            warnings.append("Fehlende (optionale) Spalten: " + ", ".join(missing))
        extra = [c for c in header if c not in COLUMNS]
        if extra:
            warnings.append("Unbekannte Spalten werden ignoriert: " + ", ".join(extra))

        txs: list[NormalizedTransaction] = []
        unknown_types: Counter[str] = Counter()
        no_amount: Counter[str] = Counter()
        for row in reader:
            line = reader.line_num
            row = {k: (v or "") for k, v in row.items() if k is not None}
            raw_type = row["type"].strip()
            kind = TYPE_KINDS.get(raw_type)
            if kind is None:
                unknown_types[raw_type or "(leer)"] += 1

            try:
                booking_date = date.fromisoformat(row["date"].strip())
                booked_at = (
                    datetime.fromisoformat(row["datetime"].strip())
                    .astimezone(UTC)
                    .replace(tzinfo=None)
                    if row["datetime"].strip()
                    else None
                )
            except ValueError as e:
                raise ImportFormatError(f"Zeile {line}: ungültiges Datum ({e})") from e

            amount = _cents(row["amount"], "amount", line)
            if amount is None:
                # Kommt z. B. bei IPO-Zuteilungen vor (BUY ohne Betrag): Das Geld ist schon
                # über IPO_SUBSCRIPTION geflossen → keine eigene Kontowirkung.
                amount = 0
                no_amount[raw_type or "(leer)"] += 1
            purpose = _clean_description(row.get("description", ""))
            counterparty, iban = _counterparty(row, kind, purpose)

            txs.append(
                NormalizedTransaction(
                    booking_date=booking_date,
                    booked_at=booked_at,
                    amount_cents=amount,
                    fee_cents=_cents(row.get("fee", ""), "fee", line) or 0,
                    tax_cents=_cents(row.get("tax", ""), "tax", line) or 0,
                    currency=row["currency"].strip() or "EUR",
                    original_amount_cents=_cents(
                        row.get("original_amount", ""), "original_amount", line
                    ),
                    original_currency=row.get("original_currency", "").strip() or None,
                    fx_rate=_float(row.get("fx_rate", ""), "fx_rate", line),
                    counterparty=counterparty or None,
                    counterparty_iban=iban or None,
                    purpose=purpose or None,
                    raw_type=raw_type or None,
                    external_id=row["transaction_id"].strip() or None,
                    mcc_code=row.get("mcc_code", "").strip() or None,
                    symbol=row.get("symbol", "").strip() or None,
                    shares=_float(row.get("shares", ""), "shares", line),
                    raw=row,
                )
            )

        for t, n in sorted(unknown_types.items()):
            warnings.append(f"Unbekannter Buchungstyp '{t}' ({n}×) – als 'Sonstiges' übernommen")
        for t, n in sorted(no_amount.items()):
            warnings.append(
                f"{n}× '{t}' ohne Betrag (z. B. IPO-Zuteilung) – mit 0 € Kontowirkung übernommen"
            )
        if not txs:
            warnings.append("Die Datei enthält keine Buchungen.")
        return ParseResult(
            account=AccountHint(
                bank=Bank.TRADE_REPUBLIC, name="Trade Republic", type=AccountType.GIRO
            ),
            transactions=txs,
            warnings=warnings,
        )
