"""S-11: Die App darf nur mit der Allowlist (Trade Republic) und dem eigenen Rechner sprechen.

Kein Test hier braucht echtes Netzwerk: Die Sperre greift vor DNS bzw. Verbindungsaufbau.
"""

import asyncio
import logging
import socket
import urllib.request

import pytest
import requests

from finanz import config, netguard
from finanz.netguard import BlockedConnectionError


@pytest.fixture
def guard():
    netguard.install()
    yield
    netguard.uninstall()


FOREIGN = ["example.com", "api.github.com", "www.google-analytics.com", "traderepublic.com.evil.io"]


@pytest.mark.parametrize("host", FOREIGN)
def test_dns_for_foreign_host_is_blocked(guard, host) -> None:
    with pytest.raises(BlockedConnectionError):
        socket.getaddrinfo(host, 443)


def test_plain_socket_to_foreign_host_fails(guard) -> None:
    with pytest.raises(BlockedConnectionError):
        socket.create_connection(("example.com", 80), timeout=1)


def test_direct_ip_connection_is_blocked(guard) -> None:
    for ip in ("93.184.215.14", "1.1.1.1", "2606:4700:4700::1111"):
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        with socket.socket(family, socket.SOCK_STREAM) as s, pytest.raises(BlockedConnectionError):
            s.connect((ip, 443))


def test_requests_and_urllib_are_blocked(guard) -> None:
    with pytest.raises(requests.exceptions.ConnectionError):
        requests.get("https://example.com", timeout=1)
    with pytest.raises((BlockedConnectionError, urllib.error.URLError)):
        urllib.request.urlopen("https://example.com", timeout=1)  # noqa: S310


def test_asyncio_and_websockets_are_blocked(guard) -> None:
    async def go():
        await asyncio.open_connection("example.com", 443)

    with pytest.raises(BlockedConnectionError):
        asyncio.run(go())


def test_curl_cffi_is_blocked(guard) -> None:
    from curl_cffi import requests as cffi

    with pytest.raises(BlockedConnectionError):
        cffi.Session().get("https://example.com")


def test_blocked_attempts_are_logged(guard, caplog) -> None:
    with caplog.at_level(logging.WARNING, logger="finanz.netguard"):
        with pytest.raises(BlockedConnectionError):
            socket.getaddrinfo("tracker.example.net", 443)
    assert "tracker.example.net:443" in caplog.text
    assert netguard.blocked_attempts()[-1].target == "tracker.example.net:443"


def test_localhost_still_works(guard) -> None:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        with socket.create_connection(("localhost", port), timeout=1):
            conn, _ = server.accept()
            conn.close()


@pytest.mark.parametrize("address", ["0.0.0.0", "", "192.168.1.10"])  # noqa: S104
def test_server_cannot_listen_on_network(guard, address) -> None:
    with socket.socket() as s, pytest.raises(BlockedConnectionError):
        s.bind((address, 0))


def test_allowlist_is_only_trade_republic() -> None:
    assert netguard.ALLOWED_HOSTS == {"api.traderepublic.com", "app.traderepublic.com"}
    assert netguard.is_allowed_host("API.TradeRepublic.com.")
    assert not netguard.is_allowed_host("traderepublic.com")
    assert not netguard.is_allowed_host("evil-api.traderepublic.com")
    assert netguard.is_allowed_host("::1") and netguard.is_allowed_host("127.0.0.5")


def test_ip_of_allowed_host_may_connect(guard) -> None:
    """Aufgelöste IPs erlaubter Hosts sind freigegeben, andere IPs nicht (ohne echtes DNS)."""
    fake = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.7", 443))]
    saved = dict(netguard._originals)
    netguard._originals["getaddrinfo"] = lambda *a, **k: fake
    netguard._originals["connect"] = lambda self, addr: None
    try:
        assert socket.getaddrinfo("api.traderepublic.com", 443) == fake
        with socket.socket() as s:
            s.connect(("203.0.113.7", 443))  # erlaubt
            with pytest.raises(BlockedConnectionError):
                s.connect(("203.0.113.8", 443))
    finally:
        netguard._originals.update(saved)


def test_install_is_idempotent_and_uninstall_restores() -> None:
    original = socket.getaddrinfo
    netguard.install()
    netguard.install()
    assert socket.getaddrinfo is not original
    netguard.uninstall()
    assert socket.getaddrinfo is original and not netguard.is_installed()


# --- Server-Konfiguration --------------------------------------------------------------


def test_server_binds_only_to_localhost(monkeypatch) -> None:
    from finanz import main

    calls = {}
    monkeypatch.setattr(main.uvicorn, "run", lambda *a, **kw: calls.update(kw))
    monkeypatch.setattr(main.webbrowser, "open", lambda url: calls.update(url=url))
    try:
        main.run()
    finally:
        netguard.uninstall()
    assert config.HOST == "127.0.0.1"
    assert calls["host"] == "127.0.0.1" and calls["url"].startswith("http://127.0.0.1:")


def test_real_app_start_activates_guard(monkeypatch, tmp_path, db_key) -> None:
    from fastapi.testclient import TestClient

    from finanz import db as dbmod
    from finanz.main import create_app

    real_init = dbmod.init_database
    monkeypatch.setattr("finanz.main.init_database", lambda: real_init(tmp_path, key=db_key))
    try:
        with TestClient(create_app()) as client:
            info = client.get("/api/privacy").json()
            assert info["guard_active"] is True
            assert info["allowed_hosts"] == ["api.traderepublic.com", "app.traderepublic.com"]
            assert info["server"].startswith("127.0.0.1:")
            with pytest.raises(BlockedConnectionError):
                socket.getaddrinfo("example.com", 80)
            assert client.get("/api/privacy").json()["blocked"][0]["target"] == "example.com:80"
    finally:
        netguard.uninstall()


def test_cli_activates_guard(monkeypatch) -> None:
    from finanz.connectors import tr_cli

    monkeypatch.setattr("sys.argv", ["finanz-tr", "status"])
    session = type("S", (), {"resume": lambda s: None, "state": "logged_out"})
    monkeypatch.setattr(tr_cli, "TrSession", session)
    try:
        try:
            tr_cli.main()
        except Exception:  # noqa: S110 – nur interessant, ob die Sperre aktiv wurde
            pass
        assert netguard.is_installed()
    finally:
        netguard.uninstall()
