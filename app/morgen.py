"""Nachricht am Morgen: etwa drei Punkte, das Wichtigste zuerst, der Rest als Anzahl.

Vorn stehen Müllabfuhr und alles, was heute oder morgen abläuft, immer mit Namen. Dann Termine und
Fristen im Wechsel, danach die Aufgaben im Haushalt. Eine Unwetterwarnung ist die erste Zeile.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from itertools import chain, zip_longest

from app import anstehend, einstellungen, essen, haushalt, hausmeldungen, lernen
from app.config import TZ
from app.dienste.abruf import DienstFehler
from app.routes.start import muellhinweise, termine_holen

log = logging.getLogger("zuhause")
PUNKTE = 3
FRIST_TAGE = (0, 1, 7)  # so viele Tage vorher meldet sich eine Frist, danach bleibt sie still


def _aus_kalendern(state, heute: date, draussen) -> tuple[list[str], list[str]]:
    """Müllabfuhr und Termine. Antwortet Home Assistant nicht, kommt der Rest trotzdem."""
    try:
        termine, muell = termine_holen(state, heute)
    except DienstFehler as e:
        log.warning("Morgen-Nachricht ohne Kalender: %s", e)
        return [], []
    tonnen = [
        p.titel if p.text == "Müllabfuhr" else f"{p.titel}, {p.text}"
        for p in muellhinweise(termine, muell, heute, draussen)
    ]
    rest = [t for t in termine if t.tag == heute and t.kalender != muell]
    return tonnen, [f"{t.uhrzeit} {t.titel}".strip() for t in rest]


def _fristen(con, heute: date, aktive: list[str]) -> tuple[list[str], list[str]]:
    """Aus den übrigen Bereichen: was heute oder morgen abläuft und der Rest. Überfälliges bleibt
    dabei, bis es jemand abhakt."""
    dringend, rest = [], []
    for p in anstehend.alle(con, heute, [k for k in aktive if k != "haushalt"]):
        tage = (p.faellig - heute).days
        if not p.zuruecknehmen and (tage in FRIST_TAGE or (p.erledigen and tage < 0)):
            (dringend if tage in (0, 1) else rest).append(f"{p.titel} ({p.text})")
    return dringend, rest


def _lernen(con, pid: int, heute: date) -> str:
    h = lernen.heute(con, pid, heute)
    if not h.zu_tun:
        return ""
    return f"Lernen: etwa {h.minuten} {'Minute' if h.minuten == 1 else 'Minuten'}"


def _essen(con, heute: date) -> str:
    g = essen.gericht(con, heute, heute)
    namen = [g.name] if g and g.rezept else []
    namen += [x.name for x in essen.dazu(con, heute, heute, heute).get(heute, [])]
    return f"Heute gibt es: {essen.aufzaehlen(namen)}" if namen else ""


def zusammenstellen(
    dringend: list[str], wichtig: list[list[str]], uebrig: list[str], *feste: str
) -> str:
    """`dringend` steht immer da, ebenso `feste`: Das hat jemand eigens gewünscht. Aus `wichtig`
    kommt der Reihe nach je eins, so verdrängt eine lange Liste die andere nicht."""
    rest = [x for x in chain.from_iterable(zip_longest(*wichtig)) if x] + uebrig
    platz = max(0, PUNKTE - len(dringend))
    if len(rest) > platz + 1:  # ein einzelner braucht nicht mehr Platz als „und 1 weiterer“
        rest = [*rest[:platz], f"und {len(rest) - platz} weitere"]
    return "\n".join([*dringend, *rest, *(x for x in feste if x)])


def text(state, pid: int, heute: date) -> str:
    """Leer, wenn für diese Person nichts ansteht."""
    lage = hausmeldungen.lage(state, datetime.now(TZ))
    tonnen, termine = _aus_kalendern(state, heute, lage.draussen)
    with state.db.lesen() as con:
        aktive = einstellungen.aktive_bereiche(con, state.bereiche)
        aufgaben = haushalt.faelliges(con, pid, heute)
        wahl = haushalt.nachricht_einstellung(con, pid)
        mahlzeit = _essen(con, heute) if wahl.get("essen") and "essen" in aktive else ""
        mit_lernen = wahl.get("lernen", True) and "lernen" in aktive
        lernzeile = _lernen(con, pid, heute) if mit_lernen else ""
        dringend, fristen = _fristen(con, heute, aktive)
    # Garantien führt der Haushalt mit, sie sind aber Fristen
    garantien = [x for x in aufgaben if x.startswith("Garantie endet ")]
    ablauf = [x for x in garantien if x.startswith("Garantie endet heute")]
    liste = zusammenstellen(
        [*tonnen, *dringend, *ablauf],
        [termine, fristen + [x for x in garantien if x not in ablauf]],
        [x for x in aufgaben if x not in garantien],
        mahlzeit,
        lernzeile,
    )
    return "\n".join(filter(None, (lage.unwetter, liste)))
