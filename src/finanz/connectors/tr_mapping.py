"""TR-Timeline-Eintrag (+ Details) → NormalizedTransaction.

Die Timeline nutzt andere Typnamen als der CSV-Export. Wir übersetzen auf die CSV-Typen
(`raw_type`), damit Kategorisierung und Auswertung für beide Quellen gleich funktionieren.

Unterschiede zur CSV (siehe PRD Abschnitt 8):
- Timeline-Betrag ist die Kontowirkung (netto). Steuer/Gebühr stehen nur als deutscher Text in
  den Details – wir lesen sie aus und rechnen auf brutto zurück.
- Händlernamen sind bereinigt, MCC-Codes fehlen.
- Saveback ist in der Timeline EIN Eintrag (−X = Kauf des Wertpapiers), in der CSV ZWEI Zeilen
  (Gutschrift +X und Kauf −X). Wir erzeugen ebenfalls beide Buchungen (event_to_transactions).
"""

import re
from dataclasses import replace
from datetime import date
from typing import Any
from zoneinfo import ZoneInfo

from finanz.connectors.tr_timeline import TimelineEvent, parse_ts
from finanz.importing.base import NormalizedTransaction

BERLIN = ZoneInfo("Europe/Berlin")
_TRADE = "__TRADE__"  # BUY oder SELL je nach Vorzeichen
_SAVEBACK = "__SAVEBACK__"  # Gutschrift + Kauf
SAVEBACK_SUFFIX = ":saveback"  # api_id der Gutschrift = <Timeline-ID>:saveback

TIMELINE_TYPES: dict[str, str] = {
    # Karte
    "CARD_TRANSACTION": "CARD_TRANSACTION",
    "CARD_SUCCESSFUL_TRANSACTION": "CARD_TRANSACTION",
    "CARD_REFUND": "CARD_TRANSACTION",
    "CARD_TR_REFUND": "CARD_TRANSACTION",
    "CARD_SUCCESSFUL_ATM_WITHDRAWAL": "CARD_TRANSACTION",
    "CARD_ORDER_BILLED": "CARD_TRANSACTION",
    # Überweisungen / Lastschriften
    "BANK_TRANSACTION_INCOMING": "TRANSFER_INBOUND",
    "INCOMING_TRANSFER": "TRANSFER_INBOUND",
    "INCOMING_TRANSFER_DELEGATION": "TRANSFER_INBOUND",
    "ACCOUNT_TRANSFER_INCOMING": "TRANSFER_INBOUND",
    "PAYMENT_INBOUND": "CUSTOMER_INBOUND",
    "PAYMENT_INBOUND_SEPA_DIRECT_DEBIT": "CUSTOMER_INBOUND",
    "PAYMENT_INBOUND_APPLE_PAY": "CUSTOMER_INBOUND",
    "PAYMENT_INBOUND_GOOGLE_PAY": "CUSTOMER_INBOUND",
    "PAYMENT_INBOUND_CREDIT_CARD": "CUSTOMER_INBOUND",
    "BANK_TRANSACTION_OUTGOING": "TRANSFER_OUTBOUND",
    "BANK_TRANSACTION_OUTGOING_SCHEDULED": "TRANSFER_OUTBOUND",  # Dauerauftrag/terminiert
    "OUTGOING_TRANSFER": "TRANSFER_OUTBOUND",
    "OUTGOING_TRANSFER_DELEGATION": "TRANSFER_OUTBOUND",
    "PAYMENT_OUTBOUND": "CUSTOMER_OUTBOUND_REQUEST",
    "BANK_TRANSACTION_OUTGOING_DIRECT_DEBIT": "TRANSFER_DIRECT_DEBIT_INBOUND",
    # Erträge
    "INTEREST_PAYOUT": "INTEREST_PAYMENT",
    "INTEREST_PAYOUT_CREATED": "INTEREST_PAYMENT",
    "CREDIT": "DIVIDEND",
    "SSP_CORPORATE_ACTION_CASH": "DIVIDEND",
    "SSP_CORPORATE_ACTION_INVOICE_CASH": "DIVIDEND",
    "SAVEBACK_AGGREGATE": _SAVEBACK,
    "BENEFITS_SAVEBACK_EXECUTION": _SAVEBACK,
    "TAX_REFUND": "TAX_OPTIMIZATION",
    "TAX_CORRECTION": "TAX_OPTIMIZATION",
    "SSP_TAX_CORRECTION": "TAX_OPTIMIZATION",
    # Wertpapiere
    "TRADING_SAVINGSPLAN_EXECUTED": "BUY",
    "SAVINGS_PLAN_EXECUTED": "BUY",
    "SAVINGS_PLAN_INVOICE_CREATED": "BUY",
    "BENEFITS_SPARE_CHANGE_EXECUTION": "BUY",
    "SPARE_CHANGE_AGGREGATE": "BUY",
    "IPO_TRADE_EXECUTED": "BUY",
    "TRADING_TRADE_EXECUTED": _TRADE,
    "ORDER_EXECUTED": _TRADE,
    "TRADE_INVOICE": _TRADE,
    "TRADE_CORRECTED": _TRADE,
}

# Ohne Kontowirkung oder rein informativ
IGNORED_TYPES = {"CARD_VERIFICATION", "CARD_FAILED_TRANSACTION", "CARD_FAILED_VERIFICATION"}

_MONEY = re.compile(r"-?\d{1,3}(?:\.\d{3})*(?:,\d+)?|-?\d+(?:,\d+)?")
_ISIN = re.compile(r"\b([A-Z]{2}[A-Z0-9]{9}\d)\b")


def parse_de_number(text: str | None) -> float | None:
    """'1.234,56 €' → 1234.56; '0,59545 × 83,97 €' → 0.59545 (erste Zahl)."""
    if not text:
        return None
    m = _MONEY.search(text.replace(" ", " "))
    if not m:
        return None
    return float(m.group(0).replace(".", "").replace(",", "."))


def _cents(value: float | None) -> int:
    return round(value * 100) if value is not None else 0


def detail_rows(detail: dict[str, Any] | None) -> dict[str, str]:
    """Alle Tabellenzeilen der Details als {Titel: Text} (erste Fundstelle gewinnt)."""
    out: dict[str, str] = {}
    for section in (detail or {}).get("sections", []):
        if section.get("type") != "table" or not isinstance(section.get("data"), list):
            continue
        for row in section["data"]:
            title, d = row.get("title"), row.get("detail") or {}
            if title and isinstance(d, dict) and "text" in d and title not in out:
                out[title] = str(d["text"])
    return out


def booking_date(ts: str) -> date:
    return parse_ts(ts).replace(tzinfo=ZoneInfo("UTC")).astimezone(BERLIN).date()


def event_to_transaction(ev: TimelineEvent) -> tuple[NormalizedTransaction | None, str | None]:
    """(Transaktion, Warnung). Transaktion ist None für Einträge ohne Kontowirkung."""
    item = ev.item
    event_type = (item.get("eventType") or "").upper()
    amount = item.get("amount") or {}
    value = amount.get("value")
    if event_type in IGNORED_TYPES or item.get("status") != "EXECUTED" or not value:
        return None, None

    raw_type = TIMELINE_TYPES.get(event_type)
    warning = None
    if raw_type is None:
        raw_type = event_type
        warning = f"Unbekannter Timeline-Typ '{event_type}' – als 'Sonstiges' übernommen"
    elif raw_type == _TRADE:
        raw_type = "BUY" if value < 0 else "SELL"

    rows = detail_rows(ev.detail)
    net = _cents(value)
    if raw_type == _SAVEBACK:
        raw_type, net = "BUY", -abs(net)  # Kauf-Teil; Gutschrift siehe event_to_transactions
    tax = -abs(_cents(parse_de_number(rows.get("Steuern") or rows.get("Steuer"))))
    fee = -abs(_cents(parse_de_number(rows.get("Gebühr"))))
    gross = net - fee - tax

    title = (item.get("title") or "").strip()
    iban = (rows.get("IBAN") or "").replace(" ", "") or None
    if raw_type == "CARD_TRANSACTION":
        counterparty = rows.get("Händler") or title
    elif raw_type in ("INTEREST_PAYMENT", "TAX_OPTIMIZATION"):
        counterparty = "Trade Republic"
    elif raw_type in ("BUY", "SELL", "DIVIDEND"):
        counterparty = rows.get("Asset") or title
    else:
        counterparty = rows.get("Absender") or rows.get("Empfänger") or title

    shares = parse_de_number(rows.get("Transaktion")) if raw_type in ("BUY", "SELL") else None
    if shares is not None and raw_type == "SELL":
        shares = -abs(shares)
    icon = item.get("icon") or ""
    isin = _ISIN.search(icon) if isinstance(icon, str) else None

    tx = NormalizedTransaction(
        booking_date=booking_date(item["timestamp"]),
        booked_at=parse_ts(item["timestamp"]),
        amount_cents=gross,
        fee_cents=fee,
        tax_cents=tax,
        currency=amount.get("currency") or "EUR",
        counterparty=counterparty or None,
        counterparty_iban=iban,
        purpose=item.get("subtitle") or None,
        raw_type=raw_type,
        api_id=ev.id,
        symbol=isin.group(1) if isin else None,
        shares=shares,
        raw={"eventType": event_type, "item": item},
    )
    return tx, warning


def saveback_credit(buy: NormalizedTransaction) -> NormalizedTransaction:
    """Gutschrift, die zu einem Saveback-Kauf gehört (gleicher Betrag, positiv)."""
    return replace(
        buy,
        amount_cents=-buy.amount_cents,
        fee_cents=0,
        tax_cents=0,
        raw_type="BENEFITS_SAVEBACK",
        counterparty="Trade Republic",
        api_id=f"{buy.api_id}{SAVEBACK_SUFFIX}",
        shares=None,
    )


def event_to_transactions(ev: TimelineEvent) -> tuple[list[NormalizedTransaction], str | None]:
    """Wie event_to_transaction, liefert aber für Saveback Gutschrift + Kauf."""
    tx, warning = event_to_transaction(ev)
    if tx is None:
        return [], warning
    if TIMELINE_TYPES.get((ev.item.get("eventType") or "").upper()) == _SAVEBACK:
        return [saveback_credit(tx), tx], warning
    return [tx], warning
