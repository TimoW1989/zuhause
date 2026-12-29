"""Startpunkt der App. Bisher nur das Gerüst: keine Anmeldung, deshalb auch keine Daten."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import Settings, laden

HIER = Path(__file__).parent
KOPFZEILEN = {
    "Content-Security-Policy": (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="Zuhause", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings or laden()
    app.mount("/static", StaticFiles(directory=HIER / "static"), name="static")
    vorlagen = Jinja2Templates(directory=HIER / "templates")

    @app.middleware("http")
    async def kopfzeilen(request: Request, weiter) -> Response:
        antwort = await weiter(request)
        for name, wert in KOPFZEILEN.items():
            antwort.headers.setdefault(name, wert)
        return antwort

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse)
    def start(request: Request) -> Response:
        return vorlagen.TemplateResponse(request, "start.html")

    return app
