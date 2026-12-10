"""Kommandozeile für Trade Republic (vor allem für Entwicklung und Fehlersuche).

uv run finanz-tr login          # Telefonnummer + PIN eingeben, in der TR-App bestätigen
uv run finanz-tr status
uv run finanz-tr dump --days 60 # Rohdaten lokal ablegen (zur Analyse des Formats)
uv run finanz-tr logout
"""

import argparse
import asyncio
import getpass
import json
import os
from datetime import UTC, datetime, timedelta

from finanz import config, netguard
from finanz.connectors.tr_session import LoginState, TrLoginError, TrSession
from finanz.connectors.tr_timeline import fetch_events


def _login(session: TrSession) -> None:
    phone = input(f"Telefonnummer [{session.saved_phone() or '+49…'}]: ").strip()
    phone = phone or session.saved_phone() or ""
    pin = getpass.getpass("PIN (wird nicht gespeichert): ")
    status = session.start_login(phone, pin)
    if status.state is LoginState.NEEDS_CODE:
        session.submit_code(input("Code aus der Authenticator-App: "))
    else:
        print("Bitte den Login jetzt in der Trade-Republic-App bestätigen …")
        session.wait_for_confirmation()
    print("Angemeldet. Session liegt im macOS-Schlüsselbund.")


def _dump(session: TrSession, days: int) -> None:
    if not session.resume():
        raise TrLoginError("Nicht angemeldet – erst `finanz-tr login`")
    since = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=days)
    result = asyncio.run(fetch_events(session.api(), since=since))
    out = config.data_dir() / "tr_dump.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.parent.chmod(0o700)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(
            {
                "items": [e.item for e in result.events],
                "details": {e.id: e.detail for e in result.events},
            },
            f,
            ensure_ascii=False,
            indent=1,
        )
    print(f"{len(result.events)} Einträge → {out} (nur für dich lesbar)")
    for err in result.errors:
        print("Warnung:", err)


def main() -> None:
    netguard.install()
    parser = argparse.ArgumentParser(prog="finanz-tr")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login")
    sub.add_parser("status")
    sub.add_parser("logout")
    d = sub.add_parser("dump")
    d.add_argument("--days", type=int, default=60)
    args = parser.parse_args()

    session = TrSession()
    try:
        if args.cmd == "login":
            _login(session)
        elif args.cmd == "status":
            ok = session.resume()
            print("angemeldet" if ok else f"nicht angemeldet ({session.status.message or '-'})")
        elif args.cmd == "logout":
            session.logout()
            print("Session gelöscht.")
        elif args.cmd == "dump":
            _dump(session, args.days)
    except TrLoginError as e:
        raise SystemExit(f"Fehler: {e}") from None


if __name__ == "__main__":
    main()
