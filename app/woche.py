"""Wochenrückblick: was geschafft wurde, was liegen blieb und was kommt.

Gezählt wird für den Haushalt als Ganzes, nie je Person. Nur wer lernt, liest das Eigene in der
eigenen Nachricht. Eine Woche geht von Montag bis Sonntag
und heißt wie ihr Montag.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import chain, zip_longest

from app import anstehend, einstellungen, haushalt, lernen
from app.config import TZ
from app.dienste.abruf import DienstFehler
from app.routes.start import WOCHENTAGE, termine_holen

log = logging.getLogger("zuhause")
SONNTAG = 6
WOCHE = timedelta(days=7)
# Bis zum Ende der nächsten Woche, und ein Tag mehr: So fällt auf, was darüber hinaus dauert
TAGE = 15
MUELL, TERMIN, FRIST, AUFGABE = range(4)  # Reihenfolge an einem Tag
WICHTIG = (TERMIN, FRIST, AUFGABE, MUELL)  # Reihenfolge in der Nachricht
SELTEN = 28  # Tage: Ein fester Termin mit größerem Abstand zählt als Frist


@dataclass(frozen=True)
class Gruppe:
    """Geschafftes aus einem Bereich."""

    name: str
    symbol: str
    aufgaben: list[tuple[int, str, int]]  # Kennung, Name, wie oft


@dataclass(frozen=True, order=True)
class Kommt:
    tag: date
    rang: int
    uhrzeit: str
    titel: str
    text: str = ""
    ziel: str = ""
    symbol: str = "kalender"


def montag(t: date) -> date:
    return t - timedelta(days=t.weekday())


def erste(con: sqlite3.Connection, heute: date) -> date:
    """Die älteste Woche, in der etwas im Verlauf steht."""
    tag = con.execute("SELECT MIN(tag) FROM haushalt_verlauf").fetchone()[0]
    return montag(min(date.fromisoformat(tag), heute) if tag else heute)


def waehlen(con: sqlite3.Connection, roh: str, heute: date) -> date:
    """Der Montag der gewünschten Woche, höchstens eine Woche voraus. Unlesbares: diese Woche."""
    try:
        t = date.fromisoformat(roh)
    except ValueError:
        t = heute
    t = min(max(t, erste(con, heute)), montag(heute) + WOCHE)
    return montag(t)


def geschafft(con: sqlite3.Connection, von: date) -> list[Gruppe]:
    """Nach Bereich. Übersprungenes zählt nicht, Zurückgenommenes steht gar nicht im Verlauf."""
    out: dict[int | None, Gruppe] = {}
    for z in con.execute(
        "SELECT a.id, a.name, b.id AS bid, b.name AS bereich, b.symbol, COUNT(*) AS mal"
        " FROM haushalt_verlauf v JOIN haushalt_aufgabe a ON a.id = v.aufgabe_id"
        " LEFT JOIN haushalt_bereich b ON b.id = a.bereich_id"
        " WHERE v.tag BETWEEN ? AND ? AND v.art != 'uebersprungen'"
        " GROUP BY a.id ORDER BY b.id IS NULL, b.stelle, b.id, a.name COLLATE NOCASE",
        (von.isoformat(), (von + timedelta(days=6)).isoformat()),
    ):
        neu = Gruppe(z["bereich"] or "Ohne Bereich", z["symbol"] or "mehr", [])
        out.setdefault(z["bid"], neu).aufgaben.append((z["id"], z["name"], z["mal"]))
    return list(out.values())


def anzahl(gruppen: list[Gruppe]) -> int:
    return sum(mal for g in gruppen for _, _, mal in g.aufgaben)


def liegen(con: sqlite3.Connection, jetzt: datetime) -> list[haushalt.Zeile]:
    """Überfälliges ohne Pausiertes. Gerade Erledigtes bleibt kurz stehen, zum Zurücknehmen."""
    heute, ruhe = jetzt.astimezone(TZ).date(), haushalt.pause(con)
    return [
        z
        for z in haushalt.zeilen(con, jetzt)
        if z.faellig < heute and (z.eintrag or not z.a.ruht(heute, ruhe))
    ]


def bilanz(fertig: int, offen: int) -> str:
    """„12 Aufgaben geschafft, 2 liegen geblieben“, leer ohne beides."""
    teile = [(fertig, "geschafft"), (offen, "liegen geblieben")]
    teile = [f"{n} {{}}{was}" for n, was in teile if n]
    if not teile:
        return ""
    wort = "Aufgabe " if (fertig or offen) == 1 else "Aufgaben "
    return ", ".join([teile[0].format(wort), *(t.format("") for t in teile[1:])])


# --- Was kommt ---------------------------------------------------------------------------------


def _termine(termine, muell: str, jetzt: datetime) -> list[Kommt]:
    """Mehrtägiges steht einmal je Woche da, mit seinem letzten Tag."""
    heute, uhr = jetzt.date(), f"{jetzt:%H:%M}"
    ende = heute + timedelta(days=TAGE - 1)
    ganztags = {(t.kalender, t.titel, t.tag) for t in termine if not t.uhrzeit}
    alle = {(t.kalender, t.titel, t.tag) for t in termine}
    out = []
    for t in termine:
        if t.kalender == muell:
            out.append(Kommt(t.tag, MUELL, t.uhrzeit, t.titel, "Müllabfuhr", symbol="tonne"))
            continue
        letzter = t.tag
        while (t.kalender, t.titel, letzter + timedelta(days=1)) in ganztags:
            letzter += timedelta(days=1)
        gestern = (t.kalender, t.titel, t.tag - timedelta(days=1))
        steht_schon = not t.uhrzeit and gestern in alle and t.tag > heute and t.tag.weekday()
        vorbei = letzter == heute and "" < t.uhrzeit < uhr
        if steht_schon or vorbei:
            continue
        text = [f"{t.uhrzeit} Uhr"] if t.uhrzeit else []
        if letzter > t.tag:
            text.append(
                "dauert länger" if letzter >= ende else f"bis {haushalt.datum(letzter, heute)}"
            )
        out.append(Kommt(t.tag, TERMIN, t.uhrzeit, t.titel, ", ".join(text)))
    return out


def _fristen(con, aktive: list[str], heute: date, bis: date) -> list[Kommt]:
    """Jeder Tag wird so gefragt, als wäre er heute: So kommt auch, was sich erst dann meldet."""
    out: dict[tuple[str, str], Kommt] = {}
    andere, tag = [k for k in aktive if k != "haushalt"], heute
    while tag <= bis:
        for p in anstehend.alle(con, tag, andere):
            if p.faellig == tag and not p.zuruecknehmen:
                text = p.text.removeprefix("heute").removeprefix(", ")
                text = text.replace(" endet heute", " endet")
                k = Kommt(tag, FRIST, "", p.titel, text, p.ziel, p.symbol)
                out.setdefault((p.titel, p.ziel), k)
        tag += timedelta(days=1)
    return list(out.values())


def kommt(
    con: sqlite3.Connection,
    aktive: list[str],
    jetzt: datetime,
    termine=(),
    muell: str = "",
    pid: int | None = None,
) -> list[Kommt]:
    """Von heute bis zum Ende der nächsten Woche. Mit `pid` nur Aufgaben für diese Person."""
    jetzt = jetzt.astimezone(TZ)
    heute, ruhe = jetzt.date(), haushalt.pause(con)
    bis = montag(heute) + WOCHE + timedelta(days=6)
    out = _termine(termine, muell, jetzt) + _fristen(con, aktive, heute, bis)
    for a in haushalt.aufgaben(con):
        if a.faellig is None or a.faellig < heute or a.ruht(a.faellig, ruhe):
            continue
        if pid is None or a.fuer(pid):
            rang = FRIST if a.fest and (not a.abstand or a.abstand >= SELTEN) else AUFGABE
            text = ", ".join(filter(None, (a.geraet, a.wer)))
            ziel = f"/haushalt/aufgaben/{a.id}"
            out.append(Kommt(a.faellig, rang, "", a.name, text, ziel, a.symbol))
    out += [
        Kommt(
            g.garantie,
            FRIST,
            "",
            f"Garantie endet: {g.name}",
            ziel=f"/haushalt/geraete/{g.id}",
            symbol=g.symbol,
        )
        for g in haushalt.geraete(con)
        if g.garantie and g.garantie >= heute and not g.garantie_gesehen
    ]
    return sorted(k for k in out if k.tag <= bis)


def nach_tagen(liste: list[Kommt], von: date, bis: date) -> list[tuple[date, list[Kommt]]]:
    tage: dict[date, list[Kommt]] = {}
    for k in liste:
        if von <= k.tag <= bis:
            tage.setdefault(k.tag, []).append(k)
    return list(tage.items())


# --- Startseite und Nachricht ------------------------------------------------------------------


def zeile(con: sqlite3.Connection, aktive: list[str], jetzt: datetime) -> str:
    """Für die Startseite: sonntags ab Mittag, leer, wenn es nichts zu zeigen gibt."""
    jetzt = jetzt.astimezone(TZ)
    if "haushalt" not in aktive or jetzt.weekday() != SONNTAG or jetzt.hour < 12:
        return ""
    if text := bilanz(anzahl(geschafft(con, montag(jetzt.date()))), len(_offen(con, jetzt))):
        return text
    n = sum(k.tag > jetzt.date() for k in kommt(con, aktive, jetzt))
    return f"Nächste Woche {'steht 1 Punkt' if n == 1 else f'stehen {n} Punkte'} an" if n else ""


def _offen(con: sqlite3.Connection, jetzt: datetime) -> list[haushalt.Zeile]:
    return [z for z in liegen(con, jetzt) if not z.eintrag]


def _ausblick(liste: list[Kommt]) -> list[str]:
    """Höchstens zwei Zeilen: von Terminen, Fristen, Aufgaben und Müllabfuhr je das Erste."""
    gruppen = [[k for k in liste if k.rang == r] for r in WICHTIG]
    reihe = [k for k in chain.from_iterable(zip_longest(*gruppen)) if k]
    out = [
        " ".join(filter(None, (WOCHENTAGE[k.tag.weekday()][:2], k.uhrzeit, k.titel)))
        for k in sorted(reihe[:2])
    ]
    if out:
        out[0] = f"Nächste Woche: {out[0]}"
    if weitere := len(reihe) - len(out):
        out[-1] += f" und {weitere} weitere{'r Punkt' if weitere == 1 else ''}"
    return out


def _gelernt(con: sqlite3.Connection, pid: int, von: date) -> str:
    """„Gelernt: 2 Lektionen, 31 Karten“, leer ohne beides."""
    w = lernen.woche(con, pid, von)
    teile = [(w.lektionen, "Lektion", "en"), (w.karten, "Karte", "n"), (w.stufen, "Stufe", "n")]
    teile = [f"{n} {wort}{mehr if n > 1 else ''}" for n, wort, mehr in teile if n]
    return f"Gelernt: {', '.join(teile)}" if teile else ""


def text(state, pid: int, jetzt: datetime, warten: bool = True) -> str:
    """Die Nachricht am Sonntag, leer ohne Inhalt. Ohne `warten` nur mit schon geladenen
    Terminen."""
    jetzt = jetzt.astimezone(TZ)
    heute = jetzt.date()
    try:
        termine, muell = termine_holen(state, heute, TAGE, warten)
    except DienstFehler as e:
        log.warning("Rückblick ohne Kalender: %s", e)
        termine, muell = [], ""
    with state.db.lesen() as con:
        aktive = einstellungen.aktive_bereiche(con, state.bereiche)
        stand = bilanz(anzahl(geschafft(con, montag(heute))), len(_offen(con, jetzt)))
        liste = kommt(con, aktive, jetzt, termine or [], muell, pid)
        gelernt = _gelernt(con, pid, montag(heute)) if "lernen" in aktive else ""
    ab = montag(heute) + WOCHE
    return "\n".join(filter(None, [stand, gelernt, *_ausblick([k for k in liste if k.tag >= ab])]))
