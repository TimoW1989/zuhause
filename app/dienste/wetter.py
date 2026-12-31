"""Wettervorhersage je Stunde von Open-Meteo. Braucht keinen Schlüssel.

Der Standort geht nur auf eine Nachkommastelle gerundet hinaus, das sind etwa zehn Kilometer.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.astro import Ort, Wetter
from app.dienste.abruf import Abruf, DienstFehler
from app.einstellungen import Verbindung

NAME = "Open-Meteo"
ADRESSE = "https://api.open-meteo.com"
WERTE = ("cloud_cover", "relative_humidity_2m", "wind_speed_10m", "precipitation")
# Fehlt davon etwas, rechnet das Dashboard mit den Werten oben
DAZU = (
    "cloud_cover_low",
    "cloud_cover_mid",
    "cloud_cover_high",
    "temperature_2m",
    "dew_point_2m",
)


def vorhersage(ort: Ort, transport=None) -> dict[datetime, Wetter]:
    frage = {
        "latitude": round(ort.breite, 1),
        "longitude": round(ort.laenge, 1),
        "hourly": ",".join(WERTE + DAZU),
        "past_days": 1,
        "forecast_days": 8,
        "timeformat": "unixtime",
        "timezone": "GMT",
    }
    with Abruf(NAME, Verbindung("wetter", ADRESSE, ""), {}, transport) as a:
        daten = a.json("GET", "/v1/forecast", dict, params=frage)
    try:
        h = daten["hourly"]
        n, leer = len(WERTE), [None] * len(h["time"])
        spalten = [h[k] for k in WERTE] + [h.get(k) or leer for k in DAZU]
        return {
            datetime.fromtimestamp(t, UTC): Wetter(
                *(None if x is None else float(x) for x in werte)
            )
            for t, *werte in zip(h["time"], *spalten, strict=True)
            if None not in werte[:n]
        }
    except (KeyError, TypeError, ValueError):
        raise DienstFehler(f"{NAME} liefert gerade keine Vorhersage.") from None
