"""Regelbasierte Kategorisierung – komplett lokal, keine Cloud, kein LLM.

Reihenfolge (die erste passende Stufe gewinnt):
1. Manuell gesetzte Kategorien werden nie angefasst.
2. Umbuchung: Überweisung von/an eine eigene IBAN oder den eigenen Namen (Einstellungen).
3. Typ: Wertpapiergeschäfte, Zinsen, Dividenden, Saveback, Steuern (eindeutig über den Typ).
4. Regeln nach Priorität (kleinere Zahl zuerst; eigene Regeln vor mitgelieferten).
   Mitgelieferte Händlerregeln gelten nicht für Überweisungen (dort stehen Personennamen).
5. MCC-Code der Kartenzahlung (Branchenschlüssel) – Händlerregeln haben Vorrang.
6. Auffangregeln (Priorität ≥ FALLBACK_PRIORITY), z. B. Zahlungsdienste wie PayPal: Dort sagt
   der MCC-Code mehr über den eigentlichen Händler als der Name des Zahlungsdienstes.
Passt nichts, bleibt die Buchung ohne Kategorie.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from finanz.models import (
    Account,
    Category,
    CategorySource,
    Rule,
    RuleField,
    RuleOperator,
    Setting,
    Transaction,
)

USER_RULE_PRIORITY = 100
SYSTEM_RULE_PRIORITY = 500
FALLBACK_PRIORITY = 900  # Regeln ab hier greifen erst nach dem MCC-Code

OWN_IBANS = "own_ibans"
OWN_NAMES = "own_names"

TRANSFER_TYPES = {
    "TRANSFER_INBOUND",
    "TRANSFER_INSTANT_INBOUND",
    "CUSTOMER_INBOUND",
    "TRANSFER_OUTBOUND",
    "TRANSFER_INSTANT_OUTBOUND",
    "CUSTOMER_OUTBOUND_REQUEST",
}

# Buchungstyp → Kategoriepfad
TYPE_CATEGORIES: dict[str, str] = {
    "BUY": "Investment/Kauf",
    "SELL": "Investment/Verkauf",
    "IPO_SUBSCRIPTION": "Investment/Kauf",
    "INTEREST_PAYMENT": "Einkommen/Kapitalerträge",
    "DIVIDEND": "Einkommen/Kapitalerträge",
    "TAX_OPTIMIZATION": "Einkommen/Kapitalerträge",  # Steuererstattung auf Kapitalerträge
    "BENEFITS_SAVEBACK": "Einkommen/Cashback",
}

# Merchant Category Codes (ISO 18245) → Kategoriepfad
MCC_CATEGORIES: dict[str, str] = {
    # Lebensmittel
    "5411": "Lebensmittel/Supermarkt",
    "5422": "Lebensmittel/Supermarkt",
    "5441": "Lebensmittel/Supermarkt",
    "5451": "Lebensmittel/Supermarkt",
    "5499": "Lebensmittel/Supermarkt",
    "5462": "Lebensmittel/Bäckerei",
    "5912": "Gesundheit/Apotheke",
    "5977": "Lebensmittel/Drogerie",
    # Restaurants
    "5812": "Restaurants/Restaurant & Café",
    "5813": "Restaurants/Restaurant & Café",
    "5814": "Restaurants/Fast Food",
    # Mobilität
    "5541": "Mobilität/Tanken",
    "5542": "Mobilität/Tanken",
    "5552": "Mobilität/Tanken",  # Ladestation
    "4111": "Mobilität/ÖPNV & Bahn",
    "4112": "Mobilität/ÖPNV & Bahn",
    "4131": "Mobilität/ÖPNV & Bahn",
    "4121": "Mobilität/ÖPNV & Bahn",  # Taxi
    "4789": "Mobilität/ÖPNV & Bahn",
    "7512": "Mobilität/Carsharing",
    "7523": "Mobilität/Auto",  # Parken
    "7538": "Mobilität/Auto",
    "7542": "Mobilität/Auto",  # Waschanlage
    "5533": "Mobilität/Auto",
    "4784": "Mobilität/Auto",  # Maut
    # Reisen
    "3000": "Reisen/Flüge",
    "4511": "Reisen/Flüge",
    "4722": "Reisen/Unterkunft",
    "7011": "Reisen/Unterkunft",
    # Shopping
    "5311": "Shopping",
    "5331": "Shopping",
    "5399": "Shopping",
    "5651": "Shopping/Kleidung",
    "5661": "Shopping/Kleidung",
    "5691": "Shopping/Kleidung",
    "5699": "Shopping/Kleidung",
    "5621": "Shopping/Kleidung",
    "5732": "Shopping/Elektronik",
    "5045": "Shopping/Elektronik",
    "5200": "Shopping/Baumarkt & Garten",
    "5211": "Shopping/Baumarkt & Garten",
    "5251": "Shopping/Baumarkt & Garten",
    "5261": "Shopping/Baumarkt & Garten",
    "5712": "Wohnen/Haushalt",
    "5719": "Wohnen/Haushalt",
    "5942": "Freizeit/Hobbys",
    "5945": "Freizeit/Hobbys",
    "5941": "Freizeit/Sport",
    "5964": "Shopping/Online",
    "5999": "Shopping",
    # Abos & digitale Güter
    "4899": "Abos/Streaming",
    "5815": "Abos/Streaming",
    "5816": "Freizeit/Hobbys",  # Spiele
    "5817": "Abos/Software & Apps",
    "5818": "Abos/Software & Apps",
    "5734": "Abos/Software & Apps",
    "4814": "Wohnen/Internet & Telefon",
    # Freizeit, Gesundheit
    "7832": "Freizeit/Kultur & Events",
    "7922": "Freizeit/Kultur & Events",
    "7991": "Freizeit/Kultur & Events",
    "7996": "Freizeit/Kultur & Events",
    "7997": "Freizeit/Sport",
    "7941": "Freizeit/Sport",
    "8011": "Gesundheit/Arzt",
    "8021": "Gesundheit/Arzt",
    "8099": "Gesundheit/Arzt",
    "8043": "Gesundheit/Arzt",
    "5122": "Gesundheit/Apotheke",
    "7230": "Freizeit",  # Friseur
    "7298": "Freizeit",
    "6300": "Versicherungen",
    "9311": "Steuern & Gebühren",
    "4812": "Wohnen/Internet & Telefon",
    "4816": "Abos/Software & Apps",
    "5811": "Restaurants/Restaurant & Café",
    "5931": "Shopping",
    "5992": "Shopping",
    "5993": "Shopping",
    "5994": "Freizeit/Hobbys",
    "7299": "Freizeit",
    "7699": "Wohnen/Haushalt",
    "7999": "Freizeit/Kultur & Events",
    "8299": "Freizeit/Hobbys",
    "8699": "Abos/Mitgliedschaften",
    "9399": "Steuern & Gebühren",
}

# Mitgelieferte Händlerregeln: (Suchtext in Gegenpartei/Zweck, Kategoriepfad)
DEFAULT_MERCHANT_RULES: list[tuple[str, str]] = [
    # Supermärkte & Drogerien
    ("rewe", "Lebensmittel/Supermarkt"),
    ("edeka", "Lebensmittel/Supermarkt"),
    ("aldi", "Lebensmittel/Supermarkt"),
    ("lidl", "Lebensmittel/Supermarkt"),
    ("kaufland", "Lebensmittel/Supermarkt"),
    ("netto", "Lebensmittel/Supermarkt"),
    ("penny", "Lebensmittel/Supermarkt"),
    ("tegut", "Lebensmittel/Supermarkt"),
    ("globus", "Lebensmittel/Supermarkt"),
    ("denns", "Lebensmittel/Supermarkt"),
    ("alnatura", "Lebensmittel/Supermarkt"),
    ("bio company", "Lebensmittel/Supermarkt"),
    ("flink", "Lebensmittel/Supermarkt"),
    ("dm-drogerie", "Lebensmittel/Drogerie"),
    ("dm drogerie", "Lebensmittel/Drogerie"),
    ("rossmann", "Lebensmittel/Drogerie"),
    ("müller", "Lebensmittel/Drogerie"),
    ("baeckerei", "Lebensmittel/Bäckerei"),
    ("bäckerei", "Lebensmittel/Bäckerei"),
    ("backwerk", "Lebensmittel/Bäckerei"),
    # Online-Shopping & Bezahldienste
    ("amazon", "Shopping/Online"),
    ("amzn", "Shopping/Online"),
    ("zalando", "Shopping/Kleidung"),
    ("otto", "Shopping/Online"),
    ("ebay", "Shopping/Online"),
    ("ikea", "Wohnen/Haushalt"),
    ("mediamarkt", "Shopping/Elektronik"),
    ("media markt", "Shopping/Elektronik"),
    ("saturn", "Shopping/Elektronik"),
    ("obi", "Shopping/Baumarkt & Garten"),
    ("hornbach", "Shopping/Baumarkt & Garten"),
    ("bauhaus", "Shopping/Baumarkt & Garten"),
    ("toom", "Shopping/Baumarkt & Garten"),
    ("h&m", "Shopping/Kleidung"),
    ("decathlon", "Freizeit/Sport"),
    # Abos
    ("netflix", "Abos/Streaming"),
    ("spotify", "Abos/Streaming"),
    ("disney plus", "Abos/Streaming"),
    ("disney+", "Abos/Streaming"),
    ("dazn", "Abos/Streaming"),
    ("audible", "Abos/Streaming"),
    ("youtube", "Abos/Streaming"),
    ("apple.com/bill", "Abos/Software & Apps"),
    ("google play", "Abos/Software & Apps"),
    ("microsoft", "Abos/Software & Apps"),
    ("adobe", "Abos/Software & Apps"),
    ("openai", "Abos/Software & Apps"),
    ("anthropic", "Abos/Software & Apps"),
    ("urban sports", "Freizeit/Sport"),
    # Mobilität
    ("deutsche bahn", "Mobilität/ÖPNV & Bahn"),
    ("db vertrieb", "Mobilität/ÖPNV & Bahn"),
    ("db fernverkehr", "Mobilität/ÖPNV & Bahn"),
    ("bvg", "Mobilität/ÖPNV & Bahn"),
    ("mvg", "Mobilität/ÖPNV & Bahn"),
    ("hvv", "Mobilität/ÖPNV & Bahn"),
    ("flixbus", "Mobilität/ÖPNV & Bahn"),
    ("uber", "Mobilität/ÖPNV & Bahn"),
    ("bolt", "Mobilität/ÖPNV & Bahn"),
    ("free now", "Mobilität/ÖPNV & Bahn"),
    ("shell", "Mobilität/Tanken"),
    ("aral", "Mobilität/Tanken"),
    ("esso", "Mobilität/Tanken"),
    ("total", "Mobilität/Tanken"),
    ("jet-tankstelle", "Mobilität/Tanken"),
    ("jet tankstelle", "Mobilität/Tanken"),
    ("star tankstelle", "Mobilität/Tanken"),
    ("share now", "Mobilität/Carsharing"),
    ("miles mobility", "Mobilität/Carsharing"),
    ("sixt share", "Mobilität/Carsharing"),
    ("tier", "Mobilität/Carsharing"),
    ("lime", "Mobilität/Carsharing"),
    # Restaurants & Lieferdienste
    ("lieferando", "Restaurants/Lieferdienst"),
    ("wolt", "Restaurants/Lieferdienst"),
    ("uber eats", "Restaurants/Lieferdienst"),
    ("mcdonald", "Restaurants/Fast Food"),
    ("burger king", "Restaurants/Fast Food"),
    ("starbucks", "Restaurants/Restaurant & Café"),
    # Reisen
    ("airbnb", "Reisen/Unterkunft"),
    ("booking.com", "Reisen/Unterkunft"),
    ("lufthansa", "Reisen/Flüge"),
    ("ryanair", "Reisen/Flüge"),
    ("eurowings", "Reisen/Flüge"),
    ("easyjet", "Reisen/Flüge"),
    # Wohnen, Versicherungen, Gesundheit
    ("vodafone", "Wohnen/Internet & Telefon"),
    ("telekom", "Wohnen/Internet & Telefon"),
    ("o2 ", "Wohnen/Internet & Telefon"),
    ("telefonica", "Wohnen/Internet & Telefon"),
    ("1&1", "Wohnen/Internet & Telefon"),
    ("vattenfall", "Wohnen/Strom & Gas"),
    ("e.on", "Wohnen/Strom & Gas"),
    ("stadtwerke", "Wohnen/Strom & Gas"),
    ("rundfunk", "Wohnen/Haushalt"),
    ("allianz", "Versicherungen"),
    ("huk-coburg", "Versicherungen"),
    ("huk coburg", "Versicherungen"),
    ("ergo", "Versicherungen"),
    ("axa", "Versicherungen"),
    ("debeka", "Versicherungen"),
    ("techniker krankenkasse", "Versicherungen"),
    ("apotheke", "Gesundheit/Apotheke"),
    ("finanzamt", "Steuern & Gebühren"),
]

# Wie oben, aber erst nach dem MCC-Code (Zahlungsdienste)
DEFAULT_FALLBACK_RULES: list[tuple[str, str]] = [
    ("paypal", "Shopping/Online"),
    ("klarna", "Shopping/Online"),
    ("sumup", "Sonstiges"),
]

_SPACES = re.compile(r"\s+")


def normalize(text: str | None) -> str:
    return _SPACES.sub(" ", (text or "").casefold()).strip()


def normalize_iban(iban: str | None) -> str:
    return re.sub(r"\s+", "", iban or "").upper()


def _word_pattern(needle: str) -> re.Pattern[str]:
    """Suche mit Wortgrenzen am Anfang/Ende, damit 'obi' nicht in 'mobil' passt."""
    left = r"(?<!\w)" if needle[:1].isalnum() else ""
    right = r"(?!\w)" if needle[-1:].isalnum() else ""
    return re.compile(left + re.escape(needle) + right)


# --- Kategorien ----------------------------------------------------------------


def category_paths(session: Session) -> dict[str, int]:
    """'Lebensmittel/Supermarkt' → id (auch nur 'Lebensmittel')."""
    cats = session.scalars(select(Category)).all()
    by_id = {c.id: c for c in cats}
    out: dict[str, int] = {}
    for c in cats:
        parent = by_id.get(c.parent_id) if c.parent_id else None
        out[f"{parent.name}/{c.name}" if parent else c.name] = c.id
    return out


# --- Einstellungen -------------------------------------------------------------


def get_setting(session: Session, key: str, default=None):
    row = session.get(Setting, key)
    return default if row is None else row.value


def set_setting(session: Session, key: str, value) -> None:
    row = session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=value))
    else:
        row.value = value


# --- Regeln --------------------------------------------------------------------


@dataclass
class _CompiledRule:
    id: int
    category_id: int
    field: RuleField
    is_system: bool
    priority: int
    match: object  # Callable[[Transaction], bool]


def _text_of(tx: Transaction, field: RuleField) -> str:
    if field == RuleField.COUNTERPARTY:
        return normalize(tx.counterparty)
    if field == RuleField.PURPOSE:
        return normalize(tx.purpose)
    if field == RuleField.RAW_TYPE:
        return normalize(tx.raw_type)
    if field == RuleField.MCC:
        return tx.mcc_code or ""
    return normalize(f"{tx.counterparty or ''} {tx.purpose or ''}")


def parse_amount_range(value: str) -> tuple[int | None, int | None]:
    """'-50..-10' / '..0' / '100..' (Euro, Komma oder Punkt) → Cent-Grenzen."""
    lo, sep, hi = value.partition("..")
    if not sep:
        raise ValueError("Betragsbereich im Format 'von..bis' angeben, z. B. -50..-10")

    def cents(s: str) -> int | None:
        s = s.strip().replace(",", ".")
        return round(float(s) * 100) if s else None

    return cents(lo), cents(hi)


def validate_rule(field: RuleField, operator: RuleOperator, value: str) -> None:
    if not value.strip() and operator != RuleOperator.AMOUNT_RANGE:
        raise ValueError("Suchtext darf nicht leer sein")
    if operator == RuleOperator.REGEX:
        try:
            re.compile(value)
        except re.error as e:
            raise ValueError(f"Ungültiger regulärer Ausdruck: {e}") from e
    if operator == RuleOperator.AMOUNT_RANGE or field == RuleField.AMOUNT:
        if operator != RuleOperator.AMOUNT_RANGE or field != RuleField.AMOUNT:
            raise ValueError("Betragsbereich nur mit Feld 'Betrag'")
        parse_amount_range(value)


def compile_rule(rule: Rule) -> _CompiledRule:
    lo, hi = rule.amount_min_cents, rule.amount_max_cents
    if rule.operator == RuleOperator.AMOUNT_RANGE:
        lo, hi = parse_amount_range(rule.value)
        text_ok = lambda tx: True  # noqa: E731
    elif rule.operator == RuleOperator.REGEX:
        pattern = re.compile(rule.value, re.IGNORECASE)
        text_ok = lambda tx: bool(pattern.search(_text_of(tx, rule.field)))  # noqa: E731
    elif rule.operator == RuleOperator.EQUALS:
        needle = normalize(rule.value) if rule.field != RuleField.MCC else rule.value.strip()
        text_ok = lambda tx: _text_of(tx, rule.field) == needle  # noqa: E731
    else:
        needle = normalize(rule.value)
        # Mitgelieferte (kurze) Suchwörter nur als ganzes Wort: 'obi' nicht in 'Mobilfunk'.
        # Eigene Regeln: normale Teilwortsuche, wie man es von „enthält“ erwartet.
        pattern = _word_pattern(needle) if rule.is_system else re.compile(re.escape(needle))
        text_ok = lambda tx: bool(pattern.search(_text_of(tx, rule.field)))  # noqa: E731

    def match(tx: Transaction) -> bool:
        net = tx.amount_cents + (tx.fee_cents or 0) + (tx.tax_cents or 0)
        if lo is not None and net < lo:
            return False
        if hi is not None and net > hi:
            return False
        return text_ok(tx)

    return _CompiledRule(
        rule.id, rule.category_id, rule.field, rule.is_system, rule.priority, match
    )


def seed_default_rules(session: Session) -> int:
    """Gleicht die mitgelieferten Händlerregeln ab (idempotent): fehlende anlegen, Priorität
    nachziehen, nicht mehr mitgelieferte entfernen. Ob eine Regel aktiv ist, bleibt erhalten."""
    paths = category_paths(session)
    existing = {
        (r.value, r.category_id): r
        for r in session.scalars(select(Rule).where(Rule.is_system.is_(True)))
    }
    created = 0
    defaults = [(n, p, SYSTEM_RULE_PRIORITY) for n, p in DEFAULT_MERCHANT_RULES] + [
        (n, p, FALLBACK_PRIORITY) for n, p in DEFAULT_FALLBACK_RULES
    ]
    wanted = set()
    for needle, path, priority in defaults:
        cat = paths.get(path)
        if cat is None:
            continue
        wanted.add((needle, cat))
        if (needle, cat) in existing:
            existing[(needle, cat)].priority = priority
            continue
        session.add(
            Rule(
                priority=priority,
                field=RuleField.ANY_TEXT,
                operator=RuleOperator.CONTAINS,
                value=needle,
                category_id=cat,
                is_system=True,
            )
        )
        created += 1
    for key, rule in existing.items():
        if key not in wanted:
            session.delete(rule)
    session.flush()
    return created


# --- Kategorisierer --------------------------------------------------------------


@dataclass
class Decision:
    category_id: int
    source: CategorySource
    rule_id: int | None = None


class Categorizer:
    """Lädt Regeln/Einstellungen einmal und ordnet dann beliebig viele Buchungen zu."""

    def __init__(self, session: Session) -> None:
        paths = category_paths(session)
        self.transfer_id = paths.get("Umbuchung")
        self.type_map = {t: paths[p] for t, p in TYPE_CATEGORIES.items() if p in paths}
        self.mcc_map = {m: paths[p] for m, p in MCC_CATEGORIES.items() if p in paths}
        rules = session.scalars(
            select(Rule).where(Rule.enabled.is_(True)).order_by(Rule.priority, Rule.id)
        ).all()
        self.rules = [compile_rule(r) for r in rules]
        self.own_ibans = {normalize_iban(i) for i in get_setting(session, OWN_IBANS, []) if i}
        self.own_names = [normalize(n) for n in get_setting(session, OWN_NAMES, []) if n.strip()]
        self.own_account_ibans = {  # Konten, die in der App angelegt sind
            normalize_iban(i) for i in session.scalars(select(Account.iban)) if i
        }

    def is_own_transfer(self, tx: Transaction) -> bool:
        if (tx.raw_type or "") not in TRANSFER_TYPES:
            return False
        iban = normalize_iban(tx.counterparty_iban)
        if iban and (iban in self.own_ibans or iban in self.own_account_ibans):
            return True
        who = normalize(tx.counterparty)
        return bool(who) and any(who == n for n in self.own_names)

    def decide(self, tx: Transaction) -> Decision | None:
        if self.transfer_id and self.is_own_transfer(tx):
            return Decision(self.transfer_id, CategorySource.TYPE)
        cat = self.type_map.get(tx.raw_type or "")
        if cat:
            return Decision(cat, CategorySource.TYPE)
        is_transfer = (tx.raw_type or "") in TRANSFER_TYPES
        mcc_cat = self.mcc_map.get(tx.mcc_code or "")
        for rule in self.rules:
            if mcc_cat and rule.priority >= FALLBACK_PRIORITY:
                return Decision(mcc_cat, CategorySource.MCC)
            # Mitgelieferte Händlerregeln nicht auf Überweisungen anwenden: Dort steht ein
            # Personenname, und „Otto Müller“ ist kein Online-Shop.
            if rule.is_system and is_transfer:
                continue
            if rule.match(tx):
                return Decision(rule.category_id, CategorySource.RULE, rule.id)
        if mcc_cat:
            return Decision(mcc_cat, CategorySource.MCC)
        return None

    def apply(self, tx: Transaction) -> bool:
        """Setzt die Kategorie, außer sie wurde manuell gesetzt. True, wenn sich etwas ändert."""
        if tx.category_source == CategorySource.MANUAL:
            return False
        d = self.decide(tx)
        new = (d.category_id, d.source) if d else (None, CategorySource.NONE)
        if (tx.category_id, tx.category_source) == new:
            return False
        tx.category_id, tx.category_source = new
        return True


def categorize(session: Session, txs: Iterable[Transaction]) -> int:
    c = Categorizer(session)
    return sum(c.apply(tx) for tx in txs)


def recompute_all(session: Session) -> dict[str, int]:
    """Kategorisiert alle nicht manuell gesetzten Buchungen neu."""
    c = Categorizer(session)
    txs = session.scalars(
        select(Transaction).where(Transaction.category_source != CategorySource.MANUAL)
    ).all()
    changed = sum(c.apply(tx) for tx in txs)
    session.commit()
    return {"checked": len(txs), "changed": changed}


def categorize_uncategorized(session: Session) -> int:
    """Ordnet nur Buchungen ohne Kategorie zu (günstig, z. B. beim Start)."""
    txs = session.scalars(
        select(Transaction).where(Transaction.category_source == CategorySource.NONE)
    ).all()
    changed = categorize(session, txs) if txs else 0
    session.commit()
    return changed


def post_import_hook(session: Session, txs: list[Transaction]) -> None:
    categorize(session, txs)
