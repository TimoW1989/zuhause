"""Nachgebaute Gegenstellen: Home Assistant, Immich, Paperless, Open-Meteo und ein Sprachmodell."""

from __future__ import annotations

import base64
import json
import time as uhr
from datetime import UTC, date, datetime, time, timedelta

import httpx

from app.web import heute as deutsches_heute
from tests.attrappe_paperless import Paperless

HA = "http://ha.example:8123"
IMMICH = "http://immich.example:2283"
MODELL = "https://modell.example/api/v1"
TOKEN = "attrappen-schluessel"  # noqa: S105
FOTO = "11111111-2222-4333-8444-555555555555"
# 1×1 Pixel
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


# Kennung ohne „sensor.haus_“ → Zustand und Einheit
MESSWERTE = {
    "solar_generated_power": ("3400", "W"),
    "house_power": ("620.4", "W"),
    "grid_imported_power": ("0", "W"),
    "grid_exported_power": ("180", "W"),
    "battery_charge_power": ("2600", "W"),
    "battery_discharge_power": ("0", "W"),
    "battery_charge_percent": ("64.2", "%"),
    "temperature": ("21", "°C"),
}

LERNPLAN = {
    "etappen": [
        {"name": "Der Anfang", "lektionen": ["Mehl und Wasser", "Den Teig führen"]},
        {"name": "Das Backen", "lektionen": ["Hitze und Dampf"]},
    ]
}
LEKTION = {
    "inhalt": "Ein Teig braucht **Zeit**. <b>Kein HTML</b>\n\n- Mehl\n- Wasser\n\n" + "Wort " * 60,
    "fragen": [
        {"frage": "Was braucht ein Teig?", "antwort": "Zeit."},
        {"frage": "Was kommt hinein?", "antwort": "Mehl und Wasser."},
    ],
}
REZEPT = {
    "name": "Linsensuppe",
    "portionen": 4,
    "minuten": 40,
    "zutaten": ["250 g Tellerlinsen", "2 Möhren", "1 EL Öl"],
    "schritte": ["Möhren schneiden und im Öl anbraten.", "Mit den Linsen 30 Minuten kochen."],
}


def strom(a: httpx.Response) -> httpx.Response:
    """Wie aus dem Netz: Der Inhalt kommt in Stücken und ist noch nicht gelesen."""
    return httpx.Response(a.status_code, headers=a.headers, content=iter([a.content]))


class Attrappen(httpx.MockTransport):
    """`aus` nennt Rechner, die nicht antworten; `antworten` ersetzt einzelne Pfade."""

    def __init__(self, heute: date | None = None):
        super().__init__(self._antwort)
        self.heute = heute or deutsches_heute()
        self.aufrufe: list[httpx.Request] = []
        self.aus: set[str] = set()
        self.antworten: dict[str, httpx.Response] = {}
        self.erinnerungen = True
        self.wolken = 5
        self.paperless = Paperless(self.heute, TOKEN)
        self.modell_dauer = 0.0
        # Ersetzt der Reihe nach, was das Sprachmodell sagt: Text oder fertige Antwort
        self.modell_antworten: list[str | httpx.Response] = []
        self.listen = {
            "todo.einkauf": [
                {
                    "uid": "a1",
                    "summary": "Milch",
                    "status": "needs_action",
                    "description": "2 Liter",
                },
                {"uid": "a2", "summary": "Brot", "status": "needs_action"},
                {"uid": "a3", "summary": "Butter", "status": "completed"},
            ],
            "todo.drogerie": [
                {"uid": "d1", "summary": "Zahnpasta", "status": "needs_action"},
                {"uid": "d2", "summary": "Duschgel", "status": "completed"},
            ],
            "todo.baumarkt": [],
        }
        self.listennamen = {"todo.einkauf": "Supermarkt"}
        # Fremde Webseiten: „name/pfad“ → Antwort oder Funktion. Verbunden wird mit einer Nummer,
        # der Name steht wie im Netz nur in der Kopfzeile.
        self.seiten: dict[str, httpx.Response] = {}
        self.notiz = {"todo.einkauf"}  # diese Listen nehmen eine Menge als eigenes Feld

    def _antwort(self, r: httpx.Request) -> httpx.Response:
        self.aufrufe.append(r)
        if r.url.host in self.aus:
            raise httpx.ConnectError("aus", request=r)
        if (seite := f"{r.headers['host']}{r.url.path}") in self.seiten:
            a = self.seiten[seite]
            return a(r) if callable(a) else strom(a)
        if r.url.path in self.antworten:
            return self.antworten[r.url.path]
        teil = {
            "ha.example": self._ha,
            "immich.example": self._immich,
            "paperless.example": self.paperless.antwort,
            "api.open-meteo.com": self._wetter,
            "modell.example": self._modell,
        }
        return teil[r.url.host](r) if r.url.host in teil else httpx.Response(404)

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
        if r.url.path == "/api/config":
            return httpx.Response(200, json={"latitude": 50.123456, "longitude": 9.987654})
        if r.url.path == "/api/services":
            dienste = {"mobile_app_handy": {}, "persistent_notification": {}}
            return httpx.Response(200, json=[{"domain": "notify", "services": dienste}])
        if r.url.path.startswith("/api/services/notify/"):
            return httpx.Response(200, json=[])
        if r.url.path.startswith("/api/services/todo/"):
            return self._todo(r)
        if r.url.path.startswith("/api/states"):
            liste = [
                {
                    "entity_id": f"sensor.haus_{k}",
                    "state": wert,
                    "attributes": {"unit_of_measurement": einheit, "friendly_name": f"Haus {k}"},
                }
                for k, (wert, einheit) in MESSWERTE.items()
            ] + [
                {"entity_id": k, "state": "2", "attributes": self._merkmale(k)} for k in self.listen
            ]
            if r.url.path == "/api/states":
                return httpx.Response(200, json=liste)
            z = next((z for z in liste if r.url.path.endswith(z["entity_id"])), None)
            return httpx.Response(200, json=z) if z else httpx.Response(404)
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

    def _modell(self, r: httpx.Request) -> httpx.Response:
        if r.headers.get("authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401)
        if r.url.path != "/api/v1/chat/completions":
            return httpx.Response(404)
        uhr.sleep(self.modell_dauer)
        frage = json.loads(r.content)["messages"][-1]["content"]
        text = json.dumps(LERNPLAN if '"etappen"' in frage else LEKTION)
        if '"zutaten"' in str(frage):
            text = json.dumps({"rezept": REZEPT})
        if self.modell_antworten:
            text = self.modell_antworten.pop(0)
        if isinstance(text, httpx.Response):
            return text
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    def _listenname(self, kennung: str) -> str:
        return self.listennamen.get(kennung) or kennung.split(".")[1].capitalize()

    def _merkmale(self, kennung: str) -> dict:
        kann = 1 + 2 + 4 + 64 * (kennung in self.notiz)
        return {"friendly_name": self._listenname(kennung), "supported_features": kann}

    def _todo(self, r: httpx.Request) -> httpx.Response:
        daten, dienst = json.loads(r.content), r.url.path.rsplit("/", 1)[1]
        if dienst == "get_items":
            if "return_response" not in r.url.params:
                return httpx.Response(400)
            kennungen = daten["entity_id"]
            antwort = {
                k: {"items": [x for x in self.listen[k] if x["status"] in daten["status"]]}
                for k in ([kennungen] if isinstance(kennungen, str) else kennungen)
                if k in self.listen  # wie Home Assistant: Unbekanntes fehlt einfach
            }
            return httpx.Response(200, json={"changed_states": [], "service_response": antwort})
        liste = self.listen.get(daten["entity_id"])
        if liste is None:
            return httpx.Response(400)
        if dienst == "add_item":
            neu = {"uid": f"n{len(liste)}", "summary": daten["item"], "status": "needs_action"}
            if "description" in daten:
                if daten["entity_id"] not in self.notiz:
                    return httpx.Response(400)
                neu["description"] = daten["description"]
            liste.append(neu)
            return httpx.Response(200, json=[])
        treffer = [x for x in liste if daten["item"] in (x["uid"], x["summary"])]
        if dienst != "update_item" or not treffer:
            return httpx.Response(500)
        treffer[0]["status"] = daten["status"]
        return httpx.Response(200, json=[])

    def _wetter(self, r: httpx.Request) -> httpx.Response:
        start = datetime.combine(self.heute - timedelta(days=1), time(), UTC)
        zeiten = [int((start + timedelta(hours=i)).timestamp()) for i in range(9 * 24)]
        werte = {
            "cloud_cover": self.wolken,
            "relative_humidity_2m": 70,
            "wind_speed_10m": 6.5,
            "precipitation": 0,
        }
        return httpx.Response(
            200,
            json={"hourly": {"time": zeiten, **{k: [w] * len(zeiten) for k, w in werte.items()}}},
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


def _ganztags(titel: str, tag: date, tage: int = 1) -> dict:
    return {
        "summary": titel,
        "start": {"date": tag.isoformat()},
        "end": {"date": (tag + timedelta(days=tage)).isoformat()},
    }
