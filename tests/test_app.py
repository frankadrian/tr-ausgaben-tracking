from fastapi.testclient import TestClient

from finanz import config
from finanz.main import create_app


def test_health() -> None:
    client = TestClient(create_app())
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_server_binds_only_to_localhost() -> None:
    assert config.HOST == "127.0.0.1"


def test_serves_frontend_and_spa_fallback() -> None:
    client = TestClient(create_app())
    for path in ("/", "/import", "/transaktionen/123"):
        resp = client.get(path)
        assert resp.status_code == 200
        assert '<div id="root">' in resp.text


def test_without_build_shows_hint(tmp_path) -> None:
    client = TestClient(create_app(web_dist=tmp_path))
    resp = client.get("/")
    assert resp.status_code == 200
    assert "make web" in resp.text


def test_categories_endpoint(engine) -> None:
    with TestClient(create_app(engine=engine)) as client:
        cats = client.get("/api/categories").json()
    names = {c["name"] for c in cats}
    assert {"Lebensmittel", "Supermarkt", "Investment"} <= names


def test_lifespan_opens_encrypted_db_from_keyring() -> None:
    with TestClient(create_app()) as client:
        assert client.get("/api/categories").status_code == 200
