"""Datenmodell (PRD Abschnitt 5). Beträge immer als Integer in Cent."""

from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


class Bank(StrEnum):
    TRADE_REPUBLIC = "tr"
    ING = "ing"
    DKB = "dkb"


class AccountType(StrEnum):
    GIRO = "giro"
    DEPOT = "depot"
    KARTE = "karte"


class CategoryKind(StrEnum):
    EXPENSE = "expense"
    INCOME = "income"
    TRANSFER = "transfer"
    INVESTMENT = "investment"


class Source(StrEnum):
    CSV = "csv"
    API = "api"


class CategorySource(StrEnum):
    """Woher die Kategorie einer Transaktion stammt. MANUAL wird nie automatisch überschrieben."""

    NONE = "none"
    TYPE = "type"
    RULE = "rule"
    MCC = "mcc"
    MANUAL = "manual"


class RuleField(StrEnum):
    COUNTERPARTY = "counterparty"
    PURPOSE = "purpose"
    ANY_TEXT = "any_text"
    RAW_TYPE = "raw_type"
    MCC = "mcc"
    AMOUNT = "amount"


class RuleOperator(StrEnum):
    CONTAINS = "contains"
    EQUALS = "equals"
    REGEX = "regex"
    AMOUNT_RANGE = "amount_range"


def _enum(e: type[StrEnum]) -> Enum:
    return Enum(e, values_callable=lambda x: [m.value for m in x], native_enum=False, length=20)


class Account(Base):
    __tablename__ = "account"

    id: Mapped[int] = mapped_column(primary_key=True)
    bank: Mapped[Bank] = mapped_column(_enum(Bank))
    name: Mapped[str] = mapped_column(String(200))
    iban: Mapped[str | None] = mapped_column(String(34), unique=True)
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    type: Mapped[AccountType] = mapped_column(_enum(AccountType), default=AccountType.GIRO)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    transactions: Mapped[list["Transaction"]] = relationship(back_populates="account")


class Category(Base):
    __tablename__ = "category"
    __table_args__ = (UniqueConstraint("parent_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("category.id", ondelete="CASCADE"))
    kind: Mapped[CategoryKind] = mapped_column(_enum(CategoryKind))
    color: Mapped[str | None] = mapped_column(String(7))
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)

    parent: Mapped["Category | None"] = relationship(remote_side=[id], back_populates="children")
    children: Mapped[list["Category"]] = relationship(back_populates="parent")


class Transaction(Base):
    __tablename__ = "transaction"
    __table_args__ = (
        UniqueConstraint("account_id", "import_hash"),
        UniqueConstraint("account_id", "external_id"),
        UniqueConstraint("account_id", "api_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("account.id", ondelete="CASCADE"), index=True
    )
    booking_date: Mapped[date] = mapped_column(Date, index=True)
    value_date: Mapped[date | None] = mapped_column(Date)
    booked_at: Mapped[datetime | None] = mapped_column(DateTime)

    # Bruttobetrag; Kontowirkung = amount + fee + tax (alles vorzeichenbehaftet, Cent)
    amount_cents: Mapped[int] = mapped_column(Integer)
    fee_cents: Mapped[int] = mapped_column(Integer, default=0)
    tax_cents: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    original_amount_cents: Mapped[int | None] = mapped_column(Integer)
    original_currency: Mapped[str | None] = mapped_column(String(3))
    fx_rate: Mapped[float | None] = mapped_column(Numeric(18, 8, asdecimal=False))

    counterparty: Mapped[str | None] = mapped_column(String(300), index=True)
    counterparty_iban: Mapped[str | None] = mapped_column(String(34))
    purpose: Mapped[str | None] = mapped_column(Text)
    raw_type: Mapped[str | None] = mapped_column(String(50))
    mcc_code: Mapped[str | None] = mapped_column(String(4))
    symbol: Mapped[str | None] = mapped_column(String(20))  # ISIN bei Wertpapieren
    shares: Mapped[float | None] = mapped_column(Numeric(24, 10, asdecimal=False))

    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("category.id", ondelete="SET NULL"), index=True
    )
    category_source: Mapped[CategorySource] = mapped_column(
        _enum(CategorySource), default=CategorySource.NONE
    )
    note: Mapped[str | None] = mapped_column(Text)

    source: Mapped[Source] = mapped_column(_enum(Source))
    external_id: Mapped[str | None] = mapped_column(String(100))  # ID aus Datei-Export
    api_id: Mapped[str | None] = mapped_column(String(100))  # ID aus Live-Abruf (z. B. TR-Timeline)
    import_hash: Mapped[str] = mapped_column(String(64))
    import_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("import_run.id", ondelete="SET NULL")
    )
    raw_json: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    account: Mapped[Account] = relationship(back_populates="transactions")
    category: Mapped[Category | None] = relationship()

    @property
    def net_cents(self) -> int:
        return self.amount_cents + self.fee_cents + self.tax_cents


class Rule(Base):
    __tablename__ = "rule"

    id: Mapped[int] = mapped_column(primary_key=True)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    field: Mapped[RuleField] = mapped_column(_enum(RuleField))
    operator: Mapped[RuleOperator] = mapped_column(_enum(RuleOperator))
    value: Mapped[str] = mapped_column(String(500))
    category_id: Mapped[int] = mapped_column(ForeignKey("category.id", ondelete="CASCADE"))
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Optionale Zusatzbedingung auf die Kontowirkung (Cent, vorzeichenbehaftet, inklusive)
    amount_min_cents: Mapped[int | None] = mapped_column(Integer)
    amount_max_cents: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())

    category: Mapped[Category] = relationship()


class Setting(Base):
    """Einfache Schlüssel/Wert-Einstellungen (z. B. eigene IBANs für Umbuchungen)."""

    __tablename__ = "setting"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict | list | str | None] = mapped_column(JSON)


class Budget(Base):
    """Monatsbudget für eine Hauptkategorie (Ausgaben inkl. Unterkategorien)."""

    __tablename__ = "budget"

    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(
        ForeignKey("category.id", ondelete="CASCADE"), unique=True
    )
    monthly_cents: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())

    category: Mapped[Category] = relationship()


class ImportRun(Base):
    __tablename__ = "import_run"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("account.id", ondelete="CASCADE"))
    source: Mapped[Source] = mapped_column(_enum(Source))
    filename: Mapped[str | None] = mapped_column(String(300))
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    n_new: Mapped[int] = mapped_column(Integer, default=0)
    n_dupes: Mapped[int] = mapped_column(Integer, default=0)
    n_merged: Mapped[int] = mapped_column(Integer, default=0)  # davon mit anderer Quelle ergänzt
    warnings: Mapped[list | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
