"""Erkennung wiederkehrender Zahlungen (Abos, Fixkosten).

Vorgehen:
1. Kandidaten: Ausgaben (Kontowirkung < 0) mit Gegenpartei; Umbuchungen und Investments
   zählen nicht (Sparpläne sind keine Fixkosten).
2. Gruppierung nach normalisierter Gegenpartei (Groß/klein egal, Referenznummern entfernt).
3. Je Gruppe wird ein Rhythmus gesucht (wöchentlich … jährlich): die meisten Abstände müssen
   zum Rhythmus passen und die Beträge ähnlich sein. Klappt das für die ganze Gruppe nicht
   (z. B. Abo + Einzelkäufe beim selben Händler), wird nach Betrag aufgeteilt und erneut gesucht.
4. Preisänderungen: Stufen im Betrag bei sonst festem Betrag.
5. Aktiv/beendet: Bezugsdatum ist die jüngste Buchung in der Datenbank (nicht „heute“),
   damit ein länger nicht abgerufenes Konto nicht alle Abos als beendet zeigt.
"""

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import median

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from finanz.analytics import NET, category_info
from finanz.models import CategoryKind, Transaction


@dataclass(frozen=True)
class Interval:
    key: str
    label: str
    days: float  # Nennlänge
    tolerance: int  # erlaubte Abweichung je Abstand (Tage)
    months: int  # 0 = in Tagen rechnen (wöchentlich)
    min_count: int
    grace: int  # so viele Tage nach Fälligkeit gilt ein Abo noch als aktiv


INTERVALS = [
    Interval("weekly", "wöchentlich", 7, 2, 0, 5, 7),
    Interval("monthly", "monatlich", 30.44, 6, 1, 3, 15),
    Interval("quarterly", "vierteljährlich", 91.31, 12, 3, 3, 30),
    Interval("halfyearly", "halbjährlich", 182.62, 20, 6, 3, 45),
    Interval("yearly", "jährlich", 365.25, 25, 12, 2, 60),
]
MIN_GAP_SHARE = 0.75  # Anteil der Abstände, die zum Rhythmus passen müssen
SIMILAR = 0.25  # aufeinanderfolgende Beträge gelten als ähnlich bis ±25 %
STABLE = 0.02  # bis ±2 % gilt ein Betrag als unverändert (Rundung, Wechselkurs)


@dataclass
class Payment:
    id: int
    day: date
    cents: int  # positiv = gezahlt
    counterparty: str
    category_id: int | None


@dataclass
class PriceChange:
    day: date
    old_cents: int
    new_cents: int


@dataclass
class Recurring:
    key: str
    counterparty: str
    interval: Interval
    payments: list[Payment]
    variable: bool  # Betrag schwankt regelmäßig (z. B. Strom, Handy)
    price_changes: list[PriceChange] = field(default_factory=list)
    next_date: date | None = None
    active: bool = True
    category_id: int | None = None

    @property
    def amount_cents(self) -> int:
        """Aktueller Betrag: letzter Betrag, bei schwankenden der Median der letzten drei."""
        if self.variable:
            return round(median(p.cents for p in self.payments[-3:]))
        return self.payments[-1].cents

    @property
    def monthly_cents(self) -> int:
        return round(self.amount_cents * 30.44 / self.interval.days)


# --- Hilfsfunktionen -------------------------------------------------------------------

_NONWORD = re.compile(r"[^\w]+")


def _is_reference(token: str) -> bool:
    """Tokens mit mindestens drei Ziffern sind Referenz-/Kartennummern."""
    return sum(ch.isdigit() for ch in token) >= 3


def normalize(name: str) -> str:
    """'PAYPAL *Netflix 4029357733' → 'paypal netflix'"""
    base = name.casefold()
    kept = [t for t in base.split() if not _is_reference(t)]
    return " ".join(_NONWORD.sub(" ", " ".join(kept)).split()) or " ".join(
        _NONWORD.sub(" ", base).split()
    )


def display_name(name: str) -> str:
    """Anzeigename ohne Referenznummern: 'NETFLIX.COM 4029357733' → 'NETFLIX.COM'"""
    kept = [t for t in name.split() if not _is_reference(t)]
    return " ".join(kept) or name.strip()


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def _similar(a: int, b: int, tol: float) -> bool:
    return abs(a - b) <= max(tol * max(abs(a), abs(b)), 1)


def _next(iv: Interval, last: date) -> date:
    return add_months(last, iv.months) if iv.months else last + timedelta(days=round(iv.days))


# --- Erkennung -------------------------------------------------------------------------


def _detect(items: list[Payment]) -> tuple[Interval, bool, list[PriceChange]] | None:
    """Rhythmus + Betragsverhalten einer nach Datum sortierten Zahlungsreihe."""
    if len(items) < 2:
        return None
    gaps = [(b.day - a.day).days for a, b in zip(items, items[1:], strict=False)]
    if min(gaps) <= 0:  # mehrere Zahlungen am selben Tag → keine einfache Reihe
        return None
    amounts = [p.cents for p in items]
    pairs = list(zip(amounts, amounts[1:], strict=False))
    steps = sum(not _similar(a, b, SIMILAR) for a, b in pairs)
    if steps > max(1, len(pairs) // 4) or max(amounts) > 2 * min(amounts):
        return None
    changed = sum(not _similar(a, b, STABLE) for a, b in pairs)
    variable = changed > len(pairs) / 2
    if variable and len(items) < 3:
        return None  # zwei unterschiedliche Beträge sind zu wenig für ein Muster

    for iv in INTERVALS:
        if len(items) < iv.min_count:
            continue
        fits = sum(abs(g - iv.days) <= iv.tolerance for g in gaps)
        if fits / len(gaps) < MIN_GAP_SHARE or abs(median(gaps) - iv.days) > iv.tolerance:
            continue
        if iv.key == "weekly" and variable:
            continue  # wöchentlich mit schwankendem Betrag = Einkäufe, kein Abo
        changes = (
            []
            if variable
            else [
                PriceChange(b.day, a.cents, b.cents)
                for a, b in zip(items, items[1:], strict=False)
                if not _similar(a.cents, b.cents, STABLE)
            ]
        )
        return iv, variable, changes
    return None


def _clusters(items: list[Payment]) -> list[list[Payment]]:
    """Teilt Zahlungen nach festem Betrag (±2 %) auf, jeweils wieder nach Datum sortiert."""
    out: list[list[Payment]] = []
    for p in sorted(items, key=lambda p: p.cents):
        if out and p.cents <= out[-1][0].cents * (1 + STABLE) + 1:
            out[-1].append(p)
        else:
            out.append([p])
    return [sorted(c, key=lambda p: (p.day, p.id)) for c in out]


def _series(key: str, items: list[Payment]) -> list[Recurring]:
    found = _detect(items)
    if found:
        groups = [(items, found)]
    else:
        # Teilreihen neben anderen Zahlungen: nur fester Betrag und mindestens drei Zahlungen,
        # sonst ergeben zufällig ähnliche Einkäufe ein Scheinmuster
        groups = [
            (c, f)
            for c in _clusters(items)
            if len(c) >= 3 and (f := _detect(c)) and not f[1] and not f[2]
        ]
    out = []
    for group, (iv, variable, changes) in groups:
        out.append(
            Recurring(
                key=key if len(groups) == 1 else f"{key}#{group[-1].cents}",
                counterparty=display_name(group[-1].counterparty),
                interval=iv,
                payments=group,
                variable=variable,
                price_changes=changes,
                category_id=group[-1].category_id,
            )
        )
    return out


def _payments(db: Session) -> list[Payment]:
    info = category_info(db)
    excluded = [
        i for i, c in info.items() if c.kind in (CategoryKind.TRANSFER, CategoryKind.INVESTMENT)
    ]
    rows = db.execute(
        select(
            Transaction.id,
            Transaction.booking_date,
            NET,
            Transaction.counterparty,
            Transaction.category_id,
        )
        .where(
            NET < 0,
            func.coalesce(Transaction.counterparty, "") != "",
            Transaction.category_id.is_(None) | Transaction.category_id.not_in(excluded),
        )
        .order_by(Transaction.booking_date, Transaction.id)
    ).all()
    return [Payment(i, d, -net, who.strip(), cat) for i, d, net, who, cat in rows]


def detect_recurring(db: Session, reference: date | None = None) -> tuple[list[Recurring], date]:
    """Alle erkannten Reihen, aktive zuerst (nach Monatsbetrag), dann beendete."""
    if reference is None:
        reference = db.scalar(select(func.max(Transaction.booking_date))) or date.today()
    groups: dict[str, list[Payment]] = {}
    for p in _payments(db):
        groups.setdefault(normalize(p.counterparty), []).append(p)

    found: list[Recurring] = []
    for key, items in groups.items():
        for r in _series(key, items):
            last = r.payments[-1].day
            r.next_date = _next(r.interval, last)
            r.active = reference <= r.next_date + timedelta(days=r.interval.grace)
            found.append(r)
    found.sort(key=lambda r: (not r.active, -r.monthly_cents, r.counterparty.casefold()))
    return found, reference
