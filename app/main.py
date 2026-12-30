"""Startpunkt der App."""

from __future__ import annotations

import asyncio
import secrets
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request, Response
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware

from app import bausteine, melder, passkey, personen, schutz
from app.config import Settings, laden
from app.db import Datenbank
from app.dienste.abruf import Speicher
from app.einstellungen import alle_bereiche
from app.web import (
    SITZUNG,
    EinrichtungNoetig,
    FremdeHerkunft,
    NichtAngemeldet,
    NurVerwalter,
    fehlerseite,
)

HIER = Path(__file__).parent
ANGEMELDET_BLEIBEN_S = 180 * 24 * 3600
MB = 1024 * 1024
# Anfang der Adresse → so groß darf eine Anfrage sein. Formulare liest die App zum Teil vor der
# Anmeldung ein, ohne Grenze liefe der Speicher voll.
ANFRAGE_MAX = {"/finanzen/import": 10 * MB, "/dokumente/hochladen": 100 * MB}
ANFRAGE_MAX["/essen/holen/foto"] = 13 * MB
ANFRAGE_MAX["/essen/foto/"] = 26 * MB
ANFRAGE_MAX["/projekte/hochladen/"] = 26 * MB
ANFRAGE_MAX["/projekte/tagebuch/"] = 80 * MB  # bis zu sechs Fotos
KOPFZEILEN = {
    "Content-Security-Policy": (
        "default-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'; "
        "object-src 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


def create_app(settings: Settings | None = None, transport=None) -> FastAPI:
    settings = settings or laden()
    db = Datenbank(settings.db_pfad)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.migrieren()
        with db.lesen() as con:
            if personen.noch_keine(con):
                print(f"Einmalcode für die Einrichtung: {app.state.einmalcode}", flush=True)
        async with AsyncExitStack() as laufend:
            for b in app.state.bausteine:
                await laufend.enter_async_context(b.app.router.lifespan_context(b.app))
            nachrichten = asyncio.create_task(melder.schleife(app.state))
            try:
                yield
            finally:
                nachrichten.cancel()
                with suppress(asyncio.CancelledError):
                    await nachrichten

    app = FastAPI(
        title="Zuhause", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.settings = settings
    app.state.db = db
    app.state.bausteine = bausteine.laden(settings, db)
    app.state.bereiche = alle_bereiche(app.state.bausteine)
    app.state.bremse = personen.Bremse()
    app.state.passkeys = passkey.Aufgaben()
    app.state.speicher = Speicher()
    app.state.einmalcode = secrets.token_hex(5)
    app.state.transport = transport  # nur in Tests: Attrappen statt echter Systeme
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie=SITZUNG,
        max_age=ANGEMELDET_BLEIBEN_S,
        same_site="lax",
        https_only=settings.https,
    )
    app.mount("/static", StaticFiles(directory=HIER / "static"), name="static")

    def _zu_gross(request: Request) -> Response | None:
        if "transfer-encoding" in request.headers:  # ohne Länge, das schickt kein Browser
            return PlainTextResponse("Die Länge der Anfrage fehlt.", 411)
        pfad, laenge = request.url.path, request.headers.get("content-length", "0")
        hoechstens = {**ANFRAGE_MAX, **{f"{b.basis}/": 100 * MB for b in app.state.bausteine}}
        grenze = next((g for p, g in hoechstens.items() if pfad.startswith(p)), 2 * MB)
        if laenge.isdecimal() and int(laenge) <= grenze:
            return None
        return PlainTextResponse("Das ist zu groß.", 413, headers={"Connection": "close"})

    @app.middleware("http")
    async def kopfzeilen(request: Request, weiter) -> Response:
        antwort = _zu_gross(request) or await weiter(request)
        for name, wert in KOPFZEILEN.items():
            antwort.headers.setdefault(name, wert)
        html = antwort.headers.get("content-type", "").startswith("text/html")
        if html or request.url.path.startswith("/finanzen"):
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
        return fehlerseite(request, 403, "Das kann nur, wer „Zuhause“ verwaltet.")

    @app.exception_handler(FremdeHerkunft)
    async def fremd(request: Request, exc: FremdeHerkunft) -> Response:
        return PlainTextResponse("Anfrage von fremder Seite abgelehnt.", status_code=403)

    @app.exception_handler(OverflowError)
    async def zahl_zu_gross(request: Request, exc: OverflowError) -> Response:
        """Eine Nummer in der Adresse, die nicht einmal in die Datenbank passt."""
        return PlainTextResponse("Nicht gefunden", status_code=404)

    def _daten(request: Request) -> bool:
        """Bilder und nachgeladene Teile: Eine ganze Seite hätte dort nichts verloren."""
        nachgeladen = request.method == "GET" and "hx-request" in request.headers
        return nachgeladen or request.url.path.startswith(("/static/", "/teile/", "/foto/"))

    @app.exception_handler(HTTPException)
    async def abgelehnt(request: Request, exc: HTTPException) -> Response:
        """Ein alter Link oder gerade von der anderen Person gelöscht: Seite statt JSON."""
        if exc.status_code not in (404, 405, 422) or _daten(request):
            return await http_exception_handler(request, exc)
        ohne_grund = exc.detail == HTTPException(exc.status_code).detail
        return fehlerseite(request, exc.status_code, "" if ohne_grund else exc.detail)

    @app.exception_handler(RequestValidationError)
    async def unlesbar(request: Request, exc: RequestValidationError) -> Response:
        if _daten(request):
            return await request_validation_exception_handler(request, exc)
        return fehlerseite(request, 422)

    app.add_exception_handler(schutz.Gesperrt, schutz.nachfragen)

    @app.get("/health")
    def health() -> dict[str, str]:
        with db.lesen() as con:
            con.execute("SELECT 1 FROM person LIMIT 1")
        return {"status": "ok"}

    from app.routes import (
        anmeldung,
        astro,
        dokumente,
        einstellungen,
        essen,
        essen_sammlung,
        finanzen,
        haushalt,
        hausmeldungen,
        investition,
        lernen,
        lernkarten,
        menue,
        projektakte,
        projekte,
        start,
        suche,
    )

    for modul in (
        anmeldung,
        start,
        haushalt,
        essen,
        essen_sammlung,
        finanzen,
        dokumente,
        investition,  # vor den Projekten, sonst hielten sie „plan“ für eine Nummer
        projektakte,  # ebenso
        projekte,
        lernen,
        lernkarten,
        astro,
        suche,
        hausmeldungen,  # vor den übrigen Einstellungen: „/verbindungen/{dienst}“ finge sie ab
        einstellungen,
        menue,
    ):
        app.include_router(modul.router)
    app.include_router(schutz.router)
    for b in app.state.bausteine:
        app.add_route(b.basis, RedirectResponse(f"{b.basis}/", 303))
        app.mount(b.basis, bausteine.Einhaengung(b), b.kennung)
    return app
