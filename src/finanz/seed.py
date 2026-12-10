"""Standard-Kategorienbaum. Idempotent: legt nur an, was noch fehlt."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from finanz.models import Category, CategoryKind

EXP, INC, TRF, INV = (
    CategoryKind.EXPENSE,
    CategoryKind.INCOME,
    CategoryKind.TRANSFER,
    CategoryKind.INVESTMENT,
)

# (Name, Art, Farbe, Unterkategorien)
DEFAULT_CATEGORIES: list[tuple[str, CategoryKind, str, list[str]]] = [
    ("Wohnen", EXP, "#6366f1", ["Miete", "Strom & Gas", "Internet & Telefon", "Haushalt"]),
    ("Lebensmittel", EXP, "#22c55e", ["Supermarkt", "Bäckerei", "Drogerie"]),
    ("Restaurants", EXP, "#f97316", ["Restaurant & Café", "Lieferdienst", "Fast Food"]),
    ("Mobilität", EXP, "#0ea5e9", ["Tanken", "Carsharing", "ÖPNV & Bahn", "Auto"]),
    ("Freizeit", EXP, "#a855f7", ["Sport", "Kultur & Events", "Hobbys"]),
    ("Abos", EXP, "#ec4899", ["Streaming", "Software & Apps", "Mitgliedschaften"]),
    ("Versicherungen", EXP, "#64748b", []),
    ("Gesundheit", EXP, "#14b8a6", ["Apotheke", "Arzt", "Therapie"]),
    ("Shopping", EXP, "#eab308", ["Kleidung", "Elektronik", "Baumarkt & Garten", "Online"]),
    ("Reisen", EXP, "#06b6d4", ["Unterkunft", "Flüge"]),
    ("Steuern & Gebühren", EXP, "#78716c", []),
    ("Sonstiges", EXP, "#9ca3af", []),
    ("Einkommen", INC, "#16a34a", ["Gehalt", "Kapitalerträge", "Cashback", "Erstattungen"]),
    ("Umbuchung", TRF, "#94a3b8", []),
    ("Investment", INV, "#3b82f6", ["Sparplan", "Kauf", "Verkauf"]),
]


def seed_defaults(session: Session) -> int:
    """Legt fehlende Standardkategorien an. Gibt die Anzahl neu angelegter zurück."""
    created = 0
    for name, kind, color, children in DEFAULT_CATEGORIES:
        parent = session.scalar(
            select(Category).where(Category.parent_id.is_(None), Category.name == name)
        )
        if parent is None:
            parent = Category(name=name, kind=kind, color=color, is_system=True)
            session.add(parent)
            session.flush()
            created += 1
        existing = {c.name for c in parent.children}
        for child in children:
            if child not in existing:
                session.add(Category(name=child, kind=kind, parent_id=parent.id, is_system=True))
                created += 1
    session.flush()
    return created
