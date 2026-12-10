"""Datenschutz: Das gebaute Frontend darf keine externen Ressourcen laden."""

import re

from finanz.config import WEB_DIST

URL_RE = re.compile(rb"https?://[^\s\"'`)<>]+")

# URLs, die nur als Text/Namespace in Bibliotheken vorkommen und nie geladen werden.
ALLOWED = (
    b"http://www.w3.org/",  # SVG/XHTML-Namespaces
    b"https://react.dev/errors/",  # Fehlermeldungstexte von React
    b"https://reactjs.org/docs/error-decoder",
    b"https://tailwindcss.com",  # Lizenzkommentar im CSS
    b"http://127.0.0.1",
    b"http://localhost",
)


def test_frontend_is_built() -> None:
    assert (WEB_DIST / "index.html").exists(), "Frontend nicht gebaut – make web"


def test_no_external_urls_in_frontend_build() -> None:
    offenders = []
    for f in WEB_DIST.rglob("*"):
        if f.is_file() and f.suffix in {".html", ".js", ".css", ".map", ".json"}:
            for url in URL_RE.findall(f.read_bytes()):
                if not url.startswith(ALLOWED):
                    offenders.append(f"{f.name}: {url.decode(errors='replace')}")
    assert not offenders, "Externe URLs im Frontend-Build:\n" + "\n".join(offenders)
