"""FastAPI-App und Startpunkt (`uv run finanz`)."""

import webbrowser
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import uvicorn
from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from finanz import __version__, netguard
from finanz.api_analytics import router as analytics_router
from finanz.api_backup import router as backup_router
from finanz.api_budgets import router as budgets_router
from finanz.api_categorize import router as categorize_router
from finanz.api_import import router as import_router
from finanz.api_periods import router as periods_router
from finanz.api_recurring import router as recurring_router
from finanz.api_tr import router as tr_router
from finanz.api_transactions import router as transactions_router
from finanz.config import HOST, PORT, WEB_DIST
from finanz.db import init_database
from finanz.models import Category


def get_session(request: Request) -> Iterator[Session]:
    with Session(request.app.state.engine) as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


def create_app(web_dist: Path = WEB_DIST, engine: Engine | None = None, tr_session=None) -> FastAPI:
    """Ohne `engine` wird die echte, verschlüsselte DB beim Start geöffnet."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if app.state.engine is None:  # echter Betrieb (Tests übergeben eine Engine)
            netguard.install()
            app.state.engine = init_database()
        yield
        app.state.engine.dispose()

    app = FastAPI(
        title="finanz", version=__version__, docs_url="/api/docs", redoc_url=None, lifespan=lifespan
    )
    app.state.engine = engine
    app.state.tr = tr_session
    app.include_router(tr_router)
    app.include_router(import_router)
    app.include_router(categorize_router)
    app.include_router(transactions_router)
    app.include_router(analytics_router)
    app.include_router(recurring_router)
    app.include_router(budgets_router)
    app.include_router(periods_router)
    app.include_router(backup_router)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/privacy")
    def privacy() -> dict:
        """Netzwerk-Sperre: erlaubte Hosts und zuletzt blockierte Zugriffe."""
        return {
            "guard_active": netguard.is_installed(),
            "allowed_hosts": sorted(netguard.ALLOWED_HOSTS),
            "server": f"{HOST}:{PORT}",
            "blocked": [
                {"at": b.at.isoformat(), "target": b.target, "via": b.via}
                for b in reversed(netguard.blocked_attempts())
            ],
        }

    @app.get("/api/categories")
    def categories(session: SessionDep) -> list[dict]:
        rows = session.scalars(select(Category).order_by(Category.parent_id, Category.name))
        return [
            {"id": c.id, "name": c.name, "parent_id": c.parent_id, "kind": c.kind, "color": c.color}
            for c in rows
        ]

    index = web_dist / "index.html"
    if index.exists():
        app.mount("/assets", StaticFiles(directory=web_dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            return FileResponse(index)
    else:

        @app.get("/", include_in_schema=False)
        def no_frontend() -> HTMLResponse:
            return HTMLResponse(
                "<h1>finanz</h1><p>Frontend noch nicht gebaut: <code>make web</code></p>"
            )

    return app


app = create_app()


def run() -> None:
    netguard.install()  # vor dem Start: auch der Server darf nur auf 127.0.0.1 lauschen
    url = f"http://{HOST}:{PORT}"
    print(f"finanz läuft auf {url} (nur lokal erreichbar)")
    webbrowser.open(url)
    uvicorn.run("finanz.main:app", host=HOST, port=PORT)
