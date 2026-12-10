"""Abruf der Trade-Republic-Timeline über die WebSocket-API (nur lesend)."""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

RECV_TIMEOUT = 30.0
DETAIL_BATCH = 25


@dataclass
class TimelineEvent:
    item: dict[str, Any]  # Eintrag aus timelineTransactions
    detail: dict[str, Any] | None = None  # timelineDetailV2 (Steuern, IBAN, ISIN …)

    @property
    def id(self) -> str:
        return self.item["id"]


@dataclass
class FetchResult:
    events: list[TimelineEvent]
    errors: list[str] = field(default_factory=list)


def parse_ts(value: str) -> datetime:
    """TR-Zeitstempel ('2024-01-31T10:53:45.520+0000') → naive UTC."""
    value = value.replace("Z", "+00:00")
    if len(value) > 5 and value[-5] in "+-" and value[-3] != ":":
        value = value[:-2] + ":" + value[-2:]  # +0000 → +00:00
    return datetime.fromisoformat(value).astimezone(UTC).replace(tzinfo=None)


async def _recv(api):
    return await asyncio.wait_for(api.recv(), RECV_TIMEOUT)


async def fetch_events(
    api,
    since: datetime | None = None,
    known_ids: set[str] | None = None,
    with_details: bool = True,
) -> FetchResult:
    """Holt alle Timeline-Einträge ab `since` (UTC, naive). Für Einträge, die noch nicht in
    `known_ids` sind, werden zusätzlich die Details geladen."""
    from pytr.api import TradeRepublicError

    known_ids = known_ids or set()
    items: dict[str, dict] = {}
    errors: list[str] = []

    try:
        await api.timeline_transactions()
        while True:
            sub_id, sub, resp = await _recv(api)
            if sub.get("type") != "timelineTransactions":
                continue
            await api.unsubscribe(sub_id)
            reached_since = False
            for it in resp.get("items", []):
                if since and parse_ts(it["timestamp"]) < since:
                    reached_since = True
                    break
                items[it["id"]] = it
            after = (resp.get("cursors") or {}).get("after")
            if after and not reached_since:
                await api.timeline_transactions(after)
            else:
                break

        events = {i: TimelineEvent(it) for i, it in items.items()}
        if with_details:
            todo = [i for i in events if i not in known_ids]
            for start in range(0, len(todo), DETAIL_BATCH):
                batch = todo[start : start + DETAIL_BATCH]
                pending = {}
                for tid in batch:
                    pending[await api.timeline_detail_v2(tid)] = tid
                while pending:
                    try:
                        sub_id, sub, resp = await _recv(api)
                    except TradeRepublicError as e:
                        tid = pending.pop(e.subscription_id, None)
                        errors.append(f"Details für {tid} nicht abrufbar: {e.error}")
                        continue
                    tid = pending.pop(sub_id, None)
                    if tid is None:
                        continue
                    await api.unsubscribe(sub_id)
                    events[tid].detail = resp
        return FetchResult(list(events.values()), errors)
    finally:
        await api.close()
