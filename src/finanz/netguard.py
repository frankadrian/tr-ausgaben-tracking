"""Netzwerk-Sperre: Die App darf nur mit den Hosts auf der Allowlist sprechen.

Alles andere wird im Prozess blockiert und protokolliert – unabhängig davon, welche
Bibliothek die Verbindung versucht:

- DNS-Auflösung (`socket.getaddrinfo`): nur Hosts der Allowlist und der eigene Rechner.
  Deckt `requests`, `urllib`, `websockets`/asyncio und alles ab, was Python-Sockets nutzt.
- Verbindungsaufbau (`socket.connect`): nur zu IP-Adressen, die aus einem erlaubten Host
  aufgelöst wurden, oder zu Loopback. Fängt direkte IP-Verbindungen ab.
- Lauschen (`socket.bind`): nur auf Loopback – der Server ist nie im Netzwerk erreichbar.
- `curl_cffi` (native Bibliothek, umgeht Python-Sockets; pytr nutzt sie nur für den alten
  WAF-Login, den wir nicht verwenden): Anfragen werden vorab auf die Allowlist geprüft.

Phase 1: nur Trade Republic. ING/DKB (FinTS) kommen in Phase 2 dazu.
"""

import ipaddress
import logging
import socket
import threading
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

log = logging.getLogger("finanz.netguard")

# Hosts, mit denen die App sprechen darf (exakt, keine Wildcards)
ALLOWED_HOSTS: frozenset[str] = frozenset(
    {
        "api.traderepublic.com",  # Login (v2) und WebSocket-Datenabruf
        "app.traderepublic.com",  # Web-Login-Seite (Referer/Origin des Logins)
    }
)
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "ip6-localhost"})


class BlockedConnectionError(ConnectionRefusedError):
    """Verbindung zu einem Host außerhalb der Allowlist."""


@dataclass(frozen=True)
class Blocked:
    at: datetime
    target: str
    via: str


_lock = threading.Lock()
_allowed_ips: set[str] = set()
_blocked: deque[Blocked] = deque(maxlen=100)
_originals: dict[str, object] = {}


def _norm(host: str | bytes | None) -> str:
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    return (host or "").strip().rstrip(".").lower().strip("[]")


def _is_loopback_ip(host: str) -> bool:
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def is_allowed_host(host: str | bytes | None) -> bool:
    h = _norm(host)
    return h in ALLOWED_HOSTS or h in LOCAL_HOSTS or _is_loopback_ip(h)


def _block(target: str, via: str) -> BlockedConnectionError:
    entry = Blocked(datetime.now(UTC), target, via)
    with _lock:
        _blocked.append(entry)
    log.warning("Netzwerkzugriff blockiert: %s (%s) – nicht auf der Allowlist", target, via)
    allowed = ", ".join(sorted(ALLOWED_HOSTS))
    return BlockedConnectionError(f"Verbindung zu {target} blockiert: nicht erlaubt ({allowed})")


def blocked_attempts() -> list[Blocked]:
    with _lock:
        return list(_blocked)


def is_installed() -> bool:
    return bool(_originals)


# --- Ersatzfunktionen --------------------------------------------------------------


def _getaddrinfo(host, port, *args, **kwargs):
    original = _originals["getaddrinfo"]
    if host is None:  # z. B. bind auf "alle" – wird von _bind geprüft
        return original(host, port, *args, **kwargs)
    if not is_allowed_host(host):
        raise _block(f"{_norm(host)}:{port}", "DNS")
    result = original(host, port, *args, **kwargs)
    if _norm(host) in ALLOWED_HOSTS:
        with _lock:
            _allowed_ips.update(str(info[4][0]) for info in result)
    return result


def _check_address(sock: socket.socket, address, via: str) -> None:
    if sock.family not in (socket.AF_INET, socket.AF_INET6):
        return  # Unix-Sockets o. Ä. sind lokal
    ip = _norm(str(address[0]))
    with _lock:
        ok = _is_loopback_ip(ip) or ip in _allowed_ips
    if not ok:
        raise _block(f"{ip}:{address[1]}", via)


def _connect(self, address):
    _check_address(self, address, "connect")
    return _originals["connect"](self, address)


def _connect_ex(self, address):
    _check_address(self, address, "connect")
    return _originals["connect_ex"](self, address)


def _bind(self, address):
    if self.family in (socket.AF_INET, socket.AF_INET6):
        ip = _norm(str(address[0]))
        if not _is_loopback_ip(ip) and ip != "localhost":
            raise _block(f"bind {ip or 'alle Schnittstellen'}:{address[1]}", "bind")
    return _originals["bind"](self, address)


def _wrap_curl_cffi() -> None:
    try:
        from curl_cffi.requests import Session
    except ImportError:
        return
    original = Session.request
    _originals["curl_request"] = original

    def request(self, method, url, *args, **kwargs):
        host = urlsplit(str(url)).hostname
        if not is_allowed_host(host):
            raise _block(_norm(host), "curl_cffi")
        return original(self, method, url, *args, **kwargs)

    Session.request = request


# --- Ein- und Ausschalten ------------------------------------------------------------


def install() -> None:
    """Aktiviert die Sperre für den ganzen Prozess (idempotent)."""
    with _lock:
        if _originals:
            return
        _originals["getaddrinfo"] = socket.getaddrinfo
        _originals["connect"] = socket.socket.connect
        _originals["connect_ex"] = socket.socket.connect_ex
        _originals["bind"] = socket.socket.bind
    socket.getaddrinfo = _getaddrinfo
    socket.socket.connect = _connect
    socket.socket.connect_ex = _connect_ex
    socket.socket.bind = _bind
    _wrap_curl_cffi()
    log.info("Netzwerk-Sperre aktiv. Erlaubt: %s + localhost", ", ".join(sorted(ALLOWED_HOSTS)))


def uninstall() -> None:
    """Nur für Tests."""
    with _lock:
        if not _originals:
            return
        socket.getaddrinfo = _originals.pop("getaddrinfo")
        socket.socket.connect = _originals.pop("connect")
        socket.socket.connect_ex = _originals.pop("connect_ex")
        socket.socket.bind = _originals.pop("bind")
        curl = _originals.pop("curl_request", None)
        _allowed_ips.clear()
        _blocked.clear()
    if curl is not None:
        from curl_cffi.requests import Session

        Session.request = curl
