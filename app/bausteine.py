"""Bausteine: eigenständige Teile, die unter einer eigenen Adresse mit in „Zuhause“ laufen.

`BAUSTEINE=beispiel` lädt `beispiel.baustein` und ruft dort
`erstellen(basis, data_dir, https, verbindung)` auf. `verbindung("homeassistant")` gibt Adresse und
Schlüssel aus den Einstellungen oder `None`. Zurück kommt ein Wörterbuch mit den Feldern von
`Baustein`. Ein Baustein bekommt je Anfrage in `scope["zuhause"]` Name und Menü der angemeldeten
Person und ob sie „Zuhause“ verwaltet, oder `None`. Er entscheidet selbst, was ohne Anmeldung
sichtbar ist. Die Sitzung von „Zuhause“ sieht er nie.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from fastapi import FastAPI, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import PlainTextResponse

from app import einstellungen
from app.config import Settings
from app.db import Datenbank
from app.web import aktuelle_person, menue


class Leser(Protocol):
    """Zugänge ohne Passwort, die nur diesen Baustein sehen. Verwaltet unter „Personen“.

    Ein Leser ist `{"id", "name", "zuletzt": str | None, "link": str | None}`. Adressen stehen
    ohne den Anfang des Bausteins. Ein ungültiger Name wirft `ValueError` mit einer Meldung.
    """

    text: str  # was ein Leser sieht
    vorschau: str

    def alle(self) -> list[dict]: ...
    def einer(self, nr: int) -> dict | None: ...
    def anlegen(self, name: str) -> int: ...
    def erneuern(self, nr: int) -> None: ...
    def entfernen(self, nr: int) -> None: ...
    def qr(self, adresse: str) -> tuple[str, int]: ...  # SVG-Pfad und Kantenlänge


@dataclass(frozen=True)
class Baustein:
    kennung: str
    name: str
    text: str  # ein Satz für die Auswahl der Bereiche
    symbol: str
    app: FastAPI
    # für die Kachel: {"wert", "text", "punkte": [{"titel", "text", "ziel"}]}
    stand: Callable[[], dict]
    leser: Leser | None = None
    energie: str | None = None  # Seite mit dem Verlauf, Ziel der Energie-Kachel
    dienst: str | None = None  # braucht diese Verbindung
    neu_verbunden: Callable[[], None] | None = None  # die Verbindung hat sich geändert
    # eigene Seiten und Einträge: Text → [{"titel", "text", "ziel"}], nur aus der eigenen Datenbank
    suche: Callable[[str], list[dict]] | None = None

    @property
    def basis(self) -> str:
        return f"/{self.kennung}"


def laden(settings: Settings, db: Datenbank) -> list[Baustein]:
    def verbindung(dienst: str) -> tuple[str, str] | None:
        with db.lesen() as con:
            v = einstellungen.verbindung(con, dienst, settings.secret_key)
        return (v.adresse, v.schluessel) if v else None

    return [
        Baustein(
            kennung=name,
            **importlib.import_module(f"{name}.baustein").erstellen(
                f"/{name}", settings.data_dir / name, settings.https, verbindung
            ),
        )
        for name in settings.bausteine
    ]


class Einhaengung:
    """Reicht Anfragen an den Baustein weiter, mit der Person, aber ohne deren Sitzung."""

    def __init__(self, baustein: Baustein):
        self.baustein = baustein

    def _person(self, request: Request) -> tuple[bool, dict | None]:
        state = request.app.state
        with state.db.lesen() as con:
            aktive = einstellungen.aktive_bereiche(con, state.bereiche)
        p = aktuelle_person(request)
        person = None
        if p:
            with state.db.lesen() as con:
                unten = einstellungen.startwahl(con, p.id)["unten"]
            person = {"name": p.name, "menue": menue(aktive, state.bausteine, unten)}
            person["verwalter"] = p.verwalter
        return self.baustein.kennung in aktive, person

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await send({"type": "websocket.close"})
            return
        request = Request(scope)
        aktiv, person = await run_in_threadpool(self._person, request)
        if not aktiv:
            await PlainTextResponse("Nicht gefunden", 404)(scope, receive, send)
            return
        # Eine Kopie: Was der Baustein einträgt, darf nicht in die Sitzung von „Zuhause“ geraten
        # und als eigene Wurzel kennt er seine Adresse samt `/beispiel`
        innen = {k: w for k, w in scope.items() if k not in ("session", "app_root_path")}
        innen |= {"zuhause": person, "state": {}}
        if request.app.state.settings.https:
            innen["scheme"] = "https"  # der Vorschalter spricht intern unverschlüsselt
        await self.baustein.app(innen, receive, send)
