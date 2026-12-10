"""Login und Session für Trade Republic (über die inoffizielle Bibliothek `pytr`).

Sicherheitsleitplanken:
- Nur der v2-Web-Login (Telefonnummer + PIN, Bestätigung in der TR-App). Kein WAF-Token,
  kein Playwright, keine Verbindungen außer zu api.traderepublic.com.
- Die PIN wird nie gespeichert. Nur die Session-Cookies landen im macOS-Schlüsselbund.
- pytr legt sonst Dateien unter ~/.pytr an (credentials, cookies) – das unterbinden wir:
  save_cookies=False und Telefonnummer/PIN werden immer explizit übergeben.
- Diese Klasse gibt nach außen nur lesende Funktionen frei. pytr kann auch handeln
  (Orders, Sparpläne) – diese Methoden werden hier bewusst nicht angeboten.
"""

import json
import threading
from dataclasses import dataclass
from enum import StrEnum
from http.cookiejar import Cookie

import keyring
import requests

from finanz.keystore import SERVICE

TR_HOST = "api.traderepublic.com"
_COOKIES_KEY = "tr-session-cookies"
_PHONE_KEY = "tr-phone"
# pytr verlangt beim Erzeugen eine PIN, sonst liest es ~/.pytr/credentials.
# Für das Fortsetzen einer Session wird sie nie gesendet.
_NO_PIN = "----"


class LoginState(StrEnum):
    LOGGED_OUT = "logged_out"
    WAITING_FOR_APP = "waiting_for_app"  # Bestätigung in der TR-App ausstehend
    NEEDS_CODE = "needs_code"  # Konto nutzt Authenticator-App
    LOGGED_IN = "logged_in"
    FAILED = "failed"


@dataclass
class LoginStatus:
    state: LoginState
    message: str | None = None
    phone: str | None = None


class TrLoginError(RuntimeError):
    pass


def _make_api(phone: str, pin: str):
    from pytr.api import TradeRepublicApi  # spät importieren: Tests mocken pytr

    return TradeRepublicApi(
        phone_no=phone, pin=pin, save_cookies=False, use_v2_login=True, waf_token=None
    )


def _dump_cookies(jar) -> str:
    return json.dumps(
        [
            {
                "name": c.name,
                "value": c.value,
                "domain": c.domain,
                "path": c.path,
                "secure": c.secure,
                "expires": c.expires,
            }
            for c in jar
            if c.domain.endswith("traderepublic.com")
        ]
    )


def _load_cookies(jar, data: str) -> None:
    for c in json.loads(data):
        jar.set_cookie(
            Cookie(
                version=0,
                name=c["name"],
                value=c["value"],
                port=None,
                port_specified=False,
                domain=c["domain"],
                domain_specified=True,
                domain_initial_dot=c["domain"].startswith("."),
                path=c["path"],
                path_specified=True,
                secure=c["secure"],
                expires=c["expires"],
                discard=False,
                comment=None,
                comment_url=None,
                rest={},
            )
        )


class TrSession:
    """Hält genau eine TR-Session pro App-Prozess. Thread-sicher für die API-Endpunkte."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._api = None
        self._status = LoginStatus(LoginState.LOGGED_OUT, phone=self.saved_phone())

    # --- Zustand ---------------------------------------------------------

    @staticmethod
    def saved_phone() -> str | None:
        return keyring.get_password(SERVICE, _PHONE_KEY)

    @property
    def status(self) -> LoginStatus:
        return self._status

    # --- Login -----------------------------------------------------------

    def start_login(self, phone: str, pin: str) -> LoginStatus:
        """Schickt Telefonnummer + PIN an TR. Danach in der App bestätigen
        (wait_for_confirmation) oder Code eingeben (submit_code)."""
        phone = phone.strip().replace(" ", "")
        if not phone.startswith("+") or not phone[1:].isdigit():
            raise TrLoginError("Telefonnummer bitte im Format +49… angeben")
        if not (pin.isdigit() and len(pin) == 4):
            raise TrLoginError("Die PIN besteht aus 4 Ziffern")
        with self._lock:
            api = _make_api(phone, pin)
            try:
                api.initiate_weblogin()
            except (ValueError, requests.RequestException) as e:
                self._status = LoginStatus(LoginState.FAILED, _readable(e), phone)
                raise TrLoginError(self._status.message) from e
            self._api = api
            state = (
                LoginState.NEEDS_CODE
                if api.weblogin_needs_authenticator
                else LoginState.WAITING_FOR_APP
            )
            self._status = LoginStatus(state, phone=phone)
            return self._status

    def wait_for_confirmation(self) -> LoginStatus:
        """Blockiert, bis der Login in der TR-App bestätigt wurde (max. ~2 Minuten)."""
        return self._complete(None)

    def submit_code(self, code: str) -> LoginStatus:
        return self._complete(code.strip())

    def _complete(self, code: str | None) -> LoginStatus:
        api = self._api
        if api is None:
            raise TrLoginError("Kein Login begonnen")
        try:
            api.complete_weblogin(code)
        except (ValueError, TimeoutError, requests.RequestException) as e:
            self._status = LoginStatus(LoginState.FAILED, _readable(e), self._status.phone)
            raise TrLoginError(self._status.message) from e
        with self._lock:
            phone = self._status.phone or api.phone_no
            keyring.set_password(SERVICE, _PHONE_KEY, phone)
            keyring.set_password(SERVICE, _COOKIES_KEY, _dump_cookies(api._websession.cookies))
            self._status = LoginStatus(LoginState.LOGGED_IN, phone=phone)
        return self._status

    def resume(self) -> bool:
        """Setzt eine gespeicherte Session fort. False, wenn neu eingeloggt werden muss."""
        phone = self.saved_phone()
        cookies = keyring.get_password(SERVICE, _COOKIES_KEY)
        if not phone or not cookies:
            return False
        with self._lock:
            api = _make_api(phone, _NO_PIN)
            _load_cookies(api._websession.cookies, cookies)
            try:
                api.settings()  # prüft, ob die Session noch gilt
            except requests.RequestException:
                self._status = LoginStatus(
                    LoginState.LOGGED_OUT, "Session abgelaufen – bitte neu anmelden", phone
                )
                return False
            self._api = api
            self._status = LoginStatus(LoginState.LOGGED_IN, phone=phone)
            # Cookies können beim Prüfen erneuert worden sein
            keyring.set_password(SERVICE, _COOKIES_KEY, _dump_cookies(api._websession.cookies))
            return True

    def logout(self) -> None:
        with self._lock:
            for key in (_COOKIES_KEY,):
                try:
                    keyring.delete_password(SERVICE, key)
                except keyring.errors.PasswordDeleteError:
                    pass
            self._api = None
            self._status = LoginStatus(LoginState.LOGGED_OUT, phone=self.saved_phone())

    # --- Lesender Zugriff --------------------------------------------------

    def api(self):
        """pytr-API-Objekt für den Abruf. Nur an finanz.connectors.tr_timeline weitergeben."""
        if self._api is None or self._status.state is not LoginState.LOGGED_IN:
            raise TrLoginError("Nicht bei Trade Republic angemeldet")
        return self._api


def _readable(e: Exception) -> str:
    if isinstance(e, TimeoutError):
        return "Login wurde nicht rechtzeitig in der Trade-Republic-App bestätigt"
    if isinstance(e, requests.HTTPError) and e.response is not None:
        if e.response.status_code in (401, 403):
            return "Telefonnummer oder PIN falsch"
        if e.response.status_code == 429:
            return "Zu viele Versuche – bitte später erneut probieren"
        return f"Trade Republic antwortet mit Fehler {e.response.status_code}"
    if isinstance(e, requests.RequestException):
        return "Trade Republic nicht erreichbar (Internetverbindung?)"
    return str(e) or type(e).__name__
