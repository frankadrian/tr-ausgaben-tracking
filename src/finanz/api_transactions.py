"""HTTP-Endpunkte für die Buchungsliste: Filtern, Suchen, serverseitig paginiert, CSV-Export."""

import csv
import io
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from finanz.models import Account, Bank, Category, CategorySource, Transaction

router = APIRouter(prefix="/api", tags=["buchungen"])

MAX_PAGE_SIZE = 200


def get_db(request: Request):
    with Session(request.app.state.engine) as session:
        yield session


DbDep = Annotated[Session, Depends(get_db)]

NET = Transaction.amount_cents + Transaction.fee_cents + Transaction.tax_cents


class Sort(StrEnum):
    DATE_DESC = "date_desc"
    DATE_ASC = "date_asc"
    AMOUNT_ASC = "amount_asc"  # größte Ausgaben zuerst
    AMOUNT_DESC = "amount_desc"


class Direction(StrEnum):
    IN = "in"
    OUT = "out"


class AccountOut(BaseModel):
    id: int
    name: str
    bank: Bank
    n_transactions: int


class TxOut(BaseModel):
    id: int
    booking_date: date
    account_id: int
    account: str
    counterparty: str | None
    purpose: str | None
    raw_type: str | None
    amount_cents: int
    fee_cents: int
    tax_cents: int
    net_cents: int
    currency: str
    category_id: int | None
    category_source: CategorySource
    mcc_code: str | None
    symbol: str | None
    shares: float | None
    note: str | None


class TxPage(BaseModel):
    total: int
    page: int
    page_size: int
    sum_cents: int
    sum_in_cents: int
    sum_out_cents: int
    items: list[TxOut]


@router.get("/accounts")
def accounts(db: DbDep) -> list[AccountOut]:
    rows = db.execute(
        select(Account, func.count(Transaction.id))
        .outerjoin(Transaction, Transaction.account_id == Account.id)
        .group_by(Account.id)
        .order_by(Account.name)
    ).all()
    return [AccountOut(id=a.id, name=a.name, bank=a.bank, n_transactions=n) for a, n in rows]


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@dataclass
class TxFilter:
    """Filter der Buchungsliste – gemeinsam für Liste und CSV-Export."""

    date_from: date | None = None
    date_to: date | None = None
    account_id: int | None = None
    category: Annotated[
        str | None, Query(description="Kategorie-ID (inkl. Unterkategorien) oder 'none'")
    ] = None
    min_cents: int | None = None
    max_cents: int | None = None
    direction: Direction | None = None
    q: Annotated[str | None, Query(max_length=200)] = None
    sort: Sort = Sort.DATE_DESC

    def conditions(self) -> list:
        """Kontowirkung (`net_cents`) ist Grundlage für Betragsfilter und Summen."""
        conds = []
        if self.date_from:
            conds.append(Transaction.booking_date >= self.date_from)
        if self.date_to:
            conds.append(Transaction.booking_date <= self.date_to)
        if self.account_id is not None:
            conds.append(Transaction.account_id == self.account_id)
        if self.category == "none":
            conds.append(Transaction.category_id.is_(None))
        elif self.category:
            try:
                cat_id = int(self.category)
            except ValueError as e:
                raise HTTPException(422, "category muss eine Zahl oder 'none' sein") from e
            children = select(Category.id).where(Category.parent_id == cat_id)
            conds.append(
                or_(Transaction.category_id == cat_id, Transaction.category_id.in_(children))
            )
        if self.min_cents is not None:
            conds.append(NET >= self.min_cents)
        if self.max_cents is not None:
            conds.append(NET <= self.max_cents)
        if self.direction == Direction.IN:
            conds.append(NET > 0)
        elif self.direction == Direction.OUT:
            conds.append(NET < 0)
        for word in (self.q or "").split():
            pattern = f"%{_escape_like(word.casefold())}%"
            conds.append(
                or_(
                    func.fold(Transaction.counterparty).like(pattern, escape="\\"),
                    func.fold(Transaction.purpose).like(pattern, escape="\\"),
                    func.fold(Transaction.note).like(pattern, escape="\\"),
                    func.fold(Transaction.symbol).like(pattern, escape="\\"),
                )
            )
        return conds

    def order(self) -> tuple:
        return {
            Sort.DATE_DESC: (Transaction.booking_date.desc(), Transaction.id.desc()),
            Sort.DATE_ASC: (Transaction.booking_date, Transaction.id),
            Sort.AMOUNT_ASC: (NET, Transaction.id),
            Sort.AMOUNT_DESC: (NET.desc(), Transaction.id),
        }[self.sort]


FilterDep = Annotated[TxFilter, Depends()]


@router.get("/transactions")
def transactions(
    db: DbDep,
    f: FilterDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> TxPage:
    conds = f.conditions()

    total, sum_all, sum_in, sum_out = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(NET), 0),
            func.coalesce(func.sum(case((NET > 0, NET), else_=0)), 0),
            func.coalesce(func.sum(case((NET < 0, NET), else_=0)), 0),
        )
        .select_from(Transaction)
        .where(*conds)
    ).one()

    order = f.order()
    rows = db.execute(
        select(Transaction, Account.name)
        .join(Account, Account.id == Transaction.account_id)
        .where(*conds)
        .order_by(*order)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()

    return TxPage(
        total=total,
        page=page,
        page_size=page_size,
        sum_cents=sum_all,
        sum_in_cents=sum_in,
        sum_out_cents=sum_out,
        items=[
            TxOut(
                id=t.id,
                booking_date=t.booking_date,
                account_id=t.account_id,
                account=name,
                counterparty=t.counterparty,
                purpose=t.purpose,
                raw_type=t.raw_type,
                amount_cents=t.amount_cents,
                fee_cents=t.fee_cents,
                tax_cents=t.tax_cents,
                net_cents=t.net_cents,
                currency=t.currency,
                category_id=t.category_id,
                category_source=t.category_source,
                mcc_code=t.mcc_code,
                symbol=t.symbol,
                shares=t.shares,
                note=t.note,
            )
            for t, name in rows
        ],
    )


# --- CSV-Export ------------------------------------------------------------------------

CSV_COLUMNS = [
    "Datum",
    "Konto",
    "Gegenpartei",
    "Verwendungszweck",
    "Typ",
    "Betrag",
    "Gebühr",
    "Steuer",
    "Kontowirkung",
    "Währung",
    "Kategorie",
    "Notiz",
    "ISIN",
    "Stück",
]
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _text(value: str | None) -> str:
    """Text so ausgeben, dass Excel/Numbers ihn nie als Formel ausführt."""
    v = (value or "").replace("\r\n", " ").replace("\n", " ")
    return f"'{v}" if v.startswith(_FORMULA_START) else v


def _euro(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100},{abs(cents) % 100:02d}"


def _category_names(db: Session) -> dict[int, str]:
    cats = {c.id: c for c in db.scalars(select(Category))}
    return {
        c.id: f"{cats[c.parent_id].name} / {c.name}" if c.parent_id in cats else c.name
        for c in cats.values()
    }


@router.get("/transactions/export.csv")
def export_csv(db: DbDep, f: FilterDep) -> Response:
    """Alle Buchungen zum Filter als CSV (Excel-tauglich: Semikolon, Dezimalkomma, UTF-8-BOM)."""
    names = _category_names(db)
    rows = db.execute(
        select(Transaction, Account.name)
        .join(Account, Account.id == Transaction.account_id)
        .where(*f.conditions())
        .order_by(*f.order())
    ).all()

    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(CSV_COLUMNS)
    for t, account in rows:
        w.writerow(
            [
                t.booking_date.isoformat(),
                _text(account),
                _text(t.counterparty),
                _text(t.purpose),
                _text(t.raw_type),
                _euro(t.amount_cents),
                _euro(t.fee_cents),
                _euro(t.tax_cents),
                _euro(t.net_cents),
                t.currency,
                _text(names.get(t.category_id, "")) if t.category_id else "",
                _text(t.note),
                _text(t.symbol),
                f"{t.shares:g}".replace(".", ",") if t.shares is not None else "",
            ]
        )
    span = "_".join(d.isoformat() for d in (f.date_from, f.date_to) if d) or "alle"
    return Response(
        content="﻿" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="buchungen_{span}.csv"'},
    )
