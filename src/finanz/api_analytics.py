"""HTTP-Endpunkte für das Dashboard (/api/analytics/*)."""

from collections import defaultdict
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from finanz.analytics import NONE_KEY, Totals, category_info, merchants, totals
from finanz.models import Transaction
from finanz.periods import Mode, Period, Periods

router = APIRouter(prefix="/api/analytics", tags=["auswertungen"])


def get_db(request: Request):
    with Session(request.app.state.engine) as session:
        yield session


DbDep = Annotated[Session, Depends(get_db)]


# --- Zeiträume -------------------------------------------------------------------
# Vergleiche (Vormonat, Ø 6 davor) gibt es, wenn der Bereich genau ein Zeitraum ist:
# ein Kalendermonat oder – im Gehaltsmodus – ein Gehaltszeitraum (siehe periods.py).

LABELS: dict[Mode, tuple[str, str]] = {
    "calendar": ("Vormonat", "Ø 6 Monate davor"),
    "salary": ("Vorzeitraum", "Ø 6 Zeiträume davor"),
}


def _check(date_from: date | None, date_to: date | None) -> None:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "Startdatum liegt nach dem Enddatum")


# --- Modelle -------------------------------------------------------------------


class Comparison(BaseModel):
    label: str
    income_cents: int
    expense_cents: int


class SummaryOut(BaseModel):
    date_from: date | None
    date_to: date | None
    income_cents: int
    expense_cents: int
    savings_cents: int
    savings_rate: float | None
    transfer_cents: int
    investment_cents: int
    uncategorized_count: int
    uncategorized_in_cents: int
    uncategorized_out_cents: int
    previous: Comparison | None  # Vormonat
    average: Comparison | None  # Ø der 6 Monate davor


class Sub(BaseModel):
    id: int
    name: str
    expense_cents: int


class CategoryOut(BaseModel):
    id: int | None  # None = ohne Kategorie
    name: str
    expense_cents: int
    share: float
    previous_cents: int | None
    average_cents: int | None
    children: list[Sub]


class MonthOut(BaseModel):
    month: str  # Schlüssel des Zeitraums (Monat, in dem er beginnt)
    date_from: date
    date_to: date
    label: str
    income_cents: int
    expense_cents: int
    savings_cents: int
    by_category: dict[str, int]  # Hauptkategorie-ID ("0" = ohne) → Ausgaben


class MonthlyOut(BaseModel):
    mode: Mode
    categories: list[dict]  # id, name – nach Gesamtausgaben im Zeitraum sortiert
    months: list[MonthOut]


class MerchantOut(BaseModel):
    counterparty: str
    expense_cents: int
    count: int
    category: str | None


class RangeOut(BaseModel):
    first: date | None
    last: date | None


# --- Endpunkte -------------------------------------------------------------------


@router.get("/range")
def data_range(db: DbDep) -> RangeOut:
    first, last = db.execute(
        select(func.min(Transaction.booking_date), func.max(Transaction.booking_date))
    ).one()
    return RangeOut(first=first, last=last)


def _totals(db: Session, p: Period) -> Totals:
    return totals(db, p.date_from, p.date_to)


def _comparisons(db: Session, periods: Periods, p: Period) -> tuple[Totals, list[Totals]]:
    six = [_totals(db, q) for q in periods.before(p, 6)]
    return six[-1], six


@router.get("/summary")
def summary(db: DbDep, date_from: date | None = None, date_to: date | None = None) -> SummaryOut:
    _check(date_from, date_to)
    t = totals(db, date_from, date_to)
    previous = average = None
    periods = Periods(db)
    if p := periods.match(date_from, date_to):
        prev, six = _comparisons(db, periods, p)
        prev_label, avg_label = LABELS[periods.mode]
        previous = Comparison(
            label=prev_label, income_cents=prev.income_cents, expense_cents=prev.expense_cents
        )
        average = Comparison(
            label=avg_label,
            income_cents=round(sum(m.income_cents for m in six) / 6),
            expense_cents=round(sum(m.expense_cents for m in six) / 6),
        )
    return SummaryOut(
        date_from=date_from,
        date_to=date_to,
        income_cents=t.income_cents,
        expense_cents=t.expense_cents,
        savings_cents=t.savings_cents,
        savings_rate=t.savings_rate,
        transfer_cents=t.transfer_cents,
        investment_cents=t.investment_cents,
        uncategorized_count=t.uncategorized_count,
        uncategorized_in_cents=t.uncategorized_in_cents,
        uncategorized_out_cents=t.uncategorized_out_cents,
        previous=previous,
        average=average,
    )


def _by_parent(t: Totals, info) -> tuple[dict[int, int], dict[int, dict[int, int]]]:
    parents: dict[int, int] = defaultdict(int)
    children: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    for cat_id, cents in t.by_category.items():
        if cat_id == NONE_KEY:
            parents[NONE_KEY] += cents
            continue
        p = info[cat_id].parent_id
        parents[p] += cents
        children[p][cat_id] += cents
    return parents, children


@router.get("/categories")
def categories(
    db: DbDep, date_from: date | None = None, date_to: date | None = None
) -> list[CategoryOut]:
    """Ausgaben je Hauptkategorie, größte zuerst. Bei genau einem Zeitraum mit Vergleich."""
    _check(date_from, date_to)
    info = category_info(db)
    parents, children = _by_parent(totals(db, date_from, date_to), info)
    prev_p = avg_p = None
    periods = Periods(db)
    if p := periods.match(date_from, date_to):
        prev, six = _comparisons(db, periods, p)
        prev_p = _by_parent(prev, info)[0]
        avg_p = defaultdict(int)
        for m in six:
            for k, v in _by_parent(m, info)[0].items():
                avg_p[k] += v
    total = sum(v for v in parents.values() if v > 0)
    rows = []
    for pid, cents in parents.items():
        if cents == 0:
            continue
        rows.append(
            CategoryOut(
                id=None if pid == NONE_KEY else pid,
                name="Ohne Kategorie" if pid == NONE_KEY else info[pid].name,
                expense_cents=cents,
                share=cents / total if total > 0 else 0.0,
                previous_cents=prev_p.get(pid, 0) if prev_p is not None else None,
                average_cents=round(avg_p.get(pid, 0) / 6) if avg_p is not None else None,
                children=sorted(
                    (
                        Sub(id=cid, name=info[cid].name, expense_cents=v)
                        for cid, v in children[pid].items()
                        if v != 0
                    ),
                    key=lambda s: -s.expense_cents,
                ),
            )
        )
    return sorted(rows, key=lambda r: -r.expense_cents)


@router.get("/monthly")
def monthly_overview(
    db: DbDep,
    end: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}$")] = None,
    end_date: date | None = None,
    months: Annotated[int, Query(ge=1, le=60)] = 12,
) -> MonthlyOut:
    """Verlauf über `months` Zeiträume bis einschließlich `end` (Schlüssel YYYY-MM) bzw. bis zum
    Zeitraum, in dem `end_date` liegt (Standard: heute). Zeitraum = Kalendermonat oder
    Gehaltszeitraum, je nach Einstellung."""
    periods = Periods(db)
    if end:
        y, m = int(end[:4]), int(end[5:])
        if not 1 <= m <= 12:
            raise HTTPException(422, "Ungültiger Monat")
        last = periods.get(y, m)
    else:
        last = periods.containing(end_date or date.today())
    info = category_info(db)
    out, grand = [], defaultdict(int)
    for p in periods.ending_with(last, months):
        t = _totals(db, p)
        parents = _by_parent(t, info)[0]
        for k, v in parents.items():
            grand[k] += v
        out.append(
            MonthOut(
                month=p.key,
                date_from=p.date_from,
                date_to=p.date_to,
                label=p.label,
                income_cents=t.income_cents,
                expense_cents=t.expense_cents,
                savings_cents=t.savings_cents,
                by_category={str(k): v for k, v in parents.items() if v != 0},
            )
        )
    cats = [
        {"id": k, "name": "Ohne Kategorie" if k == NONE_KEY else info[k].name}
        for k, v in sorted(grand.items(), key=lambda kv: -kv[1])
        if v > 0
    ]
    return MonthlyOut(mode=periods.mode, categories=cats, months=out)


@router.get("/merchants")
def top_merchants(
    db: DbDep,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> list[MerchantOut]:
    _check(date_from, date_to)
    return [MerchantOut(**m) for m in merchants(db, date_from, date_to, limit)]
