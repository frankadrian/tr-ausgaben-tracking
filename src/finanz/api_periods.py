"""Zeitraum-Einstellung und -Navigation fürs Dashboard (/api/periods)."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from finanz.categorize import set_setting
from finanz.periods import MODE_KEY, PAYDAY_KEY, Mode, Period, Periods, parse_key, shift

router = APIRouter(prefix="/api/periods", tags=["zeiträume"])


def get_db(request: Request):
    with Session(request.app.state.engine) as session:
        yield session


DbDep = Annotated[Session, Depends(get_db)]


class PeriodOut(BaseModel):
    key: str
    date_from: date
    date_to: date
    label: str
    estimated_end: bool

    @classmethod
    def of(cls, p: Period) -> "PeriodOut":
        return cls(**p.__dict__)


class SettingsIn(BaseModel):
    mode: Mode
    payday: int = Field(ge=1, le=31)


class PeriodsOut(BaseModel):
    mode: Mode
    payday: int
    current: PeriodOut  # Zeitraum, in dem heute liegt
    match: PeriodOut | None  # der Zeitraum, der genau dem angefragten Datumsbereich entspricht
    previous: PeriodOut | None
    next: PeriodOut | None


@router.get("")
def periods(db: DbDep, date_from: date | None = None, date_to: date | None = None) -> PeriodsOut:
    p = Periods(db)
    match = p.match(date_from, date_to)
    prev = nxt = None
    if match:
        y, m = parse_key(match.key)
        prev, nxt = PeriodOut.of(p.get(*shift(y, m, -1))), PeriodOut.of(p.get(*shift(y, m, 1)))
    return PeriodsOut(
        mode=p.mode,
        payday=p.payday,
        current=PeriodOut.of(p.containing(date.today())),
        match=PeriodOut.of(match) if match else None,
        previous=prev,
        next=nxt,
    )


@router.put("/settings")
def set_settings(body: SettingsIn, db: DbDep) -> SettingsIn:
    set_setting(db, MODE_KEY, body.mode)
    set_setting(db, PAYDAY_KEY, body.payday)
    db.commit()
    return body
