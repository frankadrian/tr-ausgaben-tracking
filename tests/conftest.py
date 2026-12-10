"""Tests fassen nie den echten Schlüsselbund oder ~/Library an."""

import secrets
from pathlib import Path

import keyring
import pytest
from keyring.backend import KeyringBackend
from sqlalchemy import Engine

from finanz.db import init_database


class MemoryKeyring(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.store[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.store.pop((service, username), None)


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MemoryKeyring:
    backend = MemoryKeyring()
    previous = keyring.get_keyring()
    keyring.set_keyring(backend)
    monkeypatch.setenv("FINANZ_DATA_DIR", str(tmp_path / "data"))
    yield backend
    keyring.set_keyring(previous)


@pytest.fixture
def db_key() -> str:
    return secrets.token_hex(32)


@pytest.fixture
def engine(tmp_path: Path, db_key: str) -> Engine:
    eng = init_database(tmp_path / "db", key=db_key)
    yield eng
    eng.dispose()
