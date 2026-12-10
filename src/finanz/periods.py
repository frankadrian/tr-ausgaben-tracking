"""Auswertungszeiträume: Kalendermonat oder Gehaltszeitraum (von Gehalt zu Gehalt).

Ein Gehaltszeitraum beginnt am Tag des Gehaltseingangs und endet am Tag vor dem nächsten.
Als Gehaltseingang eines Monats zählt die Buchung in der Kategorie „Gehalt“ (Eingang > 0), die
dem erwarteten Zahltag am nächsten liegt; gesucht wird von 10 Tagen davor bis 5 Tage danach.
Sonderzahlungen außerhalb dieses Fensters verschieben also keinen Zeitraum. Gibt es keine
solche Buchung (noch nicht eingegangen, oder das Gehalt kommt auf einem anderen Konto an),
gilt der erwartete Zahltag: der eingestellte Tag im Monat, fällt er auf ein Wochenende oder
einen bundesweiten Feiertag mit festem Datum, der Werktag davor.

Ein Zeitraum heißt nach dem Monat, in dem er beginnt: Schlüssel „2026-11“ = 25.11.–24.12.
Im Kalendermodus ist es einfach der Kalendermonat.
"""

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from finanz.analytics import NET
from finanz.categorize import get_setting
from finanz.models import Category, CategoryKind, Transaction

Mode = Literal["calendar", "salary"]
MODE_KEY = "period_mode"
PAYDAY_KEY = "payday"
DEFAULT_PAYDAY = 25
SALARY_CATEGORY = "Gehalt"
WINDOW_BEFORE = timedelta(days=10)
WINDOW_AFTER = timedelta(days=5)
FIXED_HOLIDAYS = {(1, 1), (5, 1), (10, 3), (12, 25), (12, 26)}  # (Monat, Tag), bundesweit

MONTHS = [
    "Januar", "Februar", "März", "April", "Mai", "Juni",
    "Juli", "August", "September", "Oktober", "November", "Dezember",
]  # fmt: skip


@dataclass(frozen=True)
class Period:
    key: str  # „YYYY-MM“ = Monat, in dem der Zeitraum beginnt
    date_from: date
    date_to: date
    label: str
    estimated_end: bool  # Ende hängt am erwarteten (noch nicht gebuchten) nächsten Gehalt


def parse_key(key: str) -> tuple[int, int]:
    return int(key[:4]), int(key[5:7])


def shift(y: int, m: int, delta: int) -> tuple[int, int]:
    i = y * 12 + (m - 1) + delta
    return i // 12, i % 12 + 1


def expected_payday(y: int, m: int, payday: int) -> date:
    """Zahltag im Monat (bei kurzen Monaten der letzte Tag); am Wochenende oder Feiertag mit
    festem Datum der Werktag davor."""
    d = date(y, m, min(payday, calendar.monthrange(y, m)[1]))
    while d.weekday() >= 5 or (d.month, d.day) in FIXED_HOLIDAYS:
        d -= timedelta(days=1)
    return d


def _fmt(d: date, year: bool) -> str:
    return f"{d.day:02d}.{d.month:02d}." + (str(d.year) if year else "")


class Periods:
    """Rechnet Zeiträume für den eingestellten (oder übergebenen) Modus."""

    def __init__(self, db: Session, mode: Mode | None = None, payday: int | None = None):
        self.mode: Mode = mode or get_setting(db, MODE_KEY) or "calendar"
        self.payday: int = payday or get_setting(db, PAYDAY_KEY) or DEFAULT_PAYDAY
        self._salary: list[date] = _salary_dates(db) if self.mode == "salary" else []
        self._starts: dict[tuple[int, int], tuple[date, bool]] = {}

    def _start(self, y: int, m: int) -> tuple[date, bool]:
        """Beginn des Zeitraums mit Schlüssel (y, m) und ob er nur geschätzt ist."""
        if self.mode == "calendar":
            return date(y, m, 1), False
        if (y, m) not in self._starts:
            e = expected_payday(y, m, self.payday)
            hits = [d for d in self._salary if e - WINDOW_BEFORE <= d <= e + WINDOW_AFTER]
            self._starts[(y, m)] = (
                (min(hits, key=lambda d: (abs((d - e).days), d)), False) if hits else (e, True)
            )
        return self._starts[(y, m)]

    def get(self, y: int, m: int) -> Period:
        start, _ = self._start(y, m)
        next_start, estimated = self._start(*shift(y, m, 1))
        end = next_start - timedelta(days=1)
        if self.mode == "calendar":
            label = f"{MONTHS[m - 1]} {y}"
        else:
            label = f"{_fmt(start, start.year != end.year)} – {_fmt(end, True)}"
        return Period(f"{y:04d}-{m:02d}", start, end, label, estimated)

    def key_of(self, day: date) -> tuple[int, int]:
        """Schlüssel des Zeitraums, in dem `day` liegt."""
        y, m = day.year, day.month
        while day < self._start(y, m)[0]:
            y, m = shift(y, m, -1)
        while day >= self._start(*shift(y, m, 1))[0]:
            y, m = shift(y, m, 1)
        return y, m

    def containing(self, day: date) -> Period:
        return self.get(*self.key_of(day))

    def match(self, date_from: date | None, date_to: date | None) -> Period | None:
        """Der Zeitraum, der genau von `date_from` bis `date_to` reicht, sonst None."""
        if not date_from or not date_to:
            return None
        p = self.containing(date_from)
        return p if (p.date_from, p.date_to) == (date_from, date_to) else None

    def before(self, p: Period, n: int) -> list[Period]:
        """Die `n` Zeiträume vor `p`, ältester zuerst."""
        y, m = parse_key(p.key)
        return [self.get(*shift(y, m, -k)) for k in range(n, 0, -1)]

    def ending_with(self, p: Period, n: int) -> list[Period]:
        """`n` Zeiträume bis einschließlich `p`, ältester zuerst."""
        return [*self.before(p, n - 1), p]


def _salary_dates(db: Session) -> list[date]:
    ids = select(Category.id).where(
        Category.name == SALARY_CATEGORY, Category.kind == CategoryKind.INCOME
    )
    return sorted(
        db.scalars(
            select(Transaction.booking_date)
            .where(Transaction.category_id.in_(ids), NET > 0)
            .distinct()
        )
    )
