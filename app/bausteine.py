"""Bausteine: eigenständige Teile, die unter einer eigenen Adresse mit in „Zuhause“ laufen.

`BAUSTEINE=beispiel` lädt `beispiel.baustein` und ruft dort `erstellen(basis, data_dir, https)`
auf. Zurück kommt ein Wörterbuch mit den Feldern von `Baustein`. Ein Baustein bekommt je Anfrage
in `scope["zuhause"]` Name und Menü der angemeldeten Person, oder `None`. Er entscheidet selbst,
was ohne Anmeldung sichtbar ist. Die Sitzung von „Zuhause“ sieht er nie.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import FastAPI, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import PlainTextResponse

from app import einstellungen
from app.config import Settings
from app.web import aktuelle_person, menue


@dataclass(frozen=True)
class Baustein:
    kennung: str
    name: str
    text: str  # ein Satz für die Auswahl der Bereiche
    symbol: str
    app: FastAPI
    # für die Kachel: {"wert", "text", "punkte": [{"titel", "text", "ziel"}]}
    stand: Callable[[], dict]
    # Seite für Zugänge, die nur diesen Baustein sehen
    zugaenge: str | None = None

    @property
    def basis(self) -> str:
        return f"/{self.kennung}"


def laden(settings: Settings) -> list[Baustein]:
    return [
        Baustein(
            kennung=name,
            **importlib.import_module(f"{name}.baustein").erstellen(
                f"/{name}", settings.data_dir / name, settings.https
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
        person = {"name": p.name, "menue": menue(aktive, state.bausteine)} if p else None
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
