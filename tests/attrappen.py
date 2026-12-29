"""Nachgebaute Gegenstellen: Home Assistant, Immich und Nebenkosten antworten wie in echt."""

from __future__ import annotations

import base64
from datetime import date, timedelta

import httpx

from app import verbund

HA = "http://ha.example:8123"
IMMICH = "http://immich.example:2283"
NK = "http://nebenkosten.example:8300"
TOKEN = "attrappen-schluessel"  # noqa: S105
GEMEINSAM = "gemeinsamer-schluessel-nur-fuer-tests"
FOTO = "11111111-2222-4333-8444-555555555555"
# 1×1 Pixel
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


class Attrappen(httpx.MockTransport):
    """`aus` nennt Rechner, die nicht antworten; `antworten` ersetzt einzelne Pfade."""

    def __init__(self, heute: date | None = None):
        super().__init__(self._antwort)
        self.heute = heute or date.today()
        self.aufrufe: list[httpx.Request] = []
        self.aus: set[str] = set()
        self.antworten: dict[str, httpx.Response] = {}
        self.erinnerungen = True

    def _antwort(self, r: httpx.Request) -> httpx.Response:
        self.aufrufe.append(r)
        if r.url.host in self.aus:
            raise httpx.ConnectError("aus", request=r)
        if r.url.path in self.antworten:
            return self.antworten[r.url.path]
        teil = {"ha.example": self._ha, "immich.example": self._immich}
        return teil.get(r.url.host, self._nebenkosten)(r)

    def _ha(self, r: httpx.Request) -> httpx.Response:
        if r.headers.get("authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401)
        if r.url.path == "/api/calendars":
            return httpx.Response(
                200,
                json=[
                    {"entity_id": "calendar.muell", "name": "Müllabfuhr"},
                    {"entity_id": "calendar.familie", "name": "Familie"},
                ],
            )
        morgen, tag = self.heute + timedelta(days=1), self.heute
        if r.url.path.endswith("calendar.muell"):
            return httpx.Response(200, json=[_ganztags("Biotonne", morgen)])
        return httpx.Response(
            200,
            json=[
                _ganztags("Ferien", tag + timedelta(days=2), tage=3),
                {
                    "summary": "Elternabend",
                    "start": {"dateTime": f"{tag + timedelta(days=3)}T19:30:00+01:00"},
                    "end": {"dateTime": f"{tag + timedelta(days=3)}T21:00:00+01:00"},
                },
            ],
        )

    def _immich(self, r: httpx.Request) -> httpx.Response:
        if r.headers.get("x-api-key") != TOKEN:
            return httpx.Response(401)
        damals = self.heute.replace(year=self.heute.year - 6, day=min(self.heute.day, 28))
        bild = {
            "id": FOTO,
            "type": "IMAGE",
            "visibility": "timeline",
            "isTrashed": False,
            "localDateTime": f"{damals}T12:00:00.000Z",
        }
        if r.url.path == "/api/memories":
            video = {**bild, "id": FOTO.replace("1", "2"), "type": "VIDEO"}
            return httpx.Response(200, json=[{"assets": [video, bild]}] * self.erinnerungen)
        if r.url.path == "/api/search/random":
            return httpx.Response(200, json=[bild])
        return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})

    def _nebenkosten(self, r: httpx.Request) -> httpx.Response:
        zweck = r.url.path.rsplit("/", 1)[-1]
        ausweis = r.headers.get("authorization", "").removeprefix("Bearer ")
        if verbund.pruefen(GEMEINSAM, zweck, ausweis) is None:
            return httpx.Response(401)
        return httpx.Response(
            200,
            json={
                "wert": "120 €",
                "text": "voraussichtliches Guthaben des EG",
                "punkte": [{"titel": "Zähler ablesen", "text": "bis Sonntag", "ziel": "/ablesen"}],
            },
        )


def _ganztags(titel: str, tag: date, tage: int = 1) -> dict:
    return {
        "summary": titel,
        "start": {"date": tag.isoformat()},
        "end": {"date": (tag + timedelta(days=tage)).isoformat()},
    }
