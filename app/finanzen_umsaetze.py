"""Liest Kontoauszüge deutscher Banken (CSV) und findet darin wiederkehrende Zahlungen.

Die Umsätze bleiben im Arbeitsspeicher dieser einen Anfrage und werden nirgends gespeichert.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from functools import partial
from itertools import pairwise

from app.einstellungen import EingabeFehler
from app.finanzen_rechnen import RHYTHMEN
from app.geld import cent, monatsende, plus_monate

GROESSE_MAX = 5 * 1024 * 1024
KOPF_SUCHEN = 40  # manche Banken stellen Kontonummer und Saldo voran
VORSCHLAEGE_MAX = 60

# Spaltennamen ohne Umlaute, Leer- und Sonderzeichen; die erste gefundene gilt
SPALTEN = {
    "tag": (
        "buchungstag",
        "buchungsdatum",
        "buchung",
        "datum",
        "date",
        "bookingdate",
        "valuta",
        "wertstellung",
        "valutadatum",
        "wertstellungsdatum",
    ),
    "betrag": (
        "betrag",
        "betrageur",
        "betragineur",
        "umsatz",
        "umsatzineur",
        "umsatzeur",
        "amount",
        "amounteur",
    ),
    "soll": ("soll", "solleur", "belastung", "ausgang"),
    "haben": ("haben", "habeneur", "gutschrift", "eingang"),
    "zeichen": ("sollhaben", "sh", "sollhabenkennzeichen", "kennzeichen"),
    "wer": (
        "beguenstigterzahlungspflichtiger",
        "auftraggeberempfaenger",
        "auftraggeberbeguenstigter",
        "beguenstigterauftraggeber",
        "empfaengerauftraggeber",
        "auftraggeberzahlungsempfaenger",
        "namezahlungsbeteiligter",
        "partnername",
        "gegenkontoinhaber",
        "payee",
        "name",
    ),
    "empfaenger": ("zahlungsempfaengerin", "zahlungsempfaenger", "empfaenger"),
    "zahler": ("zahlungspflichtiger", "zahlungspflichtige", "auftraggeber"),
    "zweck": (
        "verwendungszweck",
        "vorgangverwendungszweck",
        "paymentreference",
        "buchungstext",
        "beschreibung",
    ),
}


@dataclass(frozen=True)
class Umsatz:
    tag: date
    betrag: int
    wer: str


def _entschluesseln(daten: bytes) -> str:
    if daten[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return daten.decode("utf-16", "replace")
    try:
        return daten.decode("utf-8-sig")
    except UnicodeDecodeError:
        return daten.decode("cp1252", "replace")


def _schlicht(text: str) -> str:
    text = text.casefold()
    for von, nach in (("ä", "ae"), ("ö", "oe"), ("ü", "ue")):
        text = text.replace(von, nach)
    return re.sub(r"[^a-z]", "", text)


def _tag(text: str) -> date | None:
    text = text.strip()[:10].strip()
    for muster in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, muster).date()
        except ValueError:
            continue
    return None


def _spalten(zeile: list[str]) -> dict[str, int]:
    namen = [_schlicht(z) for z in zeile]
    return {
        art: namen.index(treffer)
        for art, moeglich in SPALTEN.items()
        if (treffer := next((m for m in moeglich if m in namen), None))
    }


def _tabelle(text: str) -> tuple[dict[str, int], list[list[str]]]:
    """Trennzeichen und Kopfzeile finden: die erste Zeile mit Datum und Betrag."""
    for trenner in ";,\t|":
        try:
            zeilen = list(csv.reader(io.StringIO(text, newline=""), delimiter=trenner))
        except csv.Error:
            continue
        for i, zeile in enumerate(zeilen[:KOPF_SUCHEN]):
            s = _spalten(zeile)
            if "tag" in s and ("betrag" in s or ("soll" in s and "haben" in s)):
                return s, zeilen[i + 1 :]
    raise EingabeFehler(
        "In der Datei fehlt eine Kopfzeile mit Datum und Betrag. "
        "Bitte den Export der Bank im Format CSV wählen."
    )


def _feld(zeile: list[str], s: dict[str, int], art: str) -> str:
    return " ".join(zeile[s[art]].split()) if art in s and s[art] < len(zeile) else ""


def _wer(zeile: list[str], s: dict[str, int], wert: int) -> str:
    feld = partial(_feld, zeile, s)
    text = feld("empfaenger" if wert < 0 else "zahler") or feld("wer")
    if not text:
        text = feld("zweck")[:500]
        # Manche Banken schreiben alles in ein Feld: „Auftraggeber: Name Buchungstext: …“
        if m := re.search(r"(?:Auftraggeber|Empfänger):\s*(.+?)\s*(?:\b[\w/]+:|$)", text):
            text = m[1]
        # Nummern und was darauf folgt wechseln jeden Monat
        text = re.split(r"\s(?=\S*\d{3})|End-to-End|EREF|MREF|SVWZ", text)[0]
    return text.strip(" ,;/-")[:80]


def lesen(daten: bytes) -> list[Umsatz]:
    if not daten:
        raise EingabeFehler("Bitte eine Datei auswählen.")
    if len(daten) > GROESSE_MAX:
        raise EingabeFehler("Die Datei ist größer als 5 MB.")
    s, zeilen = _tabelle(_entschluesseln(daten))
    # Ältere Exporte der Volksbanken: S oder H steht in einer Spalte ohne Namen
    if "zeichen" not in s and "betrag" in s:
        gebucht = [z for z in zeilen if _tag(_feld(z, s, "tag"))]
        for i in range(min(max(map(len, gebucht), default=0), 100)):
            werte = {z[i].strip() for z in gebucht if i < len(z)}
            if werte and werte <= {"S", "H"}:
                s["zeichen"] = i
    umsaetze = []
    for z in zeilen:
        feld = partial(_feld, z, s)
        tag = _tag(feld("tag"))
        if tag is None:
            continue  # Fußzeile oder vorgemerkt
        if "betrag" in s:
            wert = cent(feld("betrag"))
            if wert is not None and feld("zeichen").upper() in ("S", "SOLL"):
                wert = -abs(wert)
        else:
            soll, haben = cent(feld("soll")), cent(feld("haben"))
            wert = -abs(soll) if soll else haben
        if wert:
            umsaetze.append(Umsatz(tag, wert, _wer(z, s, wert)))
    if not umsaetze:
        raise EingabeFehler("In der Datei stehen keine lesbaren Umsätze.")
    return umsaetze


# --- Wiederkehrendes ---------------------------------------------------------------------------

# Rhythmus → so viele Tage liegen zwischen zwei Zahlungen, so viele braucht es als Beleg
ABSTAENDE = {
    "monatlich": (25, 36, 3),
    "quartal": (82, 100, 2),
    "halbjahr": (172, 194, 2),
    "jahr": (351, 379, 2),
}
STICHWORTE = {
    "versicherung": "versicher haftpflicht krankenkasse",
    "mobilitaet": "kfz leasing tanken bahn verkehrsbetrieb deutschlandticket parken",
    "wohnen": "miete hausgeld strom stadtwerke energie gas wasser rundfunk telekom internet "
    "grundsteuer glasfaser mobilfunk",
    "freizeit": "streaming netflix spotify fitness verein kino zeitung musik abo",
}


@dataclass(frozen=True)
class Vorschlag:
    name: str
    betrag: int
    einnahme: bool
    rhythmus: str
    naechste: date
    anzahl: int
    gruppe: str
    kredit: bool  # sieht nach einer Kreditrate aus


def gruppe_raten(name: str) -> str:
    text = name.casefold()
    for gruppe, worte in STICHWORTE.items():
        # kurze Wörter nur als ganzes Wort: „gas“ steckt auch in „Gasthaus“
        if any(re.search(rf"\b{w}\b" if len(w) < 5 else w, text) for w in worte.split()):
            return gruppe
    return "sonstiges"


def _haufen(umsaetze: list[Umsatz], spielraum: float) -> list[list[Umsatz]]:
    """Trennt mehrere Verträge beim selben Anbieter nach der Höhe."""
    haufen: list[list[Umsatz]] = []
    for u in sorted(umsaetze, key=lambda u: abs(u.betrag)):
        if haufen and abs(u.betrag) - abs(haufen[-1][-1].betrag) <= max(
            abs(u.betrag) * spielraum, 100
        ):
            haufen[-1].append(u)
        else:
            haufen.append([u])
    return haufen


def _rhythmus(tage: list[date]) -> str | None:
    abstaende = [(b - a).days for a, b in pairwise(tage)]
    for rhythmus, (von, bis, anzahl) in ABSTAENDE.items():
        if len(tage) >= anzahl and all(von <= a <= bis for a in abstaende):
            return rhythmus
    return None


def vorschlaege(umsaetze: list[Umsatz], heute: date) -> list[Vorschlag]:
    bis = max(u.tag for u in umsaetze)
    je_name = defaultdict(list)
    for u in umsaetze:
        if u.wer:
            je_name[(_schlicht(u.wer) or u.wer, u.betrag > 0)].append(u)
    ergebnis = []
    for (_, einnahme), liste in je_name.items():
        # Gehälter schwanken stärker als Verträge
        for haufen in _haufen(liste, 0.25 if einnahme else 0.1):
            haufen.sort(key=lambda u: u.tag)
            tage = sorted({u.tag for u in haufen})
            rhythmus = _rhythmus(tage)
            if rhythmus is None:
                continue
            monate = RHYTHMEN[rhythmus][1]
            if (bis - tage[-1]).days > monate * 31 + 10:
                continue  # kam zuletzt nicht mehr
            # Am Wochenende bucht die Bank später: Es gilt der häufigste Tag im Monat
            zahl, wie_oft = Counter(t.day for t in tage).most_common(1)[0]
            letzter = tage[-1]
            if wie_oft > 1:
                # Der Tag kann im Nachbarmonat liegen: Der 30. am Samstag bucht erst am 1.
                nah = (plus_monate(letzter.replace(day=1), i) for i in (-1, 0, 1))
                moeglich = [m.replace(day=min(zahl, monatsende(m).day)) for m in nah]
                letzter = min(moeglich, key=lambda t: abs(t - tage[-1]))
            k = 1
            while (naechste := plus_monate(letzter, k * monate)) < heute:
                k += 1
            name = haufen[-1].wer
            ergebnis.append(
                Vorschlag(
                    name=name,
                    betrag=abs(haufen[-1].betrag),
                    einnahme=einnahme,
                    rhythmus=rhythmus,
                    naechste=naechste,
                    anzahl=len(haufen),
                    gruppe="sonstiges" if einnahme else gruppe_raten(name),
                    kredit=not einnahme
                    and bool(
                        re.search(r"darlehen|kredit(?!karte)|bauspar|tilgung", name.casefold())
                    ),
                )
            )
    ergebnis.sort(key=lambda v: (not v.einnahme, -v.betrag * 12 // RHYTHMEN[v.rhythmus][1]))
    return ergebnis[:VORSCHLAEGE_MAX]
