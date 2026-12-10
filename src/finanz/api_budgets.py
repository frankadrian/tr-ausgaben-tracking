"""Budgets je Hauptkategorie und für alle Ausgaben zusammen (/api/budgets).

Ein Budget gilt je Zeitraum: Kalendermonat oder – im Gehaltsmodus – von Gehalt zu Gehalt
(siehe periods.py). `month` ist der Schlüssel des Zeitraums (Monat, in dem er beginnt).

Ausgegeben = Ausgaben der Kategorie inkl. Unterkategorien im Monat, netto (Erstattungen
mindern die Ausgaben) – dieselbe Rechnung wie im Dashboard. Das Gesamtbudget zählt alle
Ausgaben wie die Kachel „Ausgaben“, also auch Buchungen ohne Kategorie.
Ampel: grün bis 80 %, gelb bis 100 %, rot darüber.
"""

from collections import defaultdict
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from finanz.analytics import NONE_KEY, Totals, category_info, totals
from finanz.categorize import get_setting, set_setting
from finanz.models import Budget, Category, CategoryKind
from finanz.periods import Mode, Periods

router = APIRouter(prefix="/api/budgets", tags=["budgets"])

WARN_AT = 0.8
TOTAL_KEY = "budget_total_cents"  # Gesamtbudget als Einstellung (eine Zahl)


def get_db(request: Request):
    with Session(request.app.state.engine) as session:
        yield session


DbDep = Annotated[Session, Depends(get_db)]
Month = Annotated[str | None, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]


class BudgetOut(BaseModel):
    category_id: int
    name: str
    color: str | None
    budget_cents: int
    spent_cents: int
    ratio: float  # ausgegeben / Budget
    status: Literal["ok", "warn", "over"]


class CandidateOut(BaseModel):
    category_id: int
    name: str
    suggestion_cents: int  # Ø der drei Zeiträume davor, auf 10 € aufgerundet


class OverallOut(BaseModel):
    budget_cents: int
    spent_cents: int  # alle Ausgaben im Zeitraum
    ratio: float
    status: Literal["ok", "warn", "over"]


class BudgetsOut(BaseModel):
    month: str  # Schlüssel des Zeitraums
    mode: Mode
    date_from: date
    date_to: date
    label: str
    elapsed_ratio: float | None  # Anteil des Zeitraums, der schon vorbei ist (nur laufender)
    days_left: int | None  # Tage bis Zeitraumende inkl. heute (nur laufender Zeitraum)
    overall: OverallOut | None  # Gesamtbudget, falls festgelegt
    overall_suggestion_cents: int  # Ø Ausgaben der drei Zeiträume davor, auf 10 € aufgerundet
    total_budget_cents: int
    total_spent_cents: int  # nur budgetierte Kategorien
    items: list[BudgetOut]
    candidates: list[CandidateOut]


class BudgetIn(BaseModel):
    monthly_cents: int = Field(gt=0, le=100_000_000)


def _round_up_10(cents: float) -> int:
    return -(-round(cents) // 1000) * 1000


def _by_parent(t: Totals, info) -> dict[int, int]:
    out: dict[int, int] = defaultdict(int)
    for cat_id, cents in t.by_category.items():
        if cat_id != NONE_KEY:
            out[info[cat_id].parent_id] += cents
    return out


def _status(ratio: float) -> Literal["ok", "warn", "over"]:
    return "over" if ratio > 1 else "warn" if ratio >= WARN_AT else "ok"


def _top_expense_categories(db: Session) -> list[Category]:
    return list(
        db.scalars(
            select(Category)
            .where(Category.parent_id.is_(None), Category.kind == CategoryKind.EXPENSE)
            .order_by(Category.name)
        )
    )


@router.get("")
def list_budgets(db: DbDep, month: Month = None) -> BudgetsOut:
    today = date.today()
    periods = Periods(db)
    period = periods.get(int(month[:4]), int(month[5:])) if month else periods.containing(today)
    info = category_info(db)
    month_totals = totals(db, period.date_from, period.date_to)
    spent = _by_parent(month_totals, info)

    items = []
    for b in db.scalars(select(Budget)):
        c = info.get(b.category_id)
        if c is None:
            continue
        s = spent.get(b.category_id, 0)
        ratio = max(s, 0) / b.monthly_cents
        items.append(
            BudgetOut(
                category_id=c.id,
                name=c.name,
                color=c.color,
                budget_cents=b.monthly_cents,
                spent_cents=s,
                ratio=round(ratio, 4),
                status=_status(ratio),
            )
        )
    items.sort(key=lambda i: (-i.ratio, i.name))

    budgeted = {i.category_id for i in items}
    previous_totals = [totals(db, p.date_from, p.date_to) for p in periods.before(period, 3)]
    previous = [_by_parent(p, info) for p in previous_totals]
    candidates = []
    for c in _top_expense_categories(db):
        if c.id in budgeted:
            continue
        avg = sum(max(p.get(c.id, 0), 0) for p in previous) / 3
        candidates.append(
            CandidateOut(category_id=c.id, name=c.name, suggestion_cents=_round_up_10(avg))
        )
    candidates.sort(key=lambda c: (-c.suggestion_cents, c.name))

    overall = None
    if total_budget := get_setting(db, TOTAL_KEY):
        ratio = max(month_totals.expense_cents, 0) / total_budget
        overall = OverallOut(
            budget_cents=total_budget,
            spent_cents=month_totals.expense_cents,
            ratio=round(ratio, 4),
            status=_status(ratio),
        )
    avg_expenses = sum(max(p.expense_cents, 0) for p in previous_totals) / 3

    first, last = period.date_from, period.date_to
    running = first <= today <= last
    length = (last - first).days + 1
    return BudgetsOut(
        month=period.key,
        mode=periods.mode,
        date_from=first,
        date_to=last,
        label=period.label,
        elapsed_ratio=round(((today - first).days + 1) / length, 4) if running else None,
        days_left=(last - today).days + 1 if running else None,
        overall=overall,
        overall_suggestion_cents=_round_up_10(avg_expenses),
        total_budget_cents=sum(i.budget_cents for i in items),
        total_spent_cents=sum(max(i.spent_cents, 0) for i in items),
        items=items,
        candidates=candidates,
    )


# /total vor /{category_id}, sonst würde „total“ als Kategorie-ID gelesen
@router.put("/total")
def set_total_budget(body: BudgetIn, db: DbDep) -> dict:
    set_setting(db, TOTAL_KEY, body.monthly_cents)
    db.commit()
    return {"monthly_cents": body.monthly_cents}


@router.delete("/total", status_code=204)
def delete_total_budget(db: DbDep) -> None:
    if not get_setting(db, TOTAL_KEY):
        raise HTTPException(404, "Kein Gesamtbudget festgelegt")
    set_setting(db, TOTAL_KEY, None)
    db.commit()


def _expense_parent(db: Session, category_id: int) -> Category:
    c = db.get(Category, category_id)
    if c is None:
        raise HTTPException(404, "Kategorie nicht gefunden")
    if c.parent_id is not None or c.kind != CategoryKind.EXPENSE:
        raise HTTPException(422, "Budgets gibt es nur für Hauptkategorien mit Ausgaben")
    return c


@router.put("/{category_id}")
def set_budget(category_id: int, body: BudgetIn, db: DbDep) -> dict:
    _expense_parent(db, category_id)
    b = db.scalar(select(Budget).where(Budget.category_id == category_id))
    if b is None:
        db.add(Budget(category_id=category_id, monthly_cents=body.monthly_cents))
    else:
        b.monthly_cents = body.monthly_cents
    db.commit()
    return {"category_id": category_id, "monthly_cents": body.monthly_cents}


@router.delete("/{category_id}", status_code=204)
def delete_budget(category_id: int, db: DbDep) -> None:
    b = db.scalar(select(Budget).where(Budget.category_id == category_id))
    if b is None:
        raise HTTPException(404, "Kein Budget für diese Kategorie")
    db.delete(b)
    db.commit()
