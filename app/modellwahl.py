"""Welche Sprachmodelle die Einstellungen anbieten, was sie ungefähr kosten und was sich ändert.

Hier steht die ganze Kuratierung. OpenRouter führt jede Reihe unter „~anbieter/reihe-latest“, das
ist immer das neueste Modell der Reihe. Angeboten wird davon nur, was die Liste gerade nennt und
was die Aufgabe kann. Gewechselt wird nie von selbst, Hinweise nennen Preis alt und neu.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from app import einstellungen, ki, lernauftrag, recherche, rezeptauftrag
from app.dienste.sprachmodell import Modell, Preis

REIHEN = {
    "~z-ai/glm-flash-latest": "GLM Flash",
    "~deepseek/deepseek-flash-latest": "DeepSeek Flash",
    "~openai/gpt-luna-latest": "GPT Luna",
    "~anthropic/claude-haiku-latest": "Claude Haiku",
    "~z-ai/glm-latest": "GLM",
    "~google/gemini-flash-latest": "Gemini Flash",
    "~openai/gpt-sol-latest": "GPT Sol",
    "~anthropic/claude-sonnet-latest": "Claude Sonnet",
    "~google/gemini-pro-latest": "Gemini Pro",
    "~anthropic/claude-opus-latest": "Claude Opus",
}


@dataclass(frozen=True)
class Aufgabe:
    name: str
    hilfe: str
    einheit: tuple[str, str]
    umfang: Callable[[], tuple[int, int, int]]  # Token hinein, heraus, Suchen
    empfohlen: str
    reihen: tuple[str, ...]
    braucht: str = ""  # Feld von Modell
    fehlt: str = ""


# „modell“ ist das allgemeine Modell. Es liest die Rezepte und gilt für alles ohne eigene Wahl.
AUFGABEN = {
    "modell": Aufgabe(
        "Rezepte lesen",
        "Aus Text und Fotos.",
        ("Rezept", "Rezepte"),
        rezeptauftrag.umfang,
        "~anthropic/claude-haiku-latest",
        (
            "~z-ai/glm-flash-latest",
            "~openai/gpt-luna-latest",
            "~anthropic/claude-haiku-latest",
            "~google/gemini-flash-latest",
            "~anthropic/claude-sonnet-latest",
        ),
        "bilder",
        "kann keine Fotos lesen",
    ),
    "sammeln": Aufgabe(
        "Quellen sammeln",
        "Sucht im Netz, der Preis enthält die Suchen.",
        ("Recherche", "Recherchen"),
        lambda: recherche.umfang("sammeln"),
        "~anthropic/claude-haiku-latest",
        # nur Reihen, für die OpenRouter auch den Preis einer Suche nennt
        (
            "~openai/gpt-luna-latest",
            "~anthropic/claude-haiku-latest",
            "~google/gemini-flash-latest",
            "~openai/gpt-sol-latest",
            "~anthropic/claude-sonnet-latest",
        ),
        "werkzeuge",
        "kann nicht im Netz suchen",
    ),
    "planen": Aufgabe(
        "Lernplan schreiben",
        "Einmal je Thema, hier lohnt sich ein starkes Modell.",
        ("Plan", "Pläne"),
        lambda: recherche.umfang("planen"),
        "~anthropic/claude-opus-latest",
        (
            "~z-ai/glm-latest",
            "~openai/gpt-sol-latest",
            "~anthropic/claude-sonnet-latest",
            "~google/gemini-pro-latest",
            "~anthropic/claude-opus-latest",
        ),
    ),
    "lektion": Aufgabe(
        "Lektionen und Tutor",
        "Schreibt Lektionen und beantwortet Fragen dazu.",
        ("Lektion", "Lektionen"),
        lernauftrag.lektion_umfang,
        "~anthropic/claude-sonnet-latest",
        (
            "~deepseek/deepseek-flash-latest",
            "~anthropic/claude-haiku-latest",
            "~google/gemini-flash-latest",
            "~openai/gpt-sol-latest",
            "~anthropic/claude-sonnet-latest",
            "~anthropic/claude-opus-latest",
        ),
    ),
}
ANDERES = "anderes"  # Wert im Dropdown, dann gilt das Textfeld darunter
BALD = timedelta(days=90)  # so nah am Ablauf wird nichts mehr angeboten, Gewähltes gemeldet
SPUERBAR = 0.2  # Anteil, ab dem eine Preisänderung gemeldet wird


# --- Preis in Alltagssprache -------------------------------------------------------------------


def betrag(aufgabe: str, p: Preis | None) -> float | None:
    return ki.rechnen(p, *AUFGABEN[aufgabe].umfang())


def kosten(aufgabe: str, p: Preis | None, ab: float = 0.01) -> str:
    """„etwa 0,04 $ je Lektion“; Kleines für hundert, sonst sähe alles gleich aus.

    Unter `ab` Dollar gilt etwas als klein."""
    b, (eins, viele) = betrag(aufgabe, p), AUFGABEN[aufgabe].einheit
    if b is None:
        return "Preis unbekannt"
    if b == 0:
        return "kostenlos"
    if b >= ab:
        return f"etwa {ki.dollar(b)} je {eins}"
    return f"100 {viele} {'etwa ' if b >= 0.0001 else ''}{ki.dollar(b * 100)}"


def vergleich(aufgabe: str, alt: Preis | None, neu: Preis | None) -> tuple[str, str]:
    """Beide in derselben Einheit, sonst ließe sich „0,01 $ je“ nicht mit „100 für“ vergleichen."""
    klein = any(0 < (betrag(aufgabe, p) or 0) < 0.01 for p in (alt, neu))
    ab = float("inf") if klein else 0.01
    return kosten(aufgabe, alt, ab), kosten(aufgabe, neu, ab)


# --- Reihen ------------------------------------------------------------------------------------

_VERSION = re.compile(r"[vk]?\d+(\.\d+)*")


def ist_reihe(kennung: str) -> bool:
    return kennung.startswith("~")


def _stamm(kennung: str) -> str:
    """„anthropic/claude-haiku-5.5“ und „~anthropic/claude-haiku-latest“: „anthropic/claude-haiku“.

    Zu welcher Reihe eine ältere Version gehört, sagt die Liste nicht, das geht nur am Namen.
    """
    anbieter, _, name = kennung.removeprefix("~").partition("/")
    teile = [t for t in name.split("-") if t != "latest" and not _VERSION.fullmatch(t)]
    return f"{anbieter}/{'-'.join(teile)}"


def _kann(m: Modell, aufgabe: str) -> bool:
    braucht = AUFGABEN[aufgabe].braucht
    return not braucht or getattr(m, braucht) is not False


def _laeuft_ab(m: Modell, heute: date) -> bool:
    return m.ablauf is not None and m.ablauf <= heute + BALD


def _finden(liste: dict[str, Modell], kennung: str) -> Modell | None:
    """Zusätze wie „:nitro“ stehen nicht in der Liste, das Modell selbst schon."""
    return liste.get(kennung) or liste.get(kennung.partition(":")[0])


def nachfolger(
    liste: dict[str, Modell], kennung: str, aufgaben: list[str], heute: date
) -> Modell | None:
    """Das neueste Modell derselben Reihe, wenn es neuer ist und die Aufgaben auch kann."""
    if ist_reihe(kennung) or ":" in kennung:
        return None
    alt, stamm = liste.get(kennung), _stamm(kennung)
    ziele = [
        liste[r.ziel]
        for r in liste.values()
        if ist_reihe(r.kennung) and ":" not in r.kennung and _stamm(r.kennung) == stamm
        if r.ziel in liste and r.ziel != kennung
    ]
    passend = [
        m
        for m in ziele
        if (alt is None or m.erschienen > alt.erschienen)
        and not _laeuft_ab(m, heute)
        and all(_kann(m, a) for a in aufgaben)
    ]
    return max(passend, key=lambda m: m.erschienen, default=None)


def name(liste: dict[str, Modell], kennung: str) -> str:
    m = liste.get(kennung)
    return REIHEN.get(kennung) or (m.name if m else kennung)


# --- Auswahl -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Feld:
    """Ein Dropdown: Gruppen aus (Überschrift, [(Kennung, Text)])."""

    kennung: str
    name: str
    hilfe: str
    gruppen: list[tuple[str, list[tuple[str, str]]]]
    gewaehlt: str
    text: str  # im Feld „Anderes Modell“


def feld(
    aufgabe: str, liste: dict[str, Modell], heute: date, gewaehlt: str = "", text: str = ""
) -> Feld:
    """Ohne `gewaehlt` ist die Empfehlung ausgewählt. Gewähltes bleibt immer in der Auswahl.

    Ohne Liste stehen die Reihen ohne Preis da, damit alles bedienbar bleibt.
    """
    a = AUFGABEN[aufgabe]
    reihen = [k for k in a.reihen if not liste or (k in liste and _kann(liste[k], aufgabe))]
    preise = {k: betrag(aufgabe, liste[k].preis) if k in liste else None for k in reihen}
    if liste:
        reihen.sort(key=lambda k: (preise[k] is None, preise[k] or 0))

    def zeile(k: str) -> tuple[str, str]:
        teile = [name(liste, k) + (" (empfohlen)" if k == a.empfohlen else "")]
        if m := _finden(liste, k):
            teile.append(kosten(aufgabe, m.preis))
        return k, ", ".join(teile)

    fest = [
        m.kennung
        for m in (liste.get(liste[k].ziel) for k in reihen if k in liste)
        if m and _kann(m, aufgabe) and not _laeuft_ab(m, heute)
    ]
    if not gewaehlt:
        gewaehlt = a.empfohlen if a.empfohlen in reihen else next(iter(reihen), ANDERES)
    gruppen = [
        ("Immer das neueste der Reihe", [zeile(k) for k in reihen]),
        ("Feste Version", [zeile(k) for k in dict.fromkeys(fest)]),
    ]
    if gewaehlt not in (*reihen, *fest, ANDERES):
        gruppen.insert(0, ("Bisher gewählt", [zeile(gewaehlt)]))
    hilfe = a.hilfe
    if m := _finden(liste, gewaehlt):  # am Handy schneidet das geschlossene Dropdown den Preis ab
        ziel = liste.get(m.ziel) if ist_reihe(gewaehlt) else None
        gerade = f"gerade {ziel.name}, " if ziel else ""
        hilfe += f" {name(liste, gewaehlt)}: {gerade}{kosten(aufgabe, m.preis)}."
    return Feld(aufgabe, a.name, hilfe, [g for g in gruppen if g[1]], gewaehlt, text)


# --- Hinweise ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Hinweis:
    modell: str
    titel: str
    saetze: list[str]
    nachfolger: Modell | None
    preis_geaendert: bool


def benutzt(con: sqlite3.Connection) -> dict[str, list[str]]:
    """Kennung des Modells → Aufgaben, für die es gerade gilt."""
    allgemein, rollen = einstellungen.lesen(con, "sprachmodell_modell", ""), ki.modelle(con)
    aus: dict[str, list[str]] = {}
    for a in AUFGABEN:
        if m := rollen.get(a) or allgemein:
            aus.setdefault(m, []).append(a)
    return aus


def _preissatz(aufgaben: list[str], alt: Preis, neu: Preis) -> str:
    """Nennt die Aufgabe, bei der sich am meisten ändert. Leer, wenn es nicht spürbar ist."""
    groesste, satz = 0.0, ""
    for a in aufgaben:
        vorher, jetzt = betrag(a, alt), betrag(a, neu)
        if vorher is None or jetzt is None or vorher == jetzt:
            continue
        anteil = abs(jetzt - vorher) / vorher if vorher else 1.0
        if anteil >= SPUERBAR - 1e-9 and anteil > groesste:
            wohin = "teurer" if jetzt > vorher else "günstiger"
            groesste, (frueher, heute) = anteil, vergleich(a, alt, neu)
            satz = (
                f"Seit deiner Auswahl {wohin} geworden: bisher {frueher},"
                f" jetzt {heute}. Die Grenze im Monat gilt weiter."
            )
    return satz


def hinweise(
    liste: dict[str, Modell],
    benutzte: dict[str, list[str]],
    gemerkt: dict[str, list],
    heute: date,
) -> list[Hinweis]:
    """Was sich an den gewählten Modellen geändert hat. Ohne Liste weiß man nichts."""
    aus = []
    for kennung, aufgaben in benutzte.items() if liste else ():
        m, saetze, preissatz = _finden(liste, kennung), [], ""
        neu = nachfolger(liste, kennung, aufgaben, heute)
        if m is None:
            if kennung.startswith("@"):  # eigene Vorlage bei OpenRouter, steht nie in der Liste
                continue
            saetze.append("Der Anbieter führt dieses Modell nicht mehr. Bitte wechseln.")
        else:
            if m.ablauf and _laeuft_ab(m, heute):
                war = m.ablauf < heute
                saetze.append(
                    f"{'War nur bis' if war else 'Gibt es nur noch bis'} {m.ablauf:%d.%m.%Y}"
                    f"{' verfügbar' if war else ''}."
                )
                if not neu:
                    saetze.append("Bitte unten ein anderes wählen.")
            for a in aufgaben:
                if not _kann(m, a):
                    saetze.append(f"{AUFGABEN[a].name}: Dieses Modell {AUFGABEN[a].fehlt}.")
            if kennung in gemerkt and m.preis:
                preissatz = _preissatz(aufgaben, Preis(*gemerkt[kennung]), m.preis)
        if neu:
            alt, dann = vergleich(aufgaben[0], m.preis if m else None, neu.preis)
            if m is None:
                preis = dann
            else:
                preis = f"weiter {dann}" if alt == dann else f"bisher {alt}, dann {dann}"
            saetze.append(f"Neuer in derselben Reihe ist {neu.name}: {preis}.")
        if preissatz:
            saetze.append(preissatz)
        if saetze:
            wofuer = ", ".join(AUFGABEN[a].name for a in aufgaben)
            titel = f"{name(liste, kennung)} ({wofuer})"
            aus.append(Hinweis(kennung, titel, saetze, neu, bool(preissatz)))
    return aus


# --- Speichern ---------------------------------------------------------------------------------


def gemerkt(con: sqlite3.Connection) -> dict[str, list]:
    """Kennung → Preis bei der Auswahl, als [hinein, heraus, Suche, Stufen]."""
    return einstellungen.lesen(con, "sprachmodell_preise", {})


def merken(con: sqlite3.Connection, liste: dict[str, Modell], neu: str = "") -> None:
    """Hält zu jedem benutzten Modell den Preis fest. Was schon dasteht, gilt weiter, außer `neu`:
    Sonst verschwände der Hinweis, nur weil jemand den Schlüssel tauscht."""
    alt, aus = gemerkt(con), {}
    for k in benutzt(con):
        m = _finden(liste, k)
        if k in alt and k != neu:
            aus[k] = alt[k]
        elif m and m.preis:
            aus[k] = [m.preis.ein, m.preis.aus, m.preis.suche, m.preis.stufen]
    einstellungen.setzen(con, "sprachmodell_preise", aus)


def speichern(
    con: sqlite3.Connection, modell: str, rollen: dict[str, str], liste: dict[str, Modell]
) -> None:
    einstellungen.setzen(con, "sprachmodell_modell", modell)
    einstellungen.setzen(con, "sprachmodell_rollen", rollen)
    merken(con, liste)


def wechseln(con: sqlite3.Connection, von: str, auf: str, liste: dict[str, Modell]) -> None:
    """Ersetzt ein Modell überall, wo es gewählt ist."""
    if einstellungen.lesen(con, "sprachmodell_modell", "") == von:
        einstellungen.setzen(con, "sprachmodell_modell", auf)
    rollen = {r: auf if m == von else m for r, m in ki.modelle(con).items()}
    einstellungen.setzen(con, "sprachmodell_rollen", rollen)
    merken(con, liste)
