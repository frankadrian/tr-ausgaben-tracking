"""Geheimnisse im macOS-Schlüsselbund (über `keyring`). Nie im Klartext auf Platte."""

import secrets

import keyring

SERVICE = "finanz-app"
DB_KEY_NAME = "db-key"


def get_or_create_db_key() -> str:
    """Liefert den DB-Schlüssel (64 Hex-Zeichen = 256 Bit).

    Beim ersten Start wird ein zufälliger Schlüssel erzeugt und im Schlüsselbund abgelegt.
    Wer den Schlüssel löscht, kann die Datenbank nicht mehr öffnen.
    """
    key = keyring.get_password(SERVICE, DB_KEY_NAME)
    if key is None:
        key = secrets.token_hex(32)
        keyring.set_password(SERVICE, DB_KEY_NAME, key)
    return key
