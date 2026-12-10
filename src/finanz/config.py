"""Zentrale Konfiguration. Der Server bindet bewusst nur an localhost."""

import os
from pathlib import Path

HOST = "127.0.0.1"
PORT = 8765

PROJECT_ROOT = Path(__file__).resolve().parents[2]
WEB_DIST = PROJECT_ROOT / "web" / "dist"

APP_NAME = "finanz-app"
DB_FILENAME = "finanz.db"


def data_dir() -> Path:
    """Ablageort der Daten. Überschreibbar mit FINANZ_DATA_DIR (z. B. für Tests)."""
    override = os.environ.get("FINANZ_DATA_DIR")
    if override:
        return Path(override)
    return Path.home() / "Library" / "Application Support" / APP_NAME
