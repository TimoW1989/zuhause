"""Lernpläne und Lektionen vom Sprachmodell, im Hintergrund erzeugt.

An das Modell gehen nur Thema, Ziel, Vorwissen und die Titel der Lektionen. Höchstens eine Lektion
je Thema entsteht im Voraus, und je Monat gilt eine Obergrenze an Anfragen.
"""

from __future__ import annotations

import json
import logging
import secrets
import sqlite3
import threading
import time
from datetime import datetime

from app import einstellungen, lernen
from app.config import TZ
from app.dienste import sprachmodell
from app.dienste.abruf import DienstFehler
from app.einstellungen import EingabeFehler

log = logging.getLogger("zuhause")

GRENZE = 100  # Anfragen im Monat
GRENZE_MAX = 5000
ABGEBROCHEN_NACH_S = 300  # zwei Anfragen zu 90 Sekunden und etwas Luft, sonst Neustart der App
TITEL_MITGEBEN = 60
KEINE_BRAUCHBARE = (
    "Das Sprachmodell hat zweimal keine brauchbare Antwort geliefert. Ein anderes Modell hilft oft."
)
STUFEN = {
    "neu": "fängt neu an",
    "grundlagen": "kennt die Grundlagen",
    "fortgeschritten": "ist fortgeschritten",
}
ROLLE = (
    "Du schreibst kurze, fachlich richtige Lerneinheiten auf Deutsch für einen Erwachsenen, "
    "den du duzt. Du antwortest nur mit einem JSON-Objekt, ohne Text davor oder danach."
)


class Unbrauchbar(ValueError):
    pass


# --- Verbindung und Obergrenze -----------------------------------------------------------------


def zugang(con: sqlite3.Connection, secret_key: str):
    """Verbindung und Modellname, oder `None`."""
    v = einstellungen.verbindung(con, "sprachmodell", secret_key)
    modell = einstellungen.lesen(con, "sprachmodell_modell", "")
    return (v, modell) if v and modell else None


def _monat() -> str:
    return f"{datetime.now(TZ):%Y-%m}"


def verbrauch(con: sqlite3.Connection) -> tuple[int, int]:
    """Anfragen in diesem Monat und die Obergrenze."""
    z = con.execute("SELECT anzahl FROM lernen_anfragen WHERE monat = ?", (_monat(),)).fetchone()
    return z["anzahl"] if z else 0, einstellungen.lesen(con, "sprachmodell_grenze", GRENZE)


def zaehlen(con: sqlite3.Connection) -> None:
    con.execute(
        "INSERT INTO lernen_anfragen VALUES (?, 1)"
        " ON CONFLICT (monat) DO UPDATE SET anzahl = anzahl + 1",
        (_monat(),),
    )


def anfrage(state, nachrichten: list[dict]) -> str:
    with state.db.schreiben() as con:
        z = zugang(con, state.settings.secret_key)
        if z is None:
            raise DienstFehler("Es ist kein Sprachmodell verbunden.")
        anzahl, grenze = verbrauch(con)
        if anzahl >= grenze:
            raise DienstFehler(f"Die Obergrenze von {grenze} Anfragen im Monat ist erreicht.")
        zaehlen(con)
    return sprachmodell.fragen(*z, nachrichten, state.transport)


# --- Fragen und Antworten ----------------------------------------------------------------------


def antwort_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):  # viele Modelle packen JSON trotzdem in einen Codeblock
        text = text.removeprefix("```").removeprefix("json").removesuffix("```")
    try:
        daten = json.loads(text)
    except (ValueError, RecursionError):
        raise Unbrauchbar from None
    if not isinstance(daten, dict):
        raise Unbrauchbar
    return daten


def _text(wert, mindestens: int, hoechstens: int, zeilen: bool = False) -> str:
    if not isinstance(wert, str):
        raise Unbrauchbar
    try:
        text = lernen.eingabe(wert, "", hoechstens, zeilen=zeilen)
    except EingabeFehler:
        raise Unbrauchbar from None
    if len(text) < mindestens or "\x00" in text:
        raise Unbrauchbar
    return text


def _liste(wert, mindestens: int, hoechstens: int) -> list:
    if not isinstance(wert, list) or not mindestens <= len(wert) <= hoechstens:
        raise Unbrauchbar
    return wert


def _feld(wert, name: str):
    if not isinstance(wert, dict) or name not in wert:
        raise Unbrauchbar
    return wert[name]


def plan_lesen(text: str) -> list[tuple[str, list[str]]]:
    return [
        (
            _text(_feld(e, "name"), 2, lernen.TITEL_MAX),
            [_text(t, 3, lernen.TITEL_MAX) for t in _liste(_feld(e, "lektionen"), 1, 8)],
        )
        for e in _liste(_feld(antwort_json(text), "etappen"), 1, 5)
    ]


def lektion_lesen(text: str) -> tuple[str, list[tuple[str, str]]]:
    daten = antwort_json(text)
    return (
        _text(_feld(daten, "inhalt"), 200, lernen.INHALT_MAX, zeilen=True),
        [
            (
                _text(_feld(f, "frage"), 5, lernen.FRAGE_MAX),
                _text(_feld(f, "antwort"), 1, lernen.ANTWORT_MAX, zeilen=True),
            )
            for f in _liste(_feld(daten, "fragen"), 2, 3)
        ],
    )


def _nachrichten(t: sqlite3.Row, titel: list[str], aufgabe: str) -> list[dict]:
    bisher = "\n".join(f"- {x}" for x in titel[-TITEL_MITGEBEN:]) or "- noch keine"
    angaben = (
        f"Thema: {t['name']}\nZiel: {t['ziel']}\nVorwissen: {STUFEN[t['vorwissen']]}\n"
        f"Bisherige Lektionen:\n{bisher}\n\n"
    )
    return [{"role": "system", "content": ROLLE}, {"role": "user", "content": angaben + aufgabe}]


def _plan_nachrichten(con, t: sqlite3.Row) -> list[dict]:
    titel = [x["titel"] for x in lernen.lektionen(con, t["id"])]
    aufgabe = (
        "Plane die nächsten Etappen zu diesem Ziel: zwei bis drei Etappen mit je drei bis fünf "
        "Lektionen. Sie bauen aufeinander auf und wiederholen nichts Bisheriges. Jede Lektion "
        "behandelt genau einen Gedanken und ist in fünf Minuten gelesen.\n"
        'Form: {"etappen": [{"name": "...", "lektionen": ["Titel", "Titel"]}]}'
    )
    return _nachrichten(t, titel, aufgabe)


def _lektion_nachrichten(con, t: sqlite3.Row, x: sqlite3.Row) -> list[dict]:
    titel = [y["titel"] for y in lernen.lektionen(con, t["id"]) if y["nr"] < x["nr"]]
    aufgabe = (
        f"Schreibe die Lektion „{x['titel']}“ mit 250 bis 400 Wörtern. Erkläre an einem Beispiel "
        "und schließe mit einer kleinen Übung zum Ausprobieren. Wenn etwas unsicher ist oder von "
        "der Version abhängt, sag es. Erlaubt sind nur Absätze, Listen mit -, **fett**, `Code` und "
        "Codeblöcke mit ```. Dazu zwei bis drei Verständnisfragen mit kurzer Antwort.\n"
        'Form: {"inhalt": "...", "fragen": [{"frage": "...", "antwort": "..."}]}'
    )
    return _nachrichten(t, titel, aufgabe)


def _zweimal(state, nachrichten: list[dict], lesen):
    """Ist die Antwort unbrauchbar, ein zweiter Versuch, dann ist Schluss."""
    for _ in range(2):
        try:
            return lesen(anfrage(state, nachrichten))
        except Unbrauchbar:
            continue
    raise DienstFehler(KEINE_BRAUCHBARE)


# --- Aufträge ----------------------------------------------------------------------------------


def stand(con: sqlite3.Connection, tid: int) -> dict | None:
    """Läuft gerade etwas für das Thema, oder ist etwas schiefgegangen?"""
    z = con.execute("SELECT * FROM lernen_auftrag WHERE thema = ?", (tid,)).fetchone()
    if z is None:
        return None
    fehler = z["fehler"]
    if not fehler and time.time() - z["beginn"] > ABGEBROCHEN_NACH_S:
        fehler = "Das wurde unterbrochen."
    return {"thema": tid, "art": z["art"], "fehler": fehler, "laeuft": not fehler}


def beauftragen(state, tid: int, art: str) -> bool:
    """Startet das Erzeugen, wenn nicht schon etwas läuft und es etwas zu tun gibt."""
    kennung = secrets.token_hex(8)
    with state.db.schreiben() as con:
        if zugang(con, state.settings.secret_key) is None:
            return False
        s = stand(con, tid)
        if s and s["laeuft"]:
            return False
        if art == "lektion":
            x = lernen.naechste(con, tid)
            if x is None or lernen.fertig(x):
                return False
        con.execute(
            "INSERT OR REPLACE INTO lernen_auftrag VALUES (?, ?, ?, ?, '')",
            (tid, art, kennung, time.time()),
        )
    # Ein eigener Faden: Die Antwort braucht bis zu 90 Sekunden, darauf wartet keine Seite
    threading.Thread(
        target=_arbeiten, args=(state, tid, art, kennung), name="lernauftrag", daemon=True
    ).start()
    return True


def _arbeiten(state, tid: int, art: str, kennung: str) -> None:
    try:
        (_plan if art == "plan" else _lektion)(state, tid, kennung)
        fehler = ""
    except DienstFehler as e:
        fehler = str(e)
    except Exception:
        log.exception("Lernauftrag gescheitert")
        fehler = "Das hat nicht geklappt."
    with state.db.schreiben() as con:
        if fehler:
            con.execute("UPDATE lernen_auftrag SET fehler = ? WHERE kennung = ?", (fehler, kennung))
        else:
            con.execute("DELETE FROM lernen_auftrag WHERE kennung = ?", (kennung,))
    if art == "plan" and not fehler:
        beauftragen(state, tid, "lektion")


def _gilt(con: sqlite3.Connection, kennung: str) -> bool:
    """Das Thema gibt es noch, und niemand hat den Auftrag inzwischen neu gestartet."""
    return bool(
        con.execute("SELECT 1 FROM lernen_auftrag WHERE kennung = ?", (kennung,)).fetchone()
    )


def _thema(con: sqlite3.Connection, tid: int) -> sqlite3.Row:
    return con.execute("SELECT * FROM lernen_thema WHERE id = ?", (tid,)).fetchone()


def _plan(state, tid: int, kennung: str) -> None:
    with state.db.lesen() as con:
        if not _gilt(con, kennung):
            return
        nachrichten = _plan_nachrichten(con, _thema(con, tid))
    etappen = _zweimal(state, nachrichten, plan_lesen)
    with state.db.schreiben() as con:
        if _gilt(con, kennung):
            for name, titel in etappen:
                for x in titel:
                    lernen.lektion_anlegen(con, tid, name, x)


def _lektion(state, tid: int, kennung: str) -> None:
    with state.db.lesen() as con:
        x = lernen.naechste(con, tid)
        if not _gilt(con, kennung) or x is None or lernen.fertig(x):
            return
        nachrichten = _lektion_nachrichten(con, _thema(con, tid), x)
    inhalt, fragen = _zweimal(state, nachrichten, lektion_lesen)
    with state.db.schreiben() as con:
        if not _gilt(con, kennung):
            return
        # Vielleicht hat inzwischen jemand selbst etwas geschrieben oder die Lektion gestrichen
        neu = con.execute(
            "UPDATE lernen_lektion SET inhalt = ?, modell = 1"
            " WHERE id = ? AND inhalt = '' AND link = ''",
            (inhalt, x["id"]),
        )
        if neu.rowcount:
            for frage, antwort in fragen:
                lernen.karte_anlegen(con, tid, frage, antwort, None, x["id"])
