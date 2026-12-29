"""Kalender aus Home Assistant, nur lesend."""

from __future__ import annotations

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


def _abruf(v: Verbindung, transport=None) -> Abruf:
    return Abruf(NAME, v, {"Authorization": f"Bearer {v.schluessel}"}, transport)


def kalender(v: Verbindung, transport=None) -> dict[str, str]:
    """Kennung → Name aller Kalender. Dient auch als Verbindungsprüfung."""
    with _abruf(v, transport) as a:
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
