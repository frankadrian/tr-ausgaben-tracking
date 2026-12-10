"""HTTP-Endpunkt für wiederkehrende Zahlungen (/api/recurring)."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from finanz.analytics import category_info
from finanz.recurring import detect_recurring

router = APIRouter(prefix="/api/recurring", tags=["fixkosten"])


def get_db(request: Request):
    with Session(request.app.state.engine) as session:
        yield session


DbDep = Annotated[Session, Depends(get_db)]


class PriceChangeOut(BaseModel):
    date: date
    old_cents: int
    new_cents: int


class RecurringOut(BaseModel):
    key: str
    counterparty: str
    category: str | None
    category_id: int | None
    interval: str
    interval_label: str
    amount_cents: int
    monthly_cents: int
    variable: bool
    count: int
    first_date: date
    last_date: date
    next_date: date | None
    active: bool
    price_changes: list[PriceChangeOut]


class RecurringListOut(BaseModel):
    reference_date: date
    monthly_total_cents: int  # nur aktive
    yearly_total_cents: int
    active_count: int
    items: list[RecurringOut]


@router.get("")
def list_recurring(db: DbDep) -> RecurringListOut:
    found, ref = detect_recurring(db)
    info = category_info(db)
    items = [
        RecurringOut(
            key=r.key,
            counterparty=r.counterparty,
            category=info[r.category_id].parent_name if r.category_id in info else None,
            category_id=info[r.category_id].parent_id if r.category_id in info else None,
            interval=r.interval.key,
            interval_label=r.interval.label,
            amount_cents=r.amount_cents,
            monthly_cents=r.monthly_cents,
            variable=r.variable,
            count=len(r.payments),
            first_date=r.payments[0].day,
            last_date=r.payments[-1].day,
            next_date=r.next_date,
            active=r.active,
            price_changes=[
                PriceChangeOut(date=c.day, old_cents=c.old_cents, new_cents=c.new_cents)
                for c in r.price_changes
            ],
        )
        for r in found
    ]
    monthly = sum(i.monthly_cents for i in items if i.active)
    return RecurringListOut(
        reference_date=ref,
        monthly_total_cents=monthly,
        yearly_total_cents=round(monthly * 12),
        active_count=sum(i.active for i in items),
        items=items,
    )
