"""Kalender, Messwerte und Standort aus Home Assistant, dazu Nachrichten aufs Handy."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from app.config import TZ
from app.dienste.abruf import Abruf, DienstFehler
from app.einstellungen import Verbindung

NAME = "Home Assistant"


@dataclass(frozen=True, order=True)
class Termin:
    tag: date
    uhrzeit: str  # leer = ganztägig, steht damit vor allen anderen
    titel: str
    kalender: str


def _abruf(v: Verbindung, transport=None, zeit: float = 8.0) -> Abruf:
    return Abruf(NAME, v, {"Authorization": f"Bearer {v.schluessel}"}, transport, zeit)


def kalender(v: Verbindung, transport=None, zeit: float = 8.0) -> dict[str, str]:
    """Kennung → Name aller Kalender. Dient auch als Verbindungsprüfung."""
    with _abruf(v, transport, zeit) as a:
        liste = a.json("GET", "/api/calendars", list)
    try:
        return {k["entity_id"]: k.get("name") or k["entity_id"] for k in liste}
    except (TypeError, KeyError):
        raise DienstFehler(f"Unter dieser Adresse antwortet nicht {NAME}.") from None


def _tage(eintrag: dict, kennung: str, von: date, bis: date) -> list[Termin]:
    start, ende, titel = eintrag["start"], eintrag["end"], str(eintrag.get("summary") or "Termin")
    if "date" in start:  # ganztägig, das Ende zählt nicht mehr dazu
        erster = date.fromisoformat(start["date"])
        letzter = max(erster, date.fromisoformat(ende["date"]) - timedelta(days=1))
        uhrzeit = ""
    else:
        a = datetime.fromisoformat(start["dateTime"]).astimezone(TZ)
        e = datetime.fromisoformat(ende["dateTime"]).astimezone(TZ)
        erster, uhrzeit = a.date(), f"{a:%H:%M}"
        letzter = max(erster, (e - timedelta(microseconds=1)).date())
    tag, out = max(erster, von), []
    while tag <= min(letzter, bis):
        out.append(Termin(tag, uhrzeit if tag == erster else "", titel, kennung))
        tag += timedelta(days=1)
    return out


def termine(v: Verbindung, kennungen: list[str], von: date, tage: int, transport=None):
    """Termine der nächsten Tage, mehrtägige an jedem Tag."""
    bis = von + timedelta(days=tage - 1)
    grenzen = {
        "start": datetime.combine(von, time(), TZ).isoformat(),
        "end": datetime.combine(bis + timedelta(days=1), time(), TZ).isoformat(),
    }
    out: set[Termin] = set()
    with _abruf(v, transport) as a:
        for k in kennungen:
            for eintrag in a.json("GET", f"/api/calendars/{k}", list, params=grenzen):
                try:
                    out.update(_tage(eintrag, k, von, bis))
                except (TypeError, KeyError, ValueError):
                    raise DienstFehler(f"{NAME} liefert einen Termin ohne Datum.") from None
    return sorted(out)


# --- Standort und Nachrichten ------------------------------------------------------------------


def standort(v: Verbindung, transport=None) -> tuple[float, float]:
    with _abruf(v, transport) as a:
        daten = a.json("GET", "/api/config", dict)
    try:
        return float(daten["latitude"]), float(daten["longitude"])
    except (KeyError, TypeError, ValueError):
        raise DienstFehler(f"{NAME} nennt keinen Standort.") from None


def handys(v: Verbindung, transport=None) -> list[str]:
    """Dienste der Home-Assistant-App, zum Beispiel `mobile_app_handy`."""
    with _abruf(v, transport) as a:
        liste = a.json("GET", "/api/services", list)
    dienste = next((d.get("services", {}) for d in liste if d.get("domain") == "notify"), {})
    return sorted(d for d in dienste if d.startswith("mobile_app_"))


def benachrichtigen(
    v: Verbindung, handy: str, titel: str, text: str, transport=None, ziel: str = ""
) -> None:
    """`ziel` öffnet sich beim Antippen, `url` am iPhone, `clickAction` unter Android."""
    daten = {"title": titel, "message": text}
    if ziel:
        daten["data"] = {"url": ziel, "clickAction": ziel}
    with _abruf(v, transport) as a:
        a.antwort("POST", f"/api/services/notify/{handy}", json=daten)


# --- Einkaufsliste -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Artikel:
    kennung: str
    name: str
    zusatz: str  # Menge oder Sorte
    offen: bool


def listen(v: Verbindung, transport=None) -> dict[str, str]:
    """Kennung → Name aller Aufgabenlisten, auch die von Bring."""
    with _abruf(v, transport) as a:
        alle = a.json("GET", "/api/states", list)
    return {
        z["entity_id"]: str(z.get("attributes", {}).get("friendly_name") or z["entity_id"])
        for z in alle
        if str(z.get("entity_id", "")).startswith("todo.")
    }


def artikel(
    v: Verbindung, listen: list[str], transport=None, zeit: float = 8.0
) -> dict[str, list[Artikel]]:
    """Alle Listen in einer Abfrage. Eine Liste, die es nicht mehr gibt, fehlt im Ergebnis."""
    frage = {"entity_id": listen, "status": ["needs_action", "completed"]}
    with _abruf(v, transport, zeit) as a:
        daten = a.json("POST", "/api/services/todo/get_items?return_response", dict, json=frage)
    try:
        return {
            liste: [
                Artikel(
                    str(x.get("uid") or x["summary"]),
                    str(x["summary"]),
                    str(x.get("description") or ""),
                    x.get("status") != "completed",
                )
                for x in inhalt["items"]
            ]
            for liste, inhalt in daten["service_response"].items()
            if liste in listen
        }
    except (AttributeError, KeyError, TypeError):
        raise DienstFehler(f"{NAME} liefert die Listen gerade nicht.") from None


AENDERBAR, MIT_MENGE = 4, 64  # UPDATE_TODO_ITEM, SET_DESCRIPTION_ON_ITEM


def merkmale(v: Verbindung, liste: str, transport=None) -> int:
    """Was die Liste kann: Einträge ändern, ein eigenes Feld für die Menge wie bei Bring."""
    with _abruf(v, transport) as a:
        z = a.json("GET", f"/api/states/{liste}", dict)
    kann = (z.get("attributes") or {}).get("supported_features")
    return kann if isinstance(kann, int) else 0


def artikel_dazu(v: Verbindung, liste: str, name: str, menge: str = "", transport=None) -> None:
    daten = {"entity_id": liste, "item": name} | ({"description": menge} if menge else {})
    with _abruf(v, transport) as a:
        a.antwort("POST", "/api/services/todo/add_item", json=daten)


def artikel_aendern(
    v: Verbindung, liste: str, kennung: str, name: str = "", menge: str = "", transport=None
) -> None:
    """Ein neuer Name, eine neue Menge oder beides. Leeres bleibt, wie es ist."""
    daten = {"entity_id": liste, "item": kennung}
    daten |= ({"rename": name} if name else {}) | ({"description": menge} if menge else {})
    with _abruf(v, transport) as a:
        a.antwort("POST", "/api/services/todo/update_item", json=daten)


def artikel_setzen(v: Verbindung, liste: str, kennung: str, offen: bool, transport=None) -> None:
    daten = {
        "entity_id": liste,
        "item": kennung,
        "status": "needs_action" if offen else "completed",
    }
    with _abruf(v, transport) as a:
        a.antwort("POST", "/api/services/todo/update_item", json=daten)


# --- Einzelne Werte ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Zustand:
    name: str
    wert: str
    einheit: str
    merkmale: dict


def _zustand(z: dict) -> Zustand:
    m = z.get("attributes")
    m = m if isinstance(m, dict) else {}
    einheit = str(m.get("unit_of_measurement") or "")[:20]
    name = str(m.get("friendly_name") or z["entity_id"])[:120]
    return Zustand(name, str(z.get("state")), einheit, m)


def alle_zustaende(v: Verbindung, transport=None, zeit: float = 8.0) -> dict[str, Zustand]:
    """Kennung → Zustand von allem, was Home Assistant kennt."""
    with _abruf(v, transport, zeit) as a:
        liste = a.json("GET", "/api/states", list)
    return {
        z["entity_id"]: _zustand(z)
        for z in liste
        if isinstance(z, dict) and isinstance(z.get("entity_id"), str)
    }


def zustaende(
    v: Verbindung, kennungen: list[str], transport=None, zeit: float = 4.0
) -> dict[str, Zustand]:
    """Nur diese. Was es nicht mehr gibt, fehlt im Ergebnis."""
    out = {}
    with _abruf(v, transport, zeit) as a:
        for k in kennungen:
            try:
                out[k] = _zustand({"entity_id": k, **a.json("GET", f"/api/states/{k}", dict)})
            except DienstFehler as e:
                if e.status != 404:
                    raise
    return out


# --- Energie -----------------------------------------------------------------------------------

EINHEITEN = {"W": 0.001, "kW": 1.0, "%": 1.0}
# Kennung, Name im Formular, Einheit, woran sich der passende Sensor erkennen lässt
MESSWERTE = (
    ("sonne", "Erzeugung der Solaranlage", "W", ("solar_generated_power", "pv_power")),
    ("haus", "Verbrauch im Haus", "W", ("house_power", "home_power", "load_power")),
    ("bezug", "Bezug aus dem Netz", "W", ("grid_imported_power", "grid_import_power")),
    ("einspeisung", "Einspeisung ins Netz", "W", ("grid_exported_power", "grid_export_power")),
    ("laden", "Akku lädt", "W", ("battery_charge_power", "battery_charging_power")),
    ("entladen", "Akku entlädt", "W", ("battery_discharge_power", "battery_discharging_power")),
    ("akku", "Ladestand des Akkus", "%", ("battery_charge_percent", "battery_soc")),
)


def sensoren(v: Verbindung, transport=None, zeit: float = 8.0) -> dict[str, tuple[str, str]]:
    """Kennung → (Name, Einheit) aller Sensoren für Leistung und Prozent."""
    with _abruf(v, transport, zeit) as a:
        liste = a.json("GET", "/api/states", list)
    out = {}
    for z in liste:
        merkmale, kennung = z.get("attributes", {}), str(z.get("entity_id", ""))
        einheit = merkmale.get("unit_of_measurement")
        if kennung.startswith("sensor.") and einheit in EINHEITEN:
            out[kennung] = (str(merkmale.get("friendly_name") or kennung), einheit)
    return dict(sorted(out.items(), key=lambda x: x[1][0].casefold()))


def vorschlag(liste: dict[str, tuple[str, str]]) -> dict[str, str]:
    """Für jeden Messwert der Sensor, dessen Kennung passt. Lieber keiner als ein falscher."""
    out = {}
    for messwert, _, _, enden in MESSWERTE:
        treffer = [k for ende in enden for k in liste if k.endswith("_" + ende)]
        if len(treffer) == 1:
            out[messwert] = treffer[0]
    return out


def messwerte(v: Verbindung, auswahl: dict[str, str], transport=None) -> dict[str, float | None]:
    """Leistung in kW, Ladestand in Prozent. `None`, wenn ein Sensor gerade nichts liefert."""
    out: dict[str, float | None] = {}
    with _abruf(v, transport) as a:
        for messwert, kennung in auswahl.items():
            z = a.json("GET", f"/api/states/{kennung}", dict)
            einheit = z.get("attributes", {}).get("unit_of_measurement")
            try:
                wert = float(z["state"]) * EINHEITEN[einheit]
            except (KeyError, TypeError, ValueError):
                wert = math.nan
            out[messwert] = wert if math.isfinite(wert) else None
    return out
