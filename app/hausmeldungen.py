"""Hinweise aus Home Assistant: Müll schon draußen, Unwetter, Wartung nach Messwert.

Es wird nur gelesen. Welche Werte zählen, steht in den Einstellungen; ohne Auswahl ändert sich
nichts. Antwortet Home Assistant nicht, gibt es keine Hinweise und nichts wartet darauf.
"""

from __future__ import annotations

import logging
import math
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app import anstehend, einstellungen
from app.dienste import homeassistant
from app.dienste.abruf import DienstFehler
from app.dienste.homeassistant import Zustand
from app.einstellungen import EingabeFehler

log = logging.getLogger("zuhause")
ZEIT_S = 4.0
FRISCH_S, GILT_S = 30, 1200  # so lange steht ein Wert auf der Startseite, ohne neu zu laden
STUFEN = {1: "1, Wetterwarnung", 2: "2, markantes Wetter", 3: "3, Unwetter", 4: "4, extrem"}
# In dieser Zeit sagt der Schalter etwas über die nächste Abfuhr, sonst über eine frühere
DRAUSSEN_AB, DRAUSSEN_BIS = 17, 10  # Uhr, vom Vortag bis zum Tag der Abfuhr
RICHTUNGEN = {"unter": "unter", "ueber": "über"}
MESSWERTE_MAX = 20


@dataclass(frozen=True)
class Auswahl:
    muell: str = ""  # Schalter „steht draußen“
    unwetter: str = ""  # Sensor mit der Warnstufe
    stufe: int = 2


@dataclass(frozen=True)
class Messwert:
    id: int
    name: str
    kennung: str
    richtung: str
    schwelle: float


@dataclass(frozen=True)
class Lage:
    draussen: frozenset[date] = frozenset()  # Tage, deren Tonne schon vor der Tür steht
    unwetter: str = ""  # fertige Zeile, leer ohne Warnung
    wartung: tuple[anstehend.Punkt, ...] = ()


# --- Auswahl -----------------------------------------------------------------------------------


def auswahl(con: sqlite3.Connection) -> Auswahl:
    return Auswahl(**einstellungen.lesen(con, "hinweise", {}))


def auswahl_setzen(con: sqlite3.Connection, a: Auswahl) -> None:
    einstellungen.setzen(con, "hinweise", vars(a))


def messwerte(con: sqlite3.Connection) -> list[Messwert]:
    zeilen = con.execute("SELECT * FROM haus_messwert ORDER BY name COLLATE NOCASE, id")
    return [Messwert(**z) for z in zeilen]


def zahl(roh: str) -> float:
    text = roh.strip().replace(",", ".")
    if not re.fullmatch(r"-?\d{1,7}(\.\d{1,3})?", text, re.ASCII):
        raise EingabeFehler("Schwelle: Bitte eine Zahl wie 20 oder 1,5 eingeben.")
    return float(text)


def messwert_speichern(
    con: sqlite3.Connection, mid: int | None, name: str, kennung: str, richtung: str, schwelle: str
) -> None:
    name = " ".join(name.split())
    if not name or len(name) > einstellungen.NAME_MAX:
        raise EingabeFehler(f"Bitte einen Namen mit höchstens {einstellungen.NAME_MAX} Zeichen.")
    if richtung not in RICHTUNGEN:
        raise EingabeFehler("Bitte „unter“ oder „über“ auswählen.")
    werte = (name, kennung, richtung, zahl(schwelle))
    if mid is not None:
        con.execute(
            "UPDATE haus_messwert SET name = ?, kennung = ?, richtung = ?, schwelle = ?"
            " WHERE id = ?",
            (*werte, mid),
        )
        return
    if con.execute("SELECT COUNT(*) FROM haus_messwert").fetchone()[0] >= MESSWERTE_MAX:
        raise EingabeFehler(f"Mehr als {MESSWERTE_MAX} Messwerte gehen nicht.")
    con.execute(
        "INSERT INTO haus_messwert (name, kennung, richtung, schwelle) VALUES (?, ?, ?, ?)", werte
    )


def messwert_entfernen(con: sqlite3.Connection, mid: int) -> None:
    con.execute("DELETE FROM haus_messwert WHERE id = ?", (mid,))


# --- Was die Werte sagen -----------------------------------------------------------------------


def _zahl(z: Zustand | None) -> float | None:
    try:
        wert = float(z.wert) if z else math.nan
    except ValueError:
        return None
    return wert if math.isfinite(wert) else None


def schreiben(wert: float) -> str:
    text = f"{wert:.3f}".rstrip("0").rstrip(".")
    return ("0" if text == "-0" else text).replace(".", ",")


def _text(wert) -> str:
    """Fremder Text in einer Zeile, ohne Steuerzeichen, begrenzt."""
    if not isinstance(wert, str):
        return ""
    return " ".join("".join(x if x.isprintable() else " " for x in wert[:400]).split())[:140]


def warnung(z: Zustand | None, ab: int) -> str:
    """Stufe und, wenn der Sensor sie nennt, die Überschrift der schwersten Warnung."""
    stufe = _zahl(z)
    if stufe is None or stufe < ab:
        return ""
    m, schwerste = z.merkmale, (-1.0, "")
    for i in range(1, 11):  # so zählt die Wetterdienst-Anbindung ihre Warnungen auf
        ueberschrift = _text(m.get(f"warning_{i}_headline")) or _text(m.get(f"warning_{i}_name"))
        grad = m.get(f"warning_{i}_level")
        grad = grad if isinstance(grad, int | float) else 0
        if ueberschrift and grad > schwerste[0]:
            schwerste = (grad, ueberschrift)
    text = schwerste[1] or _text(m.get("headline"))
    return f"Unwetterwarnung, Stufe {schreiben(stufe)}" + (f": {text}" if text else "")


def _wartung(m: Messwert, z: Zustand | None, heute: date) -> anstehend.Punkt | None:
    wert = _zahl(z)
    if wert is None or not (wert < m.schwelle if m.richtung == "unter" else wert > m.schwelle):
        return None
    einheit = f" {z.einheit}" if z.einheit else ""
    text = f"{schreiben(wert)}{einheit}, {RICHTUNGEN[m.richtung]} {schreiben(m.schwelle)}{einheit}"
    return anstehend.Punkt(heute, m.name, text, "", "werkzeug")


def _abfuhrtag(jetzt: datetime) -> date | None:
    """Für welche Abfuhr der Schalter gerade gilt."""
    if jetzt.hour >= DRAUSSEN_AB:
        return jetzt.date() + timedelta(days=1)
    return jetzt.date() if jetzt.hour < DRAUSSEN_BIS else None


def eingerichtet(con: sqlite3.Connection) -> bool:
    a = auswahl(con)
    return bool(a.muell or a.unwetter or messwerte(con))


def lage(state, jetzt: datetime, warten: bool = True) -> Lage:
    """Ohne `warten` nur, was schon geladen ist. `jetzt` in Ortszeit."""
    with state.db.lesen() as con:
        a, werte = auswahl(con), messwerte(con)
        v = einstellungen.verbindung(con, "homeassistant", state.settings.secret_key)
    kennungen = sorted({a.muell, a.unwetter, *(m.kennung for m in werte)} - {""})
    if v is None or not kennungen:
        return Lage()
    schluessel, speicher = ("hinweise", v.adresse, *kennungen), state.speicher
    if warten:

        def laden() -> dict[str, Zustand]:
            return homeassistant.zustaende(v, kennungen, state.transport, ZEIT_S)

        try:
            frisch = speicher.holen(("frisch", *schluessel), FRISCH_S, laden)
        except DienstFehler as e:
            log.warning("Keine Hinweise aus Home Assistant: %s", e)
            frisch = {}
        speicher.vergessen(schluessel)
        speicher.holen(schluessel, GILT_S, lambda: frisch)
    stand = speicher.vorhanden(schluessel) or {}

    heute, draussen = jetzt.date(), frozenset()
    if a.muell:
        if (tag := _abfuhrtag(jetzt)) and (z := stand.get(a.muell)):
            speicher.vergessen(("draussen", tag))
            if z.wert == "on":
                speicher.holen(("draussen", tag), 86400, lambda: True)
        # Danach zählt weiter, was bis zehn Uhr galt
        tage = (heute, heute + timedelta(days=1))
        draussen = frozenset(t for t in tage if speicher.vorhanden(("draussen", t)))
    punkte = (_wartung(m, stand.get(m.kennung), heute) for m in werte)
    return Lage(draussen, warnung(stand.get(a.unwetter), a.stufe), tuple(filter(None, punkte)))
