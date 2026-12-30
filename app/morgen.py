"""Nachricht am Morgen: höchstens drei Punkte, von allem das Wichtigste, der Rest als Anzahl.

Erst Müllabfuhr, Termine, Aufgaben und Fristen je einmal, dann der Reihe nach. So verdrängt eine
lange Liste liegen gebliebener Aufgaben nicht den Termin von heute.
"""

from __future__ import annotations

import logging
from datetime import date
from itertools import chain, zip_longest

from app import anstehend, einstellungen, haushalt, lernen
from app.dienste.abruf import DienstFehler
from app.routes.start import muellhinweise, termine_holen

log = logging.getLogger("zuhause")
PUNKTE = 3
FRIST_TAGE = (0, 1, 7)  # so viele Tage vorher meldet sich eine Frist, danach bleibt sie still


def _aus_kalendern(state, heute: date) -> tuple[list[str], list[str]]:
    """Müllabfuhr und Termine. Antwortet Home Assistant nicht, kommt der Rest trotzdem."""
    try:
        termine, muell = termine_holen(state, heute)
    except DienstFehler as e:
        log.warning("Morgen-Nachricht ohne Kalender: %s", e)
        return [], []
    tonnen = [
        p.titel if p.text == "Müllabfuhr" else f"{p.titel}, {p.text}"
        for p in muellhinweise(termine, muell, heute)
    ]
    rest = [t for t in termine if t.tag == heute and t.kalender != muell]
    return tonnen, [f"{t.uhrzeit} {t.titel}".strip() for t in rest]


def _fristen(con, heute: date, aktive: list[str]) -> list[str]:
    """Aus den übrigen Bereichen. Überfälliges bleibt dabei, bis es jemand abhakt."""
    offen = anstehend.alle(con, heute, [k for k in aktive if k != "haushalt"])
    return [
        f"{p.titel} ({p.text})"
        for p in offen
        if not p.zuruecknehmen
        and ((p.faellig - heute).days in FRIST_TAGE or (p.erledigen and p.faellig < heute))
    ]


def _lernen(con, pid: int, heute: date) -> str:
    h = lernen.heute(con, pid, heute)
    if h.schritt not in ("frage", "karte", "lektion"):
        return ""
    return f"Lernen: etwa {h.minuten} {'Minute' if h.minuten == 1 else 'Minuten'}"


def zusammenstellen(gruppen: list[list[str]], lernzeile: str = "") -> str:
    reihe = [x for x in chain.from_iterable(zip_longest(*gruppen)) if x]
    platz = PUNKTE - bool(lernzeile)
    if len(reihe) > platz:
        weitere = len(reihe) - platz
        reihe = [*reihe[:platz], f"und {weitere} weitere{'r Punkt' if weitere == 1 else ''}"]
    return "\n".join([*reihe, lernzeile] if lernzeile else reihe)


def text(state, pid: int, heute: date) -> str:
    """Leer, wenn für diese Person nichts ansteht."""
    tonnen, termine = _aus_kalendern(state, heute)
    with state.db.lesen() as con:
        aktive = einstellungen.aktive_bereiche(con, state.bereiche)
        aufgaben = haushalt.faelliges(con, pid, heute)
        mit = haushalt.nachricht_einstellung(con, pid).get("lernen", True)
        lernzeile = _lernen(con, pid, heute) if mit and "lernen" in aktive else ""
        return zusammenstellen([tonnen, termine, aufgaben, _fristen(con, heute, aktive)], lernzeile)
