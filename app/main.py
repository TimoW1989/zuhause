"""Startpunkt der App."""

from __future__ import annotations

import logging
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request, Response
from fastapi.responses import PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app import personen
from app.config import Settings, laden
from app.db import Datenbank
from app.dienste.abruf import Speicher
from app.web import EinrichtungNoetig, FremdeHerkunft, NichtAngemeldet, NurVerwalter

HIER = Path(__file__).parent
ANGEMELDET_BLEIBEN_S = 180 * 24 * 3600
KOPFZEILEN = {
    "Content-Security-Policy": (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


class AusweisVerbergen(logging.Filter):
    """Kürzt Ausweise im Zugriffsprotokoll."""

    def filter(self, eintrag: logging.LogRecord) -> bool:
        if isinstance(eintrag.args, tuple):
            eintrag.args = tuple(
                re.sub(r"ausweis=[^&\s]+", "ausweis=…", a) if isinstance(a, str) else a
                for a in eintrag.args
            )
        return True


def create_app(settings: Settings | None = None, transport=None) -> FastAPI:
    settings = settings or laden()
    db = Datenbank(settings.db_pfad)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.migrieren()
        with db.lesen() as con:
            if personen.noch_keine(con):
                print(f"Einmalcode für die Einrichtung: {app.state.einmalcode}", flush=True)
        zugriffe = logging.getLogger("uvicorn.access")
        if not any(isinstance(f, AusweisVerbergen) for f in zugriffe.filters):
            zugriffe.addFilter(AusweisVerbergen())
        yield

    app = FastAPI(
        title="Zuhause", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.settings = settings
    app.state.db = db
    app.state.bremse = personen.Bremse()
    app.state.speicher = Speicher()
    app.state.einmalcode = secrets.token_hex(5)
    app.state.transport = transport  # nur in Tests: Attrappen statt echter Systeme
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="zuhause_sitzung",
        max_age=ANGEMELDET_BLEIBEN_S,
        same_site="lax",
        https_only=settings.https,
    )
    app.mount("/static", StaticFiles(directory=HIER / "static"), name="static")

    @app.middleware("http")
    async def kopfzeilen(request: Request, weiter) -> Response:
        antwort = await weiter(request)
        for name, wert in KOPFZEILEN.items():
            antwort.headers.setdefault(name, wert)
        if antwort.headers.get("content-type", "").startswith("text/html"):
            antwort.headers.setdefault("Cache-Control", "no-store")
        return antwort

    def _umleiten(request: Request, ziel: str) -> Response:
        if request.headers.get("hx-request"):
            return Response(status_code=401, headers={"HX-Redirect": ziel})
        return RedirectResponse(ziel, status_code=303)

    @app.exception_handler(NichtAngemeldet)
    async def nicht_angemeldet(request: Request, exc: NichtAngemeldet) -> Response:
        if request.headers.get("hx-request") or exc.weiter == "/":
            return _umleiten(request, "/login")
        return _umleiten(request, f"/login?weiter={quote(exc.weiter, safe='/')}")

    @app.exception_handler(EinrichtungNoetig)
    async def einrichten(request: Request, exc: EinrichtungNoetig) -> Response:
        return _umleiten(request, "/einrichten")

    @app.exception_handler(NurVerwalter)
    async def nur_verwalter(request: Request, exc: NurVerwalter) -> Response:
        return PlainTextResponse("Das kann nur, wer „Zuhause“ verwaltet.", status_code=403)

    @app.exception_handler(FremdeHerkunft)
    async def fremd(request: Request, exc: FremdeHerkunft) -> Response:
        return PlainTextResponse("Anfrage von fremder Seite abgelehnt.", status_code=403)

    @app.get("/health")
    def health() -> dict[str, str]:
        with db.lesen() as con:
            con.execute("SELECT 1 FROM person LIMIT 1")
        return {"status": "ok"}

    from app.routes import anmeldung, einstellungen, start

    for modul in (anmeldung, start, einstellungen):
        app.include_router(modul.router)
    return app
