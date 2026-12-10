"""Trade-Republic-Sync: Timeline abrufen → umwandeln → über die Import-Pipeline speichern."""

import asyncio
import hashlib
from collections import Counter
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from finanz.connectors.tr_mapping import (
    SAVEBACK_SUFFIX,
    TIMELINE_TYPES,
    event_to_transactions,
)
from finanz.connectors.tr_session import TrSession
from finanz.connectors.tr_timeline import fetch_events
from finanz.importing.base import AccountHint, ParseResult
from finanz.importing.pipeline import find_account, run_import
from finanz.models import AccountType, Bank, ImportRun, Source, Transaction

# Gleiches Konto wie beim CSV-Import (siehe trade_republic_csv.py)
TR_ACCOUNT = AccountHint(bank=Bank.TRADE_REPUBLIC, name="Trade Republic", type=AccountType.GIRO)
# So weit vor dem letzten Sync wird erneut abgerufen (verspätete Buchungen, Erstattungen)
OVERLAP = timedelta(days=14)


def build_result(events, fetch_errors: list[str] | None = None) -> ParseResult:
    txs, warnings, skipped = [], list(fetch_errors or []), 0
    unknown: Counter[str] = Counter()
    for ev in events:
        mapped, warning = event_to_transactions(ev)
        if warning:
            unknown[warning] += 1
        if not mapped:
            skipped += 1
        txs.extend(mapped)
    warnings += [f"{w} ({n}×)" for w, n in sorted(unknown.items())]
    return ParseResult(account=TR_ACCOUNT, transactions=txs, warnings=warnings)


def remap_known_types(db: Session) -> int:
    """Buchungen, die mit einem damals unbekannten Timeline-Typ gespeichert wurden, auf den
    inzwischen bekannten CSV-Typ umstellen. Gibt die Anzahl geänderter Buchungen zurück."""
    changed = 0
    for event_type, raw_type in TIMELINE_TYPES.items():
        if raw_type.startswith("__") or raw_type == event_type:
            continue  # Trades hängen vom Vorzeichen ab; gleichnamige Typen sind schon richtig
        res = db.execute(
            update(Transaction)
            .where(Transaction.api_id.is_not(None), Transaction.raw_type == event_type)
            .values(raw_type=raw_type)
        )
        changed += res.rowcount or 0
    if changed:
        db.commit()
    return changed


def repair_saveback(db: Session) -> int:
    """Frühere Versionen speicherten Saveback nur als Gutschrift (+X) unter der Timeline-ID.
    Richtig sind zwei Buchungen: Gutschrift (<id>:saveback, +X) und Kauf (<id>, −X).
    Idempotent; gibt die Anzahl reparierter Einträge zurück."""
    old = db.scalars(
        select(Transaction).where(
            Transaction.raw_type == "BENEFITS_SAVEBACK",
            Transaction.api_id.is_not(None),
            Transaction.api_id.not_like(f"%{SAVEBACK_SUFFIX}"),
            Transaction.external_id.is_(None),
        )
    ).all()
    for credit in old:
        buy_id = credit.api_id
        credit.api_id = f"{buy_id}{SAVEBACK_SUFFIX}"
        db.flush()
        item = (credit.raw_json or {}).get("item") or {}
        db.add(
            Transaction(
                account_id=credit.account_id,
                booking_date=credit.booking_date,
                booked_at=credit.booked_at,
                amount_cents=-abs(credit.amount_cents),
                currency=credit.currency,
                counterparty=(item.get("title") or "").strip() or None,
                purpose=credit.purpose,
                raw_type="BUY",
                source=credit.source,
                api_id=buy_id,
                import_hash=hashlib.sha256(f"repair-saveback|{buy_id}".encode()).hexdigest(),
                import_run_id=credit.import_run_id,
                raw_json=credit.raw_json,
            )
        )
    if old:
        db.commit()
    return len(old)


def sync_trade_republic(db: Session, tr: TrSession, full: bool = False) -> ImportRun:
    """Erster Sync (oder full=True): komplette Historie. Danach nur Neues ab letztem Sync."""
    remap_known_types(db)
    repair_saveback(db)
    account = find_account(db, TR_ACCOUNT)
    since, known = None, set()
    if account is not None:
        known = set(
            db.scalars(
                select(Transaction.api_id).where(
                    Transaction.account_id == account.id, Transaction.api_id.is_not(None)
                )
            )
        )
        last = db.scalar(
            select(func.max(Transaction.booked_at)).where(
                Transaction.account_id == account.id, Transaction.api_id.is_not(None)
            )
        )
        if last and not full:
            since = last - OVERLAP
    fetched = asyncio.run(fetch_events(tr.api(), since=since, known_ids=known))
    return run_import(db, build_result(fetched.events, fetched.errors), Source.API)
