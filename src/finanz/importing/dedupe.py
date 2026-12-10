"""Duplikaterkennung.

Jede Transaktion bekommt einen inhaltlichen Hash:
    sha256(account_id | buchungstag | betrag | gegenpartei | zweck | laufindex)
Der Laufindex zählt identische Buchungen (gleicher Tag, Betrag, Text) innerhalb einer
Lieferung durch – so bleiben z. B. zwei gleiche Bäckereikäufe am selben Tag zwei Buchungen,
werden beim erneuten Import derselben Datei aber wiedererkannt.

Zusätzlich gilt eine Buchung als Duplikat, wenn ihre `external_id` (z. B. TR-transaction_id)
für dieses Konto schon existiert.
"""

import hashlib
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence

from finanz.importing.base import NormalizedTransaction

_WS = re.compile(r"\s+")


def normalize_text(value: str | None) -> str:
    if not value:
        return ""
    value = unicodedata.normalize("NFKC", value).casefold()
    return _WS.sub(" ", value).strip()


def _base_key(account_id: int, tx: NormalizedTransaction) -> str:
    return "|".join(
        [
            str(account_id),
            tx.booking_date.isoformat(),
            str(tx.amount_cents),
            normalize_text(tx.counterparty),
            normalize_text(tx.purpose),
        ]
    )


def compute_hashes(account_id: int, txs: Sequence[NormalizedTransaction]) -> list[str]:
    """Hash je Transaktion, in Eingabereihenfolge."""
    seen: Counter[str] = Counter()
    hashes = []
    for tx in txs:
        base = _base_key(account_id, tx)
        index = seen[base]
        seen[base] += 1
        hashes.append(hashlib.sha256(f"{base}|{index}".encode()).hexdigest())
    return hashes
