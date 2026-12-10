"""Import-Ablauf: Konto finden/anlegen → Duplikate erkennen → speichern → Hooks.

Duplikaterkennung in drei Stufen (je Konto):
1. gleiche `external_id` (Datei-Export) oder gleiche `api_id` (Live-Abruf)
2. gleicher Inhalts-Hash (siehe dedupe.py)
3. Quellenübergreifend (CSV ↔ API): Beide Quellen derselben Bank haben unterschiedliche IDs,
   Zeitstempel und Händlerschreibweisen. Hat eine neue Buchung nur eine API-ID, wird sie einer
   vorhandenen Buchung ohne API-ID (aber mit Export-ID) mit gleicher Kontowirkung und
   Buchungstag ±MATCH_WINDOW_DAYS zugeordnet – und umgekehrt. Die vorhandene Buchung wird
   dann ergänzt statt doppelt angelegt.
4. Gruppen bei Wertpapieren: Eine Order kann in einer Quelle eine Buchung sein, in der anderen
   mehrere (Teilausführungen, IPO = Vorauszahlung + Erstattung + Zuteilung). Gleiche ISIN,
   Buchungstag ±GROUP_WINDOW_DAYS und Summe der Kontowirkung gleich → zusammengeführt.
   Die Variante mit Export-ID (CSV) bleibt bestehen, weil sie detaillierter ist.
"""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from finanz.importing.base import AccountHint, NormalizedTransaction, ParseResult
from finanz.importing.dedupe import compute_hashes
from finanz.models import Account, ImportRun, Source, Transaction

MATCH_WINDOW_DAYS = 4
GROUP_WINDOW_DAYS = 10
MAX_GROUP_SIZE = 5

PostImportHook = Callable[[Session, list[Transaction]], None]

# Wird nach jedem erfolgreichen Import mit den neuen und ergänzten Transaktionen aufgerufen
# (z. B. Kategorisierung aus S-08). Registrierung über register_post_import_hook.
_post_import_hooks: list[PostImportHook] = []


def register_post_import_hook(hook: PostImportHook) -> None:
    if hook not in _post_import_hooks:
        _post_import_hooks.append(hook)


def unregister_post_import_hook(hook: PostImportHook) -> None:
    if hook in _post_import_hooks:
        _post_import_hooks.remove(hook)


@dataclass
class ImportPlan:
    account: Account | None  # None = Konto existiert noch nicht
    new: list[tuple[NormalizedTransaction, str]]  # (Transaktion, import_hash)
    n_dupes: int
    merges: list[tuple[int, NormalizedTransaction]] = field(default_factory=list)  # (tx_id, neu)
    replaces: list[int] = field(default_factory=list)  # durch CSV-Gruppe ersetzte API-Buchungen
    n_group_inserted: int = 0  # davon in `new` enthaltene CSV-Buchungen (zählen nicht als neu)
    warnings: list[str] = field(default_factory=list)

    @property
    def date_range(self) -> tuple[date, date] | None:
        if not self.new:
            return None
        dates = [tx.booking_date for tx, _ in self.new]
        return min(dates), max(dates)


def find_account(session: Session, hint: AccountHint) -> Account | None:
    if hint.iban:
        acc = session.scalar(select(Account).where(Account.iban == hint.iban))
        if acc:
            return acc
    return session.scalar(
        select(Account)
        .where(Account.bank == hint.bank, Account.iban.is_(None), Account.name == hint.name)
        .order_by(Account.id)
    )


def get_or_create_account(session: Session, hint: AccountHint) -> Account:
    acc = find_account(session, hint)
    if acc is None:
        acc = Account(
            bank=hint.bank,
            name=hint.name,
            iban=hint.iban,
            type=hint.type,
            currency=hint.currency,
        )
        session.add(acc)
        session.flush()
    return acc


@dataclass
class _Existing:
    id: int
    booking_date: date
    net_cents: int
    has_external: bool
    has_api: bool
    symbol: str | None = None
    api_id: str | None = None


def _net(tx: NormalizedTransaction) -> int:
    return tx.amount_cents + tx.fee_cents + tx.tax_cents


def _find_cross_source(
    tx: NormalizedTransaction, candidates: list[_Existing], claimed: set[int]
) -> _Existing | None:
    """Passendes Gegenstück aus der anderen Quelle (CSV ↔ API), sonst None."""
    if tx.api_id and not tx.external_id:
        want = lambda e: e.has_external and not e.has_api  # noqa: E731
    elif tx.external_id and not tx.api_id:
        want = lambda e: e.has_api and not e.has_external  # noqa: E731
    else:
        return None
    net = _net(tx)
    best: tuple[int, int, _Existing] | None = None
    for e in candidates:
        if e.id in claimed or e.net_cents != net or not want(e):
            continue
        dist = abs((e.booking_date - tx.booking_date).days)
        if dist <= MATCH_WINDOW_DAYS and (best is None or (dist, e.id) < best[:2]):
            best = (dist, e.id, e)
    return best[2] if best else None


def plan_import(
    session: Session, result: ParseResult, account: Account | None = None
) -> ImportPlan:
    """Ermittelt, was neu ist und was zusammengeführt wird – ohne zu schreiben (Vorschau)."""
    account = account or find_account(session, result.account)
    known_hashes: set[str] = set()
    known_ext: set[str] = set()
    known_api: set[str] = set()
    candidates: list[_Existing] = []
    account_id = 0
    if account is not None:
        account_id = account.id
        rows = session.execute(
            select(
                Transaction.id,
                Transaction.booking_date,
                Transaction.amount_cents + Transaction.fee_cents + Transaction.tax_cents,
                Transaction.import_hash,
                Transaction.external_id,
                Transaction.api_id,
                Transaction.symbol,
            ).where(Transaction.account_id == account_id)
        )
        for tid, bdate, net, h, ext, api, symbol in rows:
            known_hashes.add(h)
            if ext:
                known_ext.add(ext)
            if api:
                known_api.add(api)
            candidates.append(_Existing(tid, bdate, net, bool(ext), bool(api), symbol, api))

    new: list[tuple[NormalizedTransaction, str]] = []
    merges: list[tuple[int, NormalizedTransaction]] = []
    claimed: set[int] = set()
    dupes = 0
    for tx, h in zip(
        result.transactions, compute_hashes(account_id, result.transactions), strict=True
    ):
        if (
            (tx.external_id and tx.external_id in known_ext)
            or (tx.api_id and tx.api_id in known_api)
            or h in known_hashes
        ):
            dupes += 1
            continue
        match = _find_cross_source(tx, candidates, claimed)
        if match is not None:
            claimed.add(match.id)
            merges.append((match.id, tx))
            dupes += 1
        else:
            new.append((tx, h))
            known_hashes.add(h)
        if tx.external_id:
            known_ext.add(tx.external_id)
        if tx.api_id:
            known_api.add(tx.api_id)
    plan = ImportPlan(
        account=account, new=new, n_dupes=dupes, merges=merges, warnings=list(result.warnings)
    )
    _group_matches(plan, candidates, claimed)
    return plan


def _subset_with_sum(items: list, target: int, value) -> list | None:
    """Größte Teilmenge (2..MAX_GROUP_SIZE Elemente) mit Summe == target, sonst None."""
    from itertools import combinations

    for size in range(min(len(items), MAX_GROUP_SIZE), 1, -1):
        for combo in combinations(items, size):
            if sum(value(x) for x in combo) == target:
                return list(combo)
    return None


def _near(a: date, b: date) -> bool:
    return abs((a - b).days) <= GROUP_WINDOW_DAYS


def _group_matches(plan: ImportPlan, candidates: list[_Existing], claimed: set[int]) -> None:
    """Stufe 4: Order = eine Buchung in einer Quelle, mehrere in der anderen."""
    # a) Neue API-Buchung ↔ mehrere vorhandene CSV-Buchungen
    for tx, h in list(plan.new):
        if not (tx.symbol and tx.api_id and not tx.external_id):
            continue
        pool = [
            e
            for e in candidates
            if e.id not in claimed and e.symbol == tx.symbol and e.has_external and not e.has_api
            and _near(e.booking_date, tx.booking_date)
        ]  # fmt: skip
        group = _subset_with_sum(pool, _net(tx), lambda e: e.net_cents)
        if group:
            plan.new.remove((tx, h))
            for i, e in enumerate(sorted(group, key=lambda e: (e.booking_date, e.id))):
                claimed.add(e.id)
                plan.merges.append((e.id, replace(tx, api_id=_group_id(tx.api_id, i))))
            plan.n_dupes += 1

    # b) Mehrere neue CSV-Buchungen ↔ eine vorhandene API-Buchung (wird durch die CSV ersetzt)
    for e in candidates:
        if e.id in claimed or not (e.symbol and e.has_api and not e.has_external):
            continue
        pool = [
            (tx, h)
            for tx, h in plan.new
            if tx.symbol == e.symbol and tx.external_id and not tx.api_id
            and _near(tx.booking_date, e.booking_date)
        ]  # fmt: skip
        group = _subset_with_sum(pool, e.net_cents, lambda p: _net(p[0]))
        if not group:
            continue
        claimed.add(e.id)
        plan.replaces.append(e.id)
        api_id = e.api_id
        for i, (tx, h) in enumerate(
            sorted(group, key=lambda p: (p[0].booking_date, str(p[0].external_id)))
        ):
            idx = plan.new.index((tx, h))
            plan.new[idx] = (replace(tx, api_id=_group_id(api_id, i)), h)
        plan.n_dupes += len(group)
        plan.n_group_inserted += len(group)


def _group_id(api_id: str | None, index: int) -> str | None:
    """Erste Buchung einer Gruppe trägt die API-ID, weitere <id>#2, <id>#3 …"""
    if api_id is None or index == 0:
        return api_id
    return f"{api_id}#{index + 1}"


def _merge(existing: Transaction, tx: NormalizedTransaction, source: Source) -> None:
    """Ergänzt eine vorhandene Buchung um Daten der anderen Quelle.

    Der Datei-Export (CSV) ist für Beträge und Buchungstag maßgeblich (Brutto/Gebühr/Steuer
    getrennt, echtes Buchungsdatum); alle anderen Felder werden nur ergänzt, wenn sie fehlen.
    """
    existing.external_id = existing.external_id or tx.external_id
    existing.api_id = existing.api_id or tx.api_id
    if source is Source.CSV:
        existing.booking_date = tx.booking_date
        existing.amount_cents = tx.amount_cents
        existing.fee_cents = tx.fee_cents
        existing.tax_cents = tx.tax_cents
    for attr in (
        "counterparty_iban",
        "mcc_code",
        "symbol",
        "shares",
        "original_amount_cents",
        "original_currency",
        "fx_rate",
        "value_date",
        "booked_at",
        "purpose",
        "counterparty",
    ):
        if getattr(existing, attr) in (None, "") and getattr(tx, attr) not in (None, ""):
            setattr(existing, attr, getattr(tx, attr))


def _to_model(tx: NormalizedTransaction, h: str, account: Account, run: ImportRun, source: Source):
    return Transaction(
        account_id=account.id,
        booking_date=tx.booking_date,
        value_date=tx.value_date,
        booked_at=tx.booked_at,
        amount_cents=tx.amount_cents,
        fee_cents=tx.fee_cents,
        tax_cents=tx.tax_cents,
        currency=tx.currency,
        original_amount_cents=tx.original_amount_cents,
        original_currency=tx.original_currency,
        fx_rate=tx.fx_rate,
        counterparty=tx.counterparty,
        counterparty_iban=tx.counterparty_iban,
        purpose=tx.purpose,
        raw_type=tx.raw_type,
        mcc_code=tx.mcc_code,
        symbol=tx.symbol,
        shares=tx.shares,
        source=source,
        external_id=tx.external_id,
        api_id=tx.api_id,
        import_hash=h,
        import_run_id=run.id,
        raw_json=tx.raw,
    )


def run_import(
    session: Session,
    result: ParseResult,
    source: Source,
    filename: str | None = None,
) -> ImportRun:
    """Importiert und committet. Bei Fehlern wird nichts übernommen, der Lauf aber mit
    `error` protokolliert und der Fehler weitergereicht."""
    account = get_or_create_account(session, result.account)
    run = ImportRun(account_id=account.id, source=source, filename=filename)
    session.add(run)
    session.commit()
    run_id, account_id = run.id, account.id

    try:
        plan = plan_import(session, result, account)
        for tx_id in plan.replaces:  # erst löschen (gibt api_id frei), dann einfügen
            session.delete(session.get(Transaction, tx_id))
        session.flush()
        created = [_to_model(tx, h, account, run, source) for tx, h in plan.new]
        session.add_all(created)
        merged = []
        for tx_id, tx in plan.merges:
            existing = session.get(Transaction, tx_id)
            _merge(existing, tx, source)
            merged.append(existing)
        session.flush()
        for hook in list(_post_import_hooks):
            hook(session, created + merged)  # zusammengeführte haben ggf. neue Felder (MCC)
        run.n_new = len(created) - plan.n_group_inserted
        run.n_dupes = plan.n_dupes
        run.n_merged = len(plan.merges) + plan.n_group_inserted
        run.warnings = plan.warnings or None
        run.finished_at = datetime.now(UTC).replace(tzinfo=None)
        session.commit()
        return run
    except Exception as e:
        session.rollback()
        failed = session.get(ImportRun, run_id) or ImportRun(account_id=account_id, source=source)
        failed.error = f"{type(e).__name__}: {e}"
        failed.finished_at = datetime.now(UTC).replace(tzinfo=None)
        session.add(failed)
        session.commit()
        raise
