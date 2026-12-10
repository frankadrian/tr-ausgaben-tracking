"""HTTP-Endpunkte für Kategorisierung: Regeln, eigene Konten, Neuberechnung, manuelle Zuordnung."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from finanz.categorize import (
    OWN_IBANS,
    OWN_NAMES,
    USER_RULE_PRIORITY,
    Categorizer,
    compile_rule,
    get_setting,
    normalize,
    normalize_iban,
    recompute_all,
    set_setting,
    validate_rule,
)
from finanz.models import (
    Category,
    CategorySource,
    Rule,
    RuleField,
    RuleOperator,
    Transaction,
)

router = APIRouter(prefix="/api", tags=["kategorisierung"])


def get_db(request: Request):
    with Session(request.app.state.engine) as session:
        yield session


DbDep = Annotated[Session, Depends(get_db)]


# --- Modelle -------------------------------------------------------------------


class RuleIn(BaseModel):
    field: RuleField = RuleField.COUNTERPARTY
    operator: RuleOperator = RuleOperator.CONTAINS
    value: str = Field(max_length=500)
    category_id: int
    priority: int = USER_RULE_PRIORITY
    amount_min_cents: int | None = None
    amount_max_cents: int | None = None


class RulePatch(BaseModel):
    enabled: bool | None = None
    category_id: int | None = None
    priority: int | None = None
    value: str | None = Field(default=None, max_length=500)


class RuleOut(RuleIn):
    id: int
    is_system: bool
    enabled: bool
    category: str


class SampleTx(BaseModel):
    id: int
    booking_date: date
    counterparty: str | None
    net_cents: int
    category: str | None


class RuleTestOut(BaseModel):
    n_matches: int
    n_would_change: int
    samples: list[SampleTx]


class OwnAccounts(BaseModel):
    ibans: list[str] = []
    names: list[str] = []


class UncategorizedGroup(BaseModel):
    counterparty: str | None
    count: int
    sum_cents: int
    last_date: date
    raw_types: list[str]
    mcc_codes: list[str]


class Stats(BaseModel):
    total: int
    by_source: dict[str, int]
    uncategorized: int
    uncategorized_sum_cents: int


class CategoryAssign(BaseModel):
    category_id: int | None


class RuleSuggestion(BaseModel):
    field: RuleField
    operator: RuleOperator
    value: str
    category_id: int
    n_similar: int  # weitere, nicht manuell gesetzte Buchungen, die die Regel träfe


class AssignOut(BaseModel):
    id: int
    category_id: int | None
    category_source: CategorySource
    suggestion: RuleSuggestion | None


# --- Hilfen --------------------------------------------------------------------


def _paths(db: Session) -> dict[int, str]:
    cats = {c.id: c for c in db.scalars(select(Category))}
    return {
        cid: f"{cats[c.parent_id].name} / {c.name}" if c.parent_id in cats else c.name
        for cid, c in cats.items()
    }


def _rule_out(r: Rule, paths: dict[int, str]) -> RuleOut:
    return RuleOut(
        id=r.id,
        field=r.field,
        operator=r.operator,
        value=r.value,
        category_id=r.category_id,
        priority=r.priority,
        amount_min_cents=r.amount_min_cents,
        amount_max_cents=r.amount_max_cents,
        is_system=r.is_system,
        enabled=r.enabled,
        category=paths.get(r.category_id, "?"),
    )


def _check(db: Session, rule: RuleIn | Rule) -> None:
    if db.get(Category, rule.category_id) is None:
        raise HTTPException(400, "Unbekannte Kategorie")
    try:
        validate_rule(rule.field, rule.operator, rule.value)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    lo, hi = rule.amount_min_cents, rule.amount_max_cents
    if lo is not None and hi is not None and lo > hi:
        raise HTTPException(422, "Mindestbetrag ist größer als Höchstbetrag")


def _non_manual(db: Session) -> list[Transaction]:
    return db.scalars(
        select(Transaction).where(Transaction.category_source != CategorySource.MANUAL)
    ).all()


# --- Regeln --------------------------------------------------------------------


@router.get("/rules")
def list_rules(db: DbDep) -> list[RuleOut]:
    paths = _paths(db)
    rules = db.scalars(select(Rule).order_by(Rule.is_system, Rule.priority, Rule.id))
    return [_rule_out(r, paths) for r in rules]


@router.post("/rules/test")
def test_rule(db: DbDep, body: RuleIn) -> RuleTestOut:
    """Wie viele Buchungen träfe die Regel – ohne zu speichern."""
    _check(db, body)
    candidate = compile_rule(Rule(id=0, is_system=False, **body.model_dump()))
    paths = _paths(db)
    hits = [
        t
        for t in db.scalars(select(Transaction).order_by(Transaction.booking_date.desc()))
        if candidate.match(t)
    ]
    changing = [
        t
        for t in hits
        if t.category_source != CategorySource.MANUAL and t.category_id != body.category_id
    ]
    return RuleTestOut(
        n_matches=len(hits),
        n_would_change=len(changing),
        samples=[
            SampleTx(
                id=t.id,
                booking_date=t.booking_date,
                counterparty=t.counterparty,
                net_cents=t.net_cents,
                category=paths.get(t.category_id) if t.category_id else None,
            )
            for t in hits[:8]
        ],
    )


@router.post("/rules", status_code=201)
def create_rule(db: DbDep, body: RuleIn) -> dict:
    _check(db, body)
    rule = Rule(is_system=False, **body.model_dump())
    db.add(rule)
    db.commit()
    result = recompute_all(db)
    return {"rule": _rule_out(rule, _paths(db)), "changed": result["changed"]}


@router.patch("/rules/{rule_id}")
def update_rule(db: DbDep, rule_id: int, body: RulePatch) -> dict:
    rule = db.get(Rule, rule_id)
    if rule is None:
        raise HTTPException(404, "Regel nicht gefunden")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(rule, k, v)
    _check(db, rule)
    db.commit()
    result = recompute_all(db)
    return {"rule": _rule_out(rule, _paths(db)), "changed": result["changed"]}


@router.delete("/rules/{rule_id}")
def delete_rule(db: DbDep, rule_id: int) -> dict:
    rule = db.get(Rule, rule_id)
    if rule is None:
        raise HTTPException(404, "Regel nicht gefunden")
    if rule.is_system:
        raise HTTPException(400, "Mitgelieferte Regeln können nur deaktiviert werden")
    db.delete(rule)
    db.commit()
    return {"changed": recompute_all(db)["changed"]}


# --- Neuberechnung, Statistik, Ohne Kategorie ------------------------------------


@router.post("/categorize/recompute")
def recompute(db: DbDep) -> dict[str, int]:
    return recompute_all(db)


@router.get("/categorize/stats")
def stats(db: DbDep) -> Stats:
    by_source = dict(
        db.execute(
            select(Transaction.category_source, func.count()).group_by(Transaction.category_source)
        ).all()
    )
    unc_n, unc_sum = db.execute(
        select(
            func.count(),
            func.coalesce(
                func.sum(Transaction.amount_cents + Transaction.fee_cents + Transaction.tax_cents),
                0,
            ),
        ).where(Transaction.category_id.is_(None))
    ).one()
    return Stats(
        total=sum(by_source.values()),
        by_source={str(k): v for k, v in by_source.items()},
        uncategorized=unc_n,
        uncategorized_sum_cents=unc_sum,
    )


@router.get("/categorize/uncategorized")
def uncategorized(db: DbDep, limit: int = 50) -> list[UncategorizedGroup]:
    """Buchungen ohne Kategorie, gruppiert nach Gegenpartei, größte Summe zuerst."""
    groups: dict[str, dict] = {}
    for t in db.scalars(select(Transaction).where(Transaction.category_id.is_(None))):
        key = normalize(t.counterparty)
        g = groups.setdefault(
            key,
            {
                "counterparty": t.counterparty,
                "count": 0,
                "sum_cents": 0,
                "last_date": t.booking_date,
                "raw_types": set(),
                "mcc_codes": set(),
            },
        )
        g["count"] += 1
        g["sum_cents"] += t.net_cents
        g["last_date"] = max(g["last_date"], t.booking_date)
        if t.raw_type:
            g["raw_types"].add(t.raw_type)
        if t.mcc_code:
            g["mcc_codes"].add(t.mcc_code)
    ordered = sorted(groups.values(), key=lambda g: (-abs(g["sum_cents"]), -g["count"]))
    return [
        UncategorizedGroup(
            **{**g, "raw_types": sorted(g["raw_types"]), "mcc_codes": sorted(g["mcc_codes"])}
        )
        for g in ordered[: min(limit, 500)]
    ]


# --- Eigene Konten ---------------------------------------------------------------


@router.get("/settings/own-accounts")
def get_own_accounts(db: DbDep) -> OwnAccounts:
    return OwnAccounts(ibans=get_setting(db, OWN_IBANS, []), names=get_setting(db, OWN_NAMES, []))


@router.put("/settings/own-accounts")
def put_own_accounts(db: DbDep, body: OwnAccounts) -> dict:
    ibans = sorted({normalize_iban(i) for i in body.ibans if i.strip()})
    for iban in ibans:
        if not (15 <= len(iban) <= 34 and iban[:2].isalpha() and iban[2:4].isdigit()):
            raise HTTPException(422, f"'{iban}' sieht nicht wie eine IBAN aus")
    names = sorted({" ".join(n.split()) for n in body.names if n.strip()})
    set_setting(db, OWN_IBANS, ibans)
    set_setting(db, OWN_NAMES, names)
    db.commit()
    return {"own": OwnAccounts(ibans=ibans, names=names), **recompute_all(db)}


# --- Manuelle Zuordnung einer Buchung ---------------------------------------------


@router.put("/transactions/{tx_id}/category")
def assign_category(db: DbDep, tx_id: int, body: CategoryAssign) -> AssignOut:
    """Manuell setzen (wird nie automatisch überschrieben). `category_id=None` gibt die
    Buchung wieder für die automatische Zuordnung frei. Liefert einen Regelvorschlag."""
    tx = db.get(Transaction, tx_id)
    if tx is None:
        raise HTTPException(404, "Buchung nicht gefunden")
    suggestion = None
    if body.category_id is None:
        tx.category_source = CategorySource.NONE
        Categorizer(db).apply(tx)
    else:
        if db.get(Category, body.category_id) is None:
            raise HTTPException(400, "Unbekannte Kategorie")
        tx.category_id, tx.category_source = body.category_id, CategorySource.MANUAL
        who = normalize(tx.counterparty)
        if who:
            n_similar = sum(
                1 for t in _non_manual(db) if t.id != tx.id and normalize(t.counterparty) == who
            )
            suggestion = RuleSuggestion(
                field=RuleField.COUNTERPARTY,
                operator=RuleOperator.EQUALS,
                value=tx.counterparty or "",
                category_id=body.category_id,
                n_similar=n_similar,
            )
    db.commit()
    return AssignOut(
        id=tx.id,
        category_id=tx.category_id,
        category_source=tx.category_source,
        suggestion=suggestion,
    )
