"""Nachbildungen von pytr für Tests (kein Netzwerk). Datenstruktur wie echte TR-Antworten,
Inhalte frei erfunden."""

import asyncio
from http.cookiejar import Cookie

import requests


def money(value: float) -> dict:
    return {"currency": "EUR", "value": value, "fractionDigits": 2}


def item(id_: str, ts: str, event_type: str, value: float | None, title="", **kw) -> dict:
    return {
        "id": id_,
        "timestamp": ts,
        "title": title,
        "subtitle": kw.pop("subtitle", None),
        "icon": kw.pop("icon", ""),
        "amount": money(value) if value is not None else None,
        "status": kw.pop("status", "EXECUTED"),
        "eventType": event_type,
        **kw,
    }


def detail(id_: str, rows: dict[str, str]) -> dict:
    return {
        "id": id_,
        "sections": [
            {"type": "header", "title": "Du hast etwas gemacht", "data": {}},
            {
                "type": "table",
                "title": "Übersicht",
                "data": [
                    {"title": k, "detail": {"text": v, "type": "text"}, "style": "plain"}
                    for k, v in rows.items()
                ],
            },
        ],
    }


class FakeWsApi:
    """Simuliert subscribe/recv/unsubscribe der WebSocket-API."""

    def __init__(self, pages: list[list[dict]], details: dict[str, dict], fail_detail=()):
        self.pages = pages
        self.details = details
        self.fail_detail = set(fail_detail)
        self.queue: asyncio.Queue = asyncio.Queue()
        self.subs: dict[str, dict] = {}
        self.counter = 0
        self.detail_requests: list[str] = []
        self.closed = False

    async def _sub(self, payload: dict, response) -> str:
        self.counter += 1
        sid = str(self.counter)
        self.subs[sid] = payload
        await self.queue.put((sid, payload, response))
        return sid

    async def timeline_transactions(self, after=None):
        idx = int(after or 0)
        cursors = {"after": str(idx + 1)} if idx + 1 < len(self.pages) else {}
        return await self._sub(
            {"type": "timelineTransactions", "after": after},
            {"items": self.pages[idx], "cursors": cursors},
        )

    async def timeline_detail_v2(self, tid):
        self.detail_requests.append(tid)
        resp = ("ERROR", tid) if tid in self.fail_detail else self.details.get(tid, {"id": tid})
        return await self._sub({"type": "timelineDetailV2", "id": tid}, resp)

    async def recv(self):
        from pytr.api import TradeRepublicError

        sid, payload, resp = await self.queue.get()
        if isinstance(resp, tuple) and resp[0] == "ERROR":
            raise TradeRepublicError(sid, payload, "kaputt")
        return sid, payload, resp

    async def unsubscribe(self, sid):
        self.subs.pop(sid, None)

    async def close(self):
        self.closed = True


class FakeTrApi:
    """Simuliert pytr.api.TradeRepublicApi für Login/Session."""

    instances: list["FakeTrApi"] = []
    login_error: Exception | None = None
    confirm_error: Exception | None = None
    session_valid = True
    needs_code = False

    def __init__(self, phone, pin):
        self.phone_no, self.pin = phone, pin
        self._websession = requests.Session()
        self.completed_with = "not-called"
        FakeTrApi.instances.append(self)

    @property
    def weblogin_needs_authenticator(self):
        return FakeTrApi.needs_code

    def initiate_weblogin(self):
        if FakeTrApi.login_error:
            raise FakeTrApi.login_error
        return 120

    def complete_weblogin(self, code=None):
        if FakeTrApi.confirm_error:
            raise FakeTrApi.confirm_error
        self.completed_with = code
        self._websession.cookies.set_cookie(
            Cookie(
                0,
                "tr_session",
                "geheim-123",
                None,
                False,
                ".traderepublic.com",
                True,
                True,
                "/",
                True,
                True,
                None,
                False,
                None,
                None,
                {},
            )  # fmt: skip
        )
        self._websession.cookies.set_cookie(
            Cookie(
                0,
                "fremd",
                "x",
                None,
                False,
                ".example.com",
                True,
                True,
                "/",
                True,
                True,
                None,
                False,
                None,
                None,
                {},
            )  # fmt: skip
        )

    def settings(self):
        if not FakeTrApi.session_valid:
            resp = requests.Response()
            resp.status_code = 401
            raise requests.HTTPError(response=resp)
        return {}

    @classmethod
    def reset(cls):
        cls.instances = []
        cls.login_error = cls.confirm_error = None
        cls.session_valid = True
        cls.needs_code = False
