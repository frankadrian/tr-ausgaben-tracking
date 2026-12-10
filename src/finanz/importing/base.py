"""Bankunabhängige Schnittstellen für Datei-Importer und Live-Connectoren.

Jede Bank liefert `NormalizedTransaction`s; alles Weitere (Konto zuordnen, Duplikate
erkennen, speichern, kategorisieren) erledigt `finanz.importing.pipeline`.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol

from finanz.models import AccountType, Bank


@dataclass(frozen=True)
class NormalizedTransaction:
    booking_date: date
    amount_cents: int  # brutto, vorzeichenbehaftet
    fee_cents: int = 0
    tax_cents: int = 0
    currency: str = "EUR"
    counterparty: str | None = None
    counterparty_iban: str | None = None
    purpose: str | None = None
    raw_type: str | None = None
    external_id: str | None = None  # stabile ID aus einem Datei-Export, falls vorhanden
    api_id: str | None = None  # stabile ID aus einem Live-Abruf, falls vorhanden
    booked_at: datetime | None = None
    value_date: date | None = None
    mcc_code: str | None = None
    symbol: str | None = None
    shares: float | None = None
    original_amount_cents: int | None = None
    original_currency: str | None = None
    fx_rate: float | None = None
    raw: dict[str, Any] | None = None


@dataclass(frozen=True)
class AccountHint:
    """Was die Quelle über das Konto weiß. Dient zum Finden/Anlegen des Kontos."""

    bank: Bank
    name: str
    iban: str | None = None
    type: AccountType = AccountType.GIRO
    currency: str = "EUR"


@dataclass
class ParseResult:
    account: AccountHint
    transactions: list[NormalizedTransaction]
    warnings: list[str] = field(default_factory=list)


class ImportFormatError(ValueError):
    """Datei hat ein unbekanntes oder fehlerhaftes Format. Meldung ist für Nutzer gedacht."""


class Importer(Protocol):
    """Liest eine exportierte Datei (z. B. CSV) einer Bank."""

    bank: Bank
    label: str

    def detect(self, data: bytes) -> bool:
        """True, wenn die Datei (vermutlich) dieses Format hat."""
        ...

    def parse(self, data: bytes) -> ParseResult:
        """Wirft ImportFormatError bei ungültigen Dateien."""
        ...


class Connector(Protocol):
    """Holt Umsätze direkt von der Bank (z. B. pytr, FinTS)."""

    bank: Bank
    label: str

    def fetch(self, since: date | None) -> ParseResult: ...
