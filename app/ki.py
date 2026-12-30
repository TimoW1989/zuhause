"""Zugang zum Sprachmodell für Lernen und Rezepte: Modelle je Rolle, Grenzen und Kosten.

Vor jeder Anfrage steht eine Schätzung im Buch, danach der Betrag, den der Anbieter nennt. Bleibt
die Antwort aus oder startet die App neu, gilt die Schätzung weiter: So rechnet das Dashboard sich
nie arm. Preise kommen aus der Modellliste des Anbieters und stehen nirgends fest im Programm.
"""

from __future__ import annotations

import math
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from app import einstellungen
from app.config import TZ
from app.dienste import sprachmodell
from app.dienste.abruf import DienstFehler
from app.dienste.sprachmodell import Antwort, Modell, Preis
from app.einstellungen import EingabeFehler, Verbindung

GRENZE, GRENZE_MAX = 100, 5000  # Anfragen im Monat
GELD, GELD_MAX = 500, 100_000  # Cent im Monat
PREISE_GELTEN_S = 12 * 3600
PRUEFEN_HILFE = {
    401: " Bitte noch einmal vollständig kopieren und hier einfügen.",
    402: " Bitte dort aufladen oder das Limit des Schlüssels erhöhen, dann noch einmal prüfen.",
}
# So viele Fehlschläge hintereinander binnen einer Stunde, dann ist Pause: Sie zählen nicht als
# Anfragen, endlos wiederholen soll sich trotzdem nichts. Ein gelungenes „Prüfen“ hebt sie auf.
FEHLSCHLAEGE_MAX = 10
ANTWORT_ERWARTET = 1500  # Token, wenn eine Aufgabe nichts anderes sagt
# Aufgaben mit eigenem Modell. Rezepte nehmen das allgemeine; die Auswahl steht in modellwahl.py
ROLLEN = ("sammeln", "planen", "lektion")


# --- Zugang und Modelle ------------------------------------------------------------------------


def modelle(con: sqlite3.Connection) -> dict[str, str]:
    return einstellungen.lesen(con, "sprachmodell_rollen", {})


def zugang(
    con: sqlite3.Connection, secret_key: str, rolle: str = ""
) -> tuple[Verbindung, str] | None:
    """Verbindung und Modellname. Ohne eigenes Modell für die Rolle gilt das allgemeine."""
    v = einstellungen.verbindung(con, "sprachmodell", secret_key)
    modell = modelle(con).get(rolle) or einstellungen.lesen(con, "sprachmodell_modell", "")
    return (v, modell) if v and modell else None


def kann_suchen(con: sqlite3.Connection, secret_key: str) -> bool:
    z = zugang(con, secret_key)
    return z is not None and sprachmodell.ist_openrouter(z[0])


GRENZE_AENDERN = "Ändern kann sie, wer „Zuhause“ verwaltet, unter Lernen, Einstellungen."


# --- Buch --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Stand:
    anfragen: int
    grenze: int
    betrag: float  # Dollar, in diesem Monat
    geld: float
    geschaetzt: bool  # ein Teil des Betrags ist geschätzt
    unbekannt: int  # Anfragen, deren Preis niemand nennt
    fehlschlaege: int = 0  # hintereinander in der letzten Stunde

    @property
    def frei(self) -> float:
        return max(0.0, self.geld - self.betrag)

    @property
    def voll(self) -> str:
        """Warum gerade nichts startet, sonst leer."""
        if self.anfragen >= self.grenze:
            return (
                f"Die Obergrenze von {self.grenze} Anfragen im Monat ist erreicht. {GRENZE_AENDERN}"
            )
        if round(self.frei, 6) <= 0:  # Summen von Kommazahlen treffen die Null selten genau
            return f"Die Obergrenze von {dollar(self.geld)} im Monat ist erreicht. {GRENZE_AENDERN}"
        if self.fehlschlaege >= FEHLSCHLAEGE_MAX:
            return (
                f"Die letzten {self.fehlschlaege} Anfragen an das Sprachmodell sind gescheitert."
                " Bitte in einer Stunde noch einmal, oder unter Einstellungen, Verbindungen neu"
                " prüfen lassen."
            )
        return ""

    def reicht(self, schaetzung: float | None) -> str:
        if self.voll or schaetzung is None or schaetzung <= self.frei:
            return self.voll
        rest = "ist fast nichts mehr" if self.frei < 0.01 else f"sind noch {dollar(self.frei)}"
        return (
            f"Das kostet geschätzt {dollar(schaetzung)}, von der Obergrenze"
            f" ({dollar(self.geld)} im Monat) {rest} frei. {GRENZE_AENDERN}"
        )


def dollar(betrag: float) -> str:
    """„0,60 $“, Kleinstes als „unter 0,01 $“."""
    if 0 < betrag < 0.01:
        return "unter 0,01 $"
    return f"{betrag:.2f}".replace(".", ",") + " $"


def _monat() -> str:
    return f"{datetime.now(TZ):%Y-%m}"


def stand(con: sqlite3.Connection) -> Stand:
    monat = _monat()
    z = con.execute("SELECT anzahl FROM lernen_anfragen WHERE monat = ?", (monat,)).fetchone()
    k = con.execute(
        "SELECT COALESCE(SUM(betrag), 0) AS betrag, COALESCE(SUM(betrag IS NULL), 0) AS unbekannt,"
        " COALESCE(SUM(stand IN ('offen', 'geschaetzt') AND betrag > 0), 0) AS geschaetzt"
        " FROM ki_kosten WHERE monat = ?",
        (monat,),
    ).fetchone()
    # „offen“ ist gerade unterwegs und sagt noch nichts
    seit = (datetime.now(TZ) - timedelta(hours=1)).isoformat(timespec="seconds")
    fehlschlaege = con.execute(
        "SELECT COUNT(*) FROM ki_kosten WHERE gescheitert AND zeit > ? AND id > (SELECT"
        " COALESCE(MAX(id), 0) FROM ki_kosten WHERE NOT gescheitert AND stand != 'offen')",
        (seit,),
    ).fetchone()[0]
    return Stand(
        anfragen=z["anzahl"] if z else 0,
        grenze=einstellungen.lesen(con, "sprachmodell_grenze", GRENZE),
        betrag=k["betrag"],
        geld=einstellungen.lesen(con, "sprachmodell_geld", GELD) / 100,
        geschaetzt=bool(k["geschaetzt"]),
        unbekannt=k["unbekannt"],
        fehlschlaege=fehlschlaege,
    )


def verbrauch(con: sqlite3.Connection) -> tuple[int, int]:
    """Anfragen in diesem Monat und die Obergrenze."""
    s = stand(con)
    return s.anfragen, s.grenze


def geld_lesen(roh: str) -> int:
    """„5“, „5,50“ oder „5 $“ in Cent."""
    text = roh.replace("$", "").strip().replace(",", ".")
    if not re.fullmatch(r"\d{1,6}(\.\d{1,2})?", text, re.ASCII):
        raise EingabeFehler("Dollar im Monat: Bitte einen Betrag wie 5 oder 5,50 eingeben.")
    cent = round(float(text) * 100)
    if cent > GELD_MAX:
        raise EingabeFehler(f"Dollar im Monat: Bitte höchstens {GELD_MAX // 100}.")
    return cent


def buchen(con: sqlite3.Connection, zweck: str, modell: str, schaetzung: float | None) -> int:
    con.execute(
        "INSERT INTO lernen_anfragen VALUES (?, 1)"
        " ON CONFLICT (monat) DO UPDATE SET anzahl = anzahl + 1",
        (_monat(),),
    )
    return con.execute(
        "INSERT INTO ki_kosten (monat, zeit, zweck, modell, betrag, stand)"
        " VALUES (?, ?, ?, ?, ?, 'offen')",
        (_monat(), datetime.now(TZ).isoformat(timespec="seconds"), zweck, modell, schaetzung),
    ).lastrowid


def _gescheitert(state, bid: int, e: DienstFehler) -> None:
    """Abgelehnt oder nie angekommen kostet nichts und zählt nicht als Anfrage. Ohne lesbare
    Antwort weiß man es nicht."""
    nichts = type(e) is DienstFehler and e.status != 200
    satz = "betrag = 0, stand = 'gerechnet', gescheitert = 1" if nichts else "stand = 'geschaetzt'"
    with state.db.schreiben() as con:
        con.execute(f"UPDATE ki_kosten SET {satz} WHERE id = ?", (bid,))  # noqa: S608
        if nichts:
            con.execute(
                "UPDATE lernen_anfragen SET anzahl = MAX(anzahl - 1, 0)"
                " WHERE monat = (SELECT monat FROM ki_kosten WHERE id = ?)",
                (bid,),
            )


def abrechnen(con: sqlite3.Connection, bid: int, a: Antwort, p: Preis | None) -> float | None:
    """Der genannte Betrag, sonst gerechnet aus genannten Token, sonst bleibt die Schätzung."""
    if a.kosten is not None:
        betrag, art = a.kosten, "genannt"
    elif a.token and p and (not a.suchen or p.suche is not None):
        betrag = rechnen(p, *a.token, a.suchen)
        art = "gerechnet"
    else:
        con.execute("UPDATE ki_kosten SET stand = 'geschaetzt' WHERE id = ?", (bid,))
        return con.execute("SELECT betrag FROM ki_kosten WHERE id = ?", (bid,)).fetchone()[0]
    con.execute("UPDATE ki_kosten SET betrag = ?, stand = ? WHERE id = ?", (betrag, art, bid))
    return betrag


# --- Preise und Schätzung ----------------------------------------------------------------------


def liste(state, v: Verbindung) -> dict[str, Modell]:
    """Die Modelle des Anbieters. Leer: Er nennt keine, oder die Liste ist gerade nicht zu haben."""
    try:
        return state.speicher.holen(
            ("ki-modelle", v.adresse),
            PREISE_GELTEN_S,
            lambda: sprachmodell.modelle(v, state.transport),
        )
    except DienstFehler:
        return {}


def preis(state, v: Verbindung, modell: str) -> Preis | None:
    """`None`: Der Anbieter nennt keinen, oder die Liste ist gerade nicht zu haben."""
    m = liste(state, v).get(modell)
    return m.preis if m else None


def token(nachrichten: list[dict]) -> int:
    """Grob nach oben: deutscher Text hat etwa drei Zeichen je Token."""
    summe = 0
    for n in nachrichten:
        teile = n["content"] if isinstance(n["content"], list) else [{"text": n["content"]}]
        for t in teile:
            summe += math.ceil(len(t["text"]) / 3) if "text" in t else 2000
    return summe


def rechnen(p: Preis | None, ein: int, aus: int, suchen: int = 0) -> float | None:
    if p is None or (suchen and p.suche is None):
        return None
    je_ein, je_aus = p.satz(ein)
    return ein * je_ein + aus * je_aus + suchen * (p.suche or 0)


def schaetzen(
    state, rolle: str, nachrichten: list[dict], aus: int, suchen: int = 0, dazu: int = 0
) -> float | None:
    with state.db.lesen() as con:
        z = zugang(con, state.settings.secret_key, rolle)
    if z is None:
        return None
    return rechnen(preis(state, *z), token(nachrichten) + dazu, aus, suchen)


# --- Anfragen ----------------------------------------------------------------------------------


def anfrage(
    state,
    nachrichten: list[dict],
    rolle: str = "",
    zweck: str = "Rezept",
    aus: int = ANTWORT_ERWARTET,
    suchen: int = 0,
    dazu: int = 0,
    **mehr,
) -> tuple[Antwort, float | None]:
    """Prüft die Grenzen, bucht, fragt und rechnet ab. `aus` und `dazu` sind erwartete Token."""
    with state.db.lesen() as con:
        z = zugang(con, state.settings.secret_key, rolle)
    if z is None:
        raise DienstFehler("Es ist kein Sprachmodell verbunden.")
    p = preis(state, *z)
    schaetzung = rechnen(p, token(nachrichten) + dazu, aus, suchen)
    with state.db.schreiben() as con:
        if grund := stand(con).reicht(schaetzung):
            raise DienstFehler(grund)
        bid = buchen(con, zweck, z[1], schaetzung)
    try:
        a = sprachmodell.anfragen(*z, nachrichten, state.transport, **mehr)
    except DienstFehler as e:
        _gescheitert(state, bid, e)
        raise
    with state.db.schreiben() as con:
        return a, abrechnen(con, bid, a, p)


def _kennt(modelle: dict[str, Modell], modell: str, openrouter: bool) -> bool:
    """Zusätze wie „:nitro“ und eigene Vorlagen („@preset/…“) nennt OpenRouter in der Liste nicht,
    und bei Ollama darf „:latest“ fehlen."""
    if openrouter:
        return modell.startswith("@") or modell in modelle or modell.partition(":")[0] in modelle
    return modell in modelle or f"{modell}:latest" in modelle


def _unbekannt(modelle: dict[str, Modell], modell: str, openrouter: bool) -> str:
    text = f"Das Modell „{modell}“ kennt der Anbieter nicht."
    if not openrouter:
        text += f" Er nennt zum Beispiel: {', '.join(list(modelle)[:5])}."
    return text


def pruefen(state, v: Verbindung, modell: str, rollen: list[str]) -> dict[str, Modell]:
    """Neue Verbindung: eine kleine Anfrage. Die Modelle der Rollen stehen kostenlos in der Liste.

    Gezählt wird immer, die Grenzen gelten hier nicht: Sonst ließe sich nichts mehr einrichten.
    Zurück kommt die frische Modellliste, leer, wenn es keine gibt.
    """
    openrouter = sprachmodell.ist_openrouter(v)
    try:
        modelle = sprachmodell.modelle(v, state.transport)
    except DienstFehler:
        modelle = {}
    for m in rollen if modelle else ():
        if not _kennt(modelle, m, openrouter):
            raise EingabeFehler(_unbekannt(modelle, m, openrouter))
    p = modelle[modell].preis if modell in modelle else None
    with state.db.schreiben() as con:
        bid = buchen(con, "Verbindung prüfen", modell, rechnen(p, 50, 50))
    try:
        a = sprachmodell.pruefen(v, modell, state.transport)
    except DienstFehler as e:
        _gescheitert(state, bid, e)
        if e.status in (400, 404) and modelle and not _kennt(modelle, modell, openrouter):
            raise EingabeFehler(_unbekannt(modelle, modell, openrouter)) from None
        raise DienstFehler(str(e) + PRUEFEN_HILFE.get(e.status, ""), e.status) from None
    with state.db.schreiben() as con:
        abrechnen(con, bid, a, p)
    return modelle


# --- Was hinausgeht ----------------------------------------------------------------------------

_MAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_FON = re.compile(r"(?<![\d/])(?:\+\d{2}|0)[\d /()-]{8,}\d")


def ohne_persoenliches(text: str, namen: list[str]) -> str:
    text = _FON.sub("…", _MAIL.sub("…", text))
    for name in sorted((n for n in namen if len(n) > 1), key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(name)}s?(?!\w)", "…", text, flags=re.IGNORECASE)
    return text


def namen(con: sqlite3.Connection) -> list[str]:
    return [z["name"] for z in con.execute("SELECT name FROM person")]
