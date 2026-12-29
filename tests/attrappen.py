"""Nachgebaute Gegenstellen: Home Assistant, Immich und Open-Meteo antworten wie in echt."""

from __future__ import annotations

import base64
import json
from datetime import UTC, date, datetime, time, timedelta

import httpx

HA = "http://ha.example:8123"
IMMICH = "http://immich.example:2283"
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


class Attrappen(httpx.MockTransport):
    """`aus` nennt Rechner, die nicht antworten; `antworten` ersetzt einzelne Pfade."""

    def __init__(self, heute: date | None = None):
        super().__init__(self._antwort)
        self.heute = heute or date.today()
        self.aufrufe: list[httpx.Request] = []
        self.aus: set[str] = set()
        self.antworten: dict[str, httpx.Response] = {}
        self.erinnerungen = True
        self.wolken = 5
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
            ]
        }

    def _antwort(self, r: httpx.Request) -> httpx.Response:
        self.aufrufe.append(r)
        if r.url.host in self.aus:
            raise httpx.ConnectError("aus", request=r)
        if r.url.path in self.antworten:
            return self.antworten[r.url.path]
        teil = {
            "ha.example": self._ha,
            "immich.example": self._immich,
            "api.open-meteo.com": self._wetter,
        }
        return teil[r.url.host](r)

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
                {"entity_id": k, "state": "2", "attributes": {"friendly_name": "Einkauf"}}
                for k in self.listen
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

    def _todo(self, r: httpx.Request) -> httpx.Response:
        daten, dienst = json.loads(r.content), r.url.path.rsplit("/", 1)[1]
        liste = self.listen.get(daten["entity_id"])
        if liste is None:
            return httpx.Response(400)
        if dienst == "get_items":
            if "return_response" not in r.url.params:
                return httpx.Response(400)
            antwort = {"items": [x for x in liste if x["status"] in daten["status"]]}
            return httpx.Response(
                200, json={"changed_states": [], "service_response": {daten["entity_id"]: antwort}}
            )
        if dienst == "add_item":
            neu = {"uid": f"n{len(liste)}", "summary": daten["item"], "status": "needs_action"}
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
