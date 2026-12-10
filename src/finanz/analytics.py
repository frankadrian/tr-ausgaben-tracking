"""Auswertungen: Einnahmen, Ausgaben, Sparquote, Kategorien, Händler, Monatsverlauf.

Begriffe (alles auf Basis der Kontowirkung = Betrag + Gebühr + Steuer):
- Ausgaben: Buchungen in Ausgabe-Kategorien, netto (Erstattungen mindern die Ausgaben),
  plus negative Buchungen ohne Kategorie.
- Einnahmen: Buchungen in Einkommens-Kategorien, netto, plus positive ohne Kategorie.
- Umbuchungen und Investments zählen weder als Einnahme noch als Ausgabe.
- Sparquote = (Einnahmen − Ausgaben) / Einnahmen.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from finanz.models import Category, CategoryKind, Transaction

NET = Transaction.amount_cents + Transaction.fee_cents + Transaction.tax_cents
NONE_KEY = 0  # Schlüssel für „ohne Kategorie“


@dataclass
class CatInfo:
    id: int
    name: str
    kind: CategoryKind
    parent_id: int  # Hauptkategorie (bei Hauptkategorien = id)
    parent_name: str
    color: str | None


def category_info(db: Session) -> dict[int, CatInfo]:
    cats = {c.id: c for c in db.scalars(select(Category))}
    out = {}
    for c in cats.values():
        top = cats[c.parent_id] if c.parent_id in cats else c
        out[c.id] = CatInfo(c.id, c.name, c.kind, top.id, top.name, top.color)
    return out


@dataclass
class Totals:
    income_cents: int = 0
    expense_cents: int = 0  # positiv = ausgegeben
    transfer_cents: int = 0  # Saldo Umbuchungen
    investment_cents: int = 0  # Saldo Investments (negativ = investiert)
    uncategorized_count: int = 0
    uncategorized_in_cents: int = 0
    uncategorized_out_cents: int = 0
    by_category: dict[int, int] = field(default_factory=lambda: defaultdict(int))  # Ausgaben

    @property
    def savings_cents(self) -> int:
        return self.income_cents - self.expense_cents

    @property
    def savings_rate(self) -> float | None:
        return self.savings_cents / self.income_cents if self.income_cents > 0 else None


def _grouped(db: Session, date_from: date | None, date_to: date | None, extra=()):
    conds = []
    if date_from:
        conds.append(Transaction.booking_date >= date_from)
    if date_to:
        conds.append(Transaction.booking_date <= date_to)
    return db.execute(
        select(
            *extra,
            Transaction.category_id,
            func.sum(NET),
            func.sum(case((NET > 0, NET), else_=0)),
            func.sum(case((NET < 0, NET), else_=0)),
            func.count(),
        )
        .where(*conds)
        .group_by(*extra, Transaction.category_id)
    ).all()


def _add(t: Totals, info: dict[int, CatInfo], cat_id, net, pos, neg, n) -> None:
    if cat_id is None:
        t.income_cents += pos
        t.expense_cents -= neg
        t.uncategorized_count += n
        t.uncategorized_in_cents += pos
        t.uncategorized_out_cents += neg
        if neg:
            t.by_category[NONE_KEY] -= neg
        return
    c = info[cat_id]
    if c.kind == CategoryKind.EXPENSE:
        t.expense_cents -= net
        t.by_category[cat_id] -= net
    elif c.kind == CategoryKind.INCOME:
        t.income_cents += net
    elif c.kind == CategoryKind.TRANSFER:
        t.transfer_cents += net
    else:
        t.investment_cents += net


def totals(db: Session, date_from: date | None, date_to: date | None) -> Totals:
    info = category_info(db)
    t = Totals()
    for row in _grouped(db, date_from, date_to):
        _add(t, info, *row)
    return t


def merchants(
    db: Session, date_from: date | None, date_to: date | None, limit: int = 10
) -> list[dict]:
    """Größte Ausgaben je Gegenpartei (Ausgabe-Kategorien netto, ohne Kategorie nur negativ)."""
    info = category_info(db)
    expense_ids = [i for i, c in info.items() if c.kind == CategoryKind.EXPENSE]
    conds = [
        func.coalesce(Transaction.counterparty, "") != "",
        (Transaction.category_id.in_(expense_ids))
        | (Transaction.category_id.is_(None) & (NET < 0)),
    ]
    if date_from:
        conds.append(Transaction.booking_date >= date_from)
    if date_to:
        conds.append(Transaction.booking_date <= date_to)
    key = func.fold(Transaction.counterparty)
    rows = db.execute(
        select(
            func.max(Transaction.counterparty),
            -func.sum(NET),
            func.count(),
            func.max(Transaction.category_id),
        )
        .where(*conds)
        .group_by(key)
        .having(func.sum(NET) < 0)
        .order_by(func.sum(NET))
        .limit(limit)
    ).all()
    return [
        {
            "counterparty": name,
            "expense_cents": spent,
            "count": n,
            "category": info[cat].parent_name if cat in info else None,
        }
        for name, spent, n, cat in rows
    ]
