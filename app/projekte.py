"""Hausprojekte: Idee, Schritte, Angebote, Kosten und was man Jahre später noch wissen will.

Startseite und Suche nennen nie Beträge.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta

from app import anstehend, einstellungen, suche
from app.einstellungen import EingabeFehler
from app.geld import betrag, plus_monate, prozent
from app.haushalt import RUECKGAENGIG, datum, name_pruefen, tag_pruefen, wann
from app.haushalt import text as text_pruefen

DRINGEND = {"muss": "Muss", "soll": "Soll", "kann": "Kann"}
STAENDE = {"idee": "Idee", "geplant": "geplant", "laeuft": "läuft", "fertig": "fertig"}
WUNSCH_MAX = 60
NOTIZ_MAX = 2000
SCHRITT_VORLAUF = timedelta(days=1)
ANGEBOT_VORLAUF = timedelta(days=7)
ZAHLUNG_VORLAUF = timedelta(days=7)
GEWAEHR_VORLAUF = 3  # Monate
# § 634a BGB: fünf Jahre bei Arbeiten am Bauwerk, sonst zwei, jeweils ab der Abnahme
GEWAEHR = {
    "5": "5 Jahre, Arbeiten am Haus",
    "2": "2 Jahre, alles andere",
    "0": "keine, selbst gemacht",
}
# § 35a Abs. 3 EStG: ab diesem Jahr Prozent vom Lohn und Höchstbetrag in Cent.
# Der Entwurf für 2027 (15 %, 900 €) war im Dezember 2026 nicht beschlossen.
STEUER = {2009: (20, 1200_00)}
STEUER_UNSICHER_AB = 2027


@dataclass(frozen=True)
class Projekt:
    id: int
    name: str
    stand: str
    wunsch: str
    notiz: str
    budget: int | None
    gefoerdert: bool  # dann gibt es keine Steuerermäßigung
    verbaut: str
    abschluss: date | None
    gewaehr: date | None
    gewaehr_gesehen: bool
    reihe: int = 0  # Platz im Investitionsplan, legen die Menschen fest
    dringend: str = "kann"
    jahr: int | None = None
    kosten_von: int | None = None
    kosten_bis: int | None = None
    foerderung: int = 0
    foerderung_am: date | None = None  # erwartete Auszahlung
    foerderung_da: date | None = None  # angekommen, dann ist der Betrag der echte
    foerderung_zeit: str = ""
    fin_betrag: int = 0
    fin_jahre: int = 0
    fin_zins: int = 0
    fin_da: date | None = None  # ausgezahlt am
    fin_zeit: str = ""
    verworfen: date | None = None  # `stand` bleibt stehen, falls es doch weitergeht

    @property
    def lage(self) -> str:
        return "verworfen" if self.verworfen else self.stand

    @property
    def stand_name(self) -> str:
        return "verworfen" if self.verworfen else STAENDE[self.stand]

    @property
    def schaetzung(self) -> tuple[int, int] | None:
        """Ohne Schätzung gilt das Budget."""
        werte = [w for w in (self.kosten_von, self.kosten_bis) if w is not None]
        werte = werte or ([self.budget] if self.budget is not None else [])
        return (werte[0], werte[-1]) if werte else None


@dataclass(frozen=True)
class Schritt:
    id: int
    projekt_id: int
    nr: int
    name: str
    faellig: date | None
    erledigt: date | None
    zeit: str  # wann abgehakt, UTC


@dataclass(frozen=True)
class Angebot:
    id: int
    projekt_id: int
    firma: str
    wofuer: str  # Gewerk; je Gewerk wird eines angenommen
    betrag: int
    gueltig: date | None
    link: str
    notiz: str
    angenommen: bool


@dataclass(frozen=True)
class Rechnung:
    id: int
    projekt_id: int
    firma: str
    datum: date
    betrag: int
    lohn: int
    ueberweisung: bool
    bezahlt: date | None
    link: str
    notiz: str
    was: str = ""  # etwa „Anzahlung“
    faellig: date | None = None
    geplant: bool = False  # es liegt noch keine Rechnung vor, `datum` ist der Tag der Eingabe
    bezahlt_zeit: str = ""  # wann eingetragen, UTC

    @property
    def titel(self) -> str:
        return self.was or self.firma


# --- Lesen und Schreiben -----------------------------------------------------------------------

_TAGE = {"faellig", "erledigt", "gueltig", "datum", "bezahlt", "abschluss", "gewaehr"}
_TAGE |= {"foerderung_am", "foerderung_da", "fin_da", "verworfen"}
_WAHR = {"gefoerdert", "gewaehr_gesehen", "angenommen", "ueberweisung", "geplant"}
_TABELLEN = {
    Projekt: ("projekte_projekt", "name COLLATE NOCASE, id"),
    Schritt: ("projekte_schritt", "nr, id"),
    Angebot: ("projekte_angebot", "betrag, id"),
    Rechnung: ("projekte_rechnung", "COALESCE(faellig, datum), id"),
}


def _lesen(art, z: sqlite3.Row):
    w = {k: z[k] for k in art.__dataclass_fields__}
    w |= {k: date.fromisoformat(w[k]) for k in _TAGE & w.keys() if w[k]}
    return art(**{**w, **{k: bool(w[k]) for k in _WAHR & w.keys()}})


def alle(con: sqlite3.Connection, art, pid: int | None = None) -> list:
    tabelle, ordnung = _TABELLEN[art]
    wo = "" if pid is None else " WHERE projekt_id = ?"
    sql = f"SELECT * FROM {tabelle}{wo} ORDER BY {ordnung}"  # noqa: S608
    return [_lesen(art, z) for z in con.execute(sql, () if pid is None else (pid,))]


def holen(con: sqlite3.Connection, art, nr: int):
    z = con.execute(f"SELECT * FROM {_TABELLEN[art][0]} WHERE id = ?", (nr,)).fetchone()  # noqa: S608
    return _lesen(art, z) if z else None


def entfernen(con: sqlite3.Connection, art, nr: int) -> None:
    con.execute(f"DELETE FROM {_TABELLEN[art][0]} WHERE id = ?", (nr,))  # noqa: S608


def speichern(con: sqlite3.Connection, art, nr: int | None, /, **werte) -> int:
    """Tabelle und Spalten stehen fest im Code, nur die Werte kommen von außen."""
    tabelle = _TABELLEN[art][0]
    inhalt = [w.isoformat() if isinstance(w, date) else w for w in werte.values()]
    if nr:
        sql = f"UPDATE {tabelle} SET {', '.join(f'{k} = ?' for k in werte)} WHERE id = ?"  # noqa: S608
        con.execute(sql, (*inhalt, nr))
        return nr
    stellen = ", ".join("?" * len(werte))
    sql = f"INSERT INTO {tabelle} ({', '.join(werte)}) VALUES ({stellen})"  # noqa: S608
    return con.execute(sql, inhalt).lastrowid


# --- Eingaben ----------------------------------------------------------------------------------


def _zeile(roh: str, was: str, laenge: int = 80, pflicht: bool = False) -> str:
    wert = text_pruefen(" ".join(roh.split()), was, laenge)
    if pflicht and not wert:
        raise EingabeFehler(f"{was}: Bitte ausfüllen.")
    return wert


def _notiz(roh: str, was: str = "Notiz") -> str:
    return text_pruefen(roh.replace("\r\n", "\n"), was, NOTIZ_MAX)


def _link(roh: str) -> str:
    """Eine Adresse oder eine Seite in „Zuhause“, etwa ein Dokument."""
    roh = roh.strip()
    if roh.startswith("/") and not roh.startswith("//") and "\\" not in roh and roh.isprintable():
        return text_pruefen(roh, "Link", 500)
    return einstellungen.adresse_pruefen(roh) if roh else ""


# --- Projekt -----------------------------------------------------------------------------------


def anlegen(con: sqlite3.Connection, name: str, vorlage: str = "") -> int:
    """Ohne Vorlage eine Idee, für die der Name reicht."""
    if vorlage and vorlage not in VORLAGEN:
        raise EingabeFehler("Diese Vorlage gibt es nicht.")
    name = name_pruefen(name or (VORLAGEN[vorlage][0] if vorlage else ""))
    letzter = con.execute("SELECT COALESCE(MAX(reihe), 0) FROM projekte_projekt").fetchone()[0]
    stand = "geplant" if vorlage else "idee"
    pid = speichern(con, Projekt, None, name=name, stand=stand, reihe=letzter + 1)
    if vorlage:
        vorlage_uebernehmen(con, pid, vorlage)
    return pid


def vorlage_uebernehmen(con: sqlite3.Connection, pid: int, vorlage: str) -> None:
    if vorlage not in VORLAGEN:
        raise EingabeFehler("Diese Vorlage gibt es nicht.")
    if alle(con, Schritt, pid):
        return  # zweimal getippt
    for nr, name in enumerate(VORLAGEN[vorlage][1], 1):
        speichern(con, Schritt, None, projekt_id=pid, nr=nr, name=name)


def jetzt_text() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _spanne(w: dict[str, str]) -> dict:
    von, bis = (
        betrag(w.get(k, ""), name, null=True) if w.get(k, "").strip() else None
        for k, name in (("kosten_von", "Kosten von"), ("kosten_bis", "Kosten bis"))
    )
    if von is not None and bis is not None and bis < von:
        raise EingabeFehler("Kosten bis: Das ist weniger als „von“.")
    return {"kosten_von": von, "kosten_bis": bis}


def jahr_pruefen(roh: str) -> int | None:
    if not roh.strip():
        return None
    if not (roh.isascii() and roh.isdecimal() and 2000 <= int(roh) <= 2100):
        raise EingabeFehler("Jahr: Bitte aus der Liste wählen.")
    return int(roh)


def _da(w: dict[str, str], feld: str, name: str, alt: date | None, heute: date) -> dict:
    """Tag, an dem Geld ankam. Die Zeit der Eingabe bleibt, solange der Tag bleibt."""
    tag = tag_pruefen(w.get(feld, ""), name, pflicht=False)
    if tag and tag > heute:
        raise EingabeFehler(f"{name}: Das Datum liegt in der Zukunft.")
    zeit = feld.removesuffix("_da") + "_zeit"
    return {} if tag == alt else {feld: tag, zeit: jetzt_text() if tag else ""}


def planung(p: Projekt, w: dict[str, str], heute: date) -> dict:
    """Die Felder für den Investitionsplan. Was das Formular nicht schickt, bleibt."""
    werte = {}
    if "dringend" in w:
        if w["dringend"] not in DRINGEND:
            raise EingabeFehler("Bitte auswählen, wie dringend es ist.")
        werte["dringend"] = w["dringend"]
    if "jahr" in w:
        werte["jahr"] = jahr_pruefen(w["jahr"])
    if "kosten_von" in w or "kosten_bis" in w:
        werte |= _spanne(w)
    if "foerderung" in w:
        werte["foerderung"] = betrag(w["foerderung"], "Förderung", leer=0, null=True)
        werte["foerderung_am"] = tag_pruefen(
            w.get("foerderung_am", ""), "Auszahlung erwartet", pflicht=False
        )
        werte |= _da(w, "foerderung_da", "Förderung angekommen am", p.foerderung_da, heute)
        if not werte["foerderung"]:
            werte |= {"foerderung_am": None, "foerderung_da": None, "foerderung_zeit": ""}
        else:
            werte["gefoerdert"] = True  # sonst zählte der Lohn zu Unrecht für die Steuer
    if "fin_betrag" in w:
        summe = betrag(w["fin_betrag"], "Kreditbetrag", leer=0, null=True)
        jahre = w.get("fin_jahre", "").strip()
        if summe and not (jahre.isascii() and jahre.isdecimal() and 1 <= int(jahre) <= 30):
            raise EingabeFehler("Laufzeit: Bitte 1 bis 30 Jahre eintragen.")
        if summe:
            zins = prozent(w.get("fin_zins", "").strip() or "0")
            werte |= {"fin_betrag": summe, "fin_jahre": int(jahre), "fin_zins": zins}
            werte |= _da(w, "fin_da", "Kredit ausgezahlt am", p.fin_da, heute)
        else:
            werte |= {"fin_betrag": 0, "fin_jahre": 0, "fin_zins": 0, "fin_da": None}
            werte["fin_zeit"] = ""
    return werte


def foerderung_da(con: sqlite3.Connection, p: Projekt, w: dict[str, str], heute: date) -> None:
    """Angekommen. Der Betrag darf vom erwarteten abweichen."""
    tag = tag_pruefen(w.get("foerderung_da", ""), "Angekommen am")
    if tag > heute:
        raise EingabeFehler("Angekommen am: Das Datum liegt in der Zukunft.")
    summe = betrag(w.get("foerderung", ""), "Förderung")
    werte = {"foerderung": summe, "foerderung_da": tag, "foerderung_zeit": jetzt_text()}
    speichern(con, Projekt, p.id, **werte)


def verwerfen(con: sqlite3.Connection, p: Projekt, tag: date | None) -> None:
    speichern(con, Projekt, p.id, verworfen=tag)


def aendern(con: sqlite3.Connection, p: Projekt, w: dict[str, str], heute: date) -> None:
    budget = w.get("budget", "")
    werte = {
        "name": name_pruefen(w.get("name", "")),
        "wunsch": _zeile(w.get("wunsch", ""), "Wann", WUNSCH_MAX),
        "budget": betrag(budget, "Budget") if budget.strip() else None,
        "gefoerdert": w.get("gefoerdert") == "1",
        "notiz": _notiz(w.get("notiz", "")),
        "verbaut": _notiz(w.get("verbaut", ""), "Was verbaut wurde"),
    }
    if p.stand == "fertig":
        abschluss = tag_pruefen(w.get("abschluss", ""), "Fertig seit")
        gewaehr = tag_pruefen(w.get("gewaehr", ""), "Gewährleistung bis", pflicht=False)
        if gewaehr and gewaehr < abschluss:
            raise EingabeFehler("Die Gewährleistung endet vor dem Abschluss.")
        werte |= {
            "abschluss": abschluss,
            "gewaehr": gewaehr,
            "gewaehr_gesehen": p.gewaehr_gesehen and gewaehr == p.gewaehr,
        }
    else:
        werte["stand"] = w.get("stand", p.stand)
        if werte["stand"] not in ("idee", "geplant", "laeuft"):
            raise EingabeFehler("Bitte einen Stand auswählen.")
    werte |= planung(p, w, heute)
    speichern(con, Projekt, p.id, **werte)


def abschliessen(con: sqlite3.Connection, p: Projekt, w: dict[str, str], heute: date) -> None:
    tag = tag_pruefen(w.get("abschluss", ""), "Fertig seit")
    if tag > heute:
        raise EingabeFehler("Fertig seit: Das Datum liegt in der Zukunft.")
    if (jahre := w.get("jahre", "")) not in GEWAEHR:
        raise EingabeFehler("Bitte die Gewährleistung auswählen.")
    speichern(
        con,
        Projekt,
        p.id,
        stand="fertig",
        abschluss=tag,
        gewaehr=plus_monate(tag, 12 * int(jahre)) if jahre != "0" else None,
        gewaehr_gesehen=False,
        verbaut=_notiz(w.get("verbaut", ""), "Was verbaut wurde"),
    )


# --- Schritte ----------------------------------------------------------------------------------


def schritt_speichern(
    con: sqlite3.Connection, pid: int, s: Schritt | None, w: dict[str, str]
) -> int:
    werte = {
        "name": _zeile(w.get("name", ""), "Schritt", 120, pflicht=True),
        "faellig": tag_pruefen(w.get("faellig", ""), "Datum", pflicht=False),
    }
    if s:
        return speichern(con, Schritt, s.id, **werte)
    nr = max((x.nr for x in alle(con, Schritt, pid)), default=0) + 1
    return speichern(con, Schritt, None, projekt_id=pid, nr=nr, **werte)


def abhaken(con: sqlite3.Connection, s: Schritt, fertig: bool, heute: date, jetzt: datetime):
    if fertig != bool(s.erledigt):
        zeit = jetzt.astimezone(UTC).isoformat(timespec="seconds") if fertig else ""
        speichern(con, Schritt, s.id, erledigt=heute if fertig else None, zeit=zeit)


def schieben(con: sqlite3.Connection, s: Schritt, um: int) -> None:
    ids = [x.id for x in alle(con, Schritt, s.projekt_id)]
    alt = ids.index(s.id)
    ids.insert(max(alt + um, 0), ids.pop(alt))
    for nr, sid in enumerate(ids, 1):
        speichern(con, Schritt, sid, nr=nr)


# --- Angebote ----------------------------------------------------------------------------------


def angebot_speichern(
    con: sqlite3.Connection, pid: int, a: Angebot | None, w: dict[str, str]
) -> int:
    werte = {
        "firma": _zeile(w.get("firma", ""), "Firma", pflicht=True),
        "wofuer": _zeile(w.get("wofuer", ""), "Wofür", 40),
        "betrag": betrag(w.get("betrag", ""), "Preis"),
        "gueltig": tag_pruefen(w.get("gueltig", ""), "Gültig bis", pflicht=False),
        "link": _link(w.get("link", "")),
        "notiz": _notiz(w.get("notiz", "")),
    }
    if a is None:
        return speichern(con, Angebot, None, projekt_id=pid, **werte)
    speichern(con, Angebot, a.id, **werte)
    if a.angenommen:  # im neuen Gewerk darf es nur eines geben
        annehmen(con, holen(con, Angebot, a.id))
    return a.id


def annehmen(con: sqlite3.Connection, a: Angebot) -> None:
    """Je Gewerk eines, das vorige verliert die Zusage."""
    for x in alle(con, Angebot, a.projekt_id):
        if x.wofuer.casefold() == a.wofuer.casefold():
            speichern(con, Angebot, x.id, angenommen=x.id == a.id)


def gewerke(angebote: list[Angebot]) -> list[tuple[str, list[Angebot]]]:
    """Nach Gewerk zum Vergleichen, das angenommene zuerst, dann nach Preis."""
    gruppen: dict[str, list[Angebot]] = {}
    for a in angebote:
        gruppen.setdefault(a.wofuer.casefold(), []).append(a)
    return [
        (g[0].wofuer, sorted(g, key=lambda a: (not a.angenommen, a.betrag)))
        for _, g in sorted(gruppen.items())
    ]


def ablaufende(angebote: list[Angebot], heute: date) -> list[Angebot]:
    vergeben = {(a.projekt_id, a.wofuer.casefold()) for a in angebote if a.angenommen}
    return [
        a
        for a in angebote
        if a.gueltig
        and heute <= a.gueltig <= heute + ANGEBOT_VORLAUF
        and (a.projekt_id, a.wofuer.casefold()) not in vergeben
    ]


# --- Kosten und Steuer -------------------------------------------------------------------------


@dataclass(frozen=True)
class Kosten:
    budget: int | None
    beauftragt: int
    ausgegeben: int  # Rechnungen, bezahlt oder nicht
    offen: int  # davon noch nicht bezahlt
    geplant: int = 0  # Zahlungen, zu denen noch keine Rechnung da ist

    @property
    def rest(self) -> int:
        return (self.budget or 0) - self.ausgegeben


def kosten(p: Projekt, angebote: list[Angebot], rechnungen: list[Rechnung]) -> Kosten:
    alle_eigenen = [r for r in rechnungen if r.projekt_id == p.id]
    eigene = [r for r in alle_eigenen if not r.geplant]
    return Kosten(
        p.budget,
        sum(a.betrag for a in angebote if a.angenommen and a.projekt_id == p.id),
        sum(r.betrag for r in eigene),
        sum(r.betrag for r in eigene if not r.bezahlt),
        sum(r.betrag for r in alle_eigenen if r.geplant),
    )


def rechnung_speichern(
    con: sqlite3.Connection, pid: int, r: Rechnung | None, w: dict[str, str], heute: date
) -> int:
    summe = betrag(w.get("betrag", ""), "Betrag")
    lohn = betrag(w.get("lohn", ""), "Davon Lohn", leer=0, null=True)
    if lohn > summe:
        raise EingabeFehler("Davon Lohn: Das ist mehr als der ganze Betrag.")
    bezahlt = tag_pruefen(w.get("bezahlt", ""), "Bezahlt am", pflicht=False)
    if bezahlt and bezahlt > heute:
        raise EingabeFehler("Bezahlt am: Das Datum liegt in der Zukunft.")
    werte = {
        "firma": _zeile(w.get("firma", ""), "Firma oder Laden", pflicht=True),
        "was": _zeile(w.get("was", r.was if r else ""), "Wofür", 60),
        "datum": tag_pruefen(w.get("datum", ""), "Rechnung vom"),
        "faellig": tag_pruefen(w.get("faellig", ""), "Zahlen bis", pflicht=False),
        "betrag": summe,
        "lohn": lohn,
        "ueberweisung": w.get("ueberweisung") == "1",
        "bezahlt": bezahlt,
        "link": _link(w.get("link", "")),
        "notiz": _notiz(w.get("notiz", "")),
        "geplant": False,
    }
    if bezahlt != (r.bezahlt if r else None):
        werte["bezahlt_zeit"] = jetzt_text() if bezahlt else ""
    return speichern(con, Rechnung, r.id if r else None, projekt_id=pid, **werte)


def zahlung_planen(
    con: sqlite3.Connection, pid: int, r: Rechnung | None, w: dict[str, str], heute: date
) -> int:
    """Eine Zahlung, zu der es noch keine Rechnung gibt. Kommt sie, wird derselbe Eintrag zur
    Rechnung, so zählt nichts doppelt."""
    werte = {
        "was": _zeile(w.get("was", ""), "Wofür", 60, pflicht=True),
        "firma": _zeile(w.get("firma", ""), "An wen", pflicht=True),
        "betrag": betrag(w.get("betrag", ""), "Betrag"),
        "faellig": tag_pruefen(w.get("faellig", ""), "Wann", pflicht=False),
    }
    if r:
        return speichern(con, Rechnung, r.id, **werte)
    return _geplant(con, pid, heute, **werte)


def _geplant(con: sqlite3.Connection, pid: int, heute: date, **werte) -> int:
    rest = {"lohn": 0, "ueberweisung": True, "link": "", "notiz": "", "geplant": True}
    return speichern(con, Rechnung, None, projekt_id=pid, datum=heute, **rest, **werte)


def ohne_zahlungsplan(angebote: list[Angebot], rechnungen: list[Rechnung]) -> list[Angebot]:
    """Angenommene Angebote von Firmen, an die noch keine Zahlung eingetragen ist."""
    bekannt = {r.firma.casefold() for r in rechnungen}
    return [a for a in angebote if a.angenommen and a.firma.casefold() not in bekannt]


def zahlungsplan(con: sqlite3.Connection, pid: int, heute: date) -> int:
    """Drei Abschläge je angenommenem Angebot, 30, 40 und 30 Prozent, auf den Cent genau."""
    neu = ohne_zahlungsplan(alle(con, Angebot, pid), alle(con, Rechnung, pid))
    for a in neu:
        erste, zweite = a.betrag * 30 // 100, a.betrag * 40 // 100
        teile = ("Anzahlung", erste), ("Abschlag", zweite)
        for was, teil in (*teile, ("Schlussrechnung", a.betrag - erste - zweite)):
            if teil:
                _geplant(con, pid, heute, firma=a.firma, was=was, betrag=teil)
    return len(neu)


def bezahlen(con: sqlite3.Connection, r: Rechnung, heute: date) -> None:
    if r.bezahlt:
        return
    werte = {"datum": heute, "geplant": False} if r.geplant else {}
    speichern(con, Rechnung, r.id, bezahlt=heute, bezahlt_zeit=jetzt_text(), **werte)


@dataclass(frozen=True)
class Steuer:
    satz: int
    hoechstens: int
    zaehlt: list[Rechnung]
    nicht: list[tuple[Rechnung, str]]  # mit Grund
    offen: list[Rechnung]

    @property
    def lohn(self) -> int:
        return sum(r.lohn for r in self.zaehlt)

    @property
    def ermaessigung(self) -> int:
        return min(self.lohn * self.satz // 100, self.hoechstens)

    @property
    def frei(self) -> int:
        """So viel Lohn zählt in diesem Jahr noch."""
        return max(self.hoechstens * 100 // self.satz - self.lohn, 0)


def steuer(con: sqlite3.Connection, jahr: int, heute: date) -> Steuer:
    """Es zählt das Jahr, in dem überwiesen wurde, nicht das der Rechnung."""
    satz, hoechstens = STEUER[max(j for j in STEUER if j <= jahr)]
    gefoerdert = {p.id for p in alle(con, Projekt) if p.gefoerdert}
    zaehlt, nicht, offen = [], [], []
    for r in alle(con, Rechnung):
        if not r.lohn or r.geplant:
            continue
        if r.bezahlt is None:
            if jahr == heute.year and r.ueberweisung and r.projekt_id not in gefoerdert:
                offen.append(r)
        elif r.bezahlt.year != jahr:
            continue
        elif r.projekt_id in gefoerdert:
            nicht.append((r, "Projekt ist öffentlich gefördert"))
        elif not r.ueberweisung:
            nicht.append((r, "nicht überwiesen"))
        else:
            zaehlt.append(r)
    return Steuer(satz, hoechstens, zaehlt, nicht, offen)


def steuerjahre(con: sqlite3.Connection, heute: date) -> list[int]:
    jahre = {r.bezahlt.year for r in alle(con, Rechnung) if r.lohn and r.bezahlt}
    jahre = {j for j in jahre if j >= min(STEUER)}
    return sorted(jahre | {heute.year}, reverse=True)


# --- Vorlagen ----------------------------------------------------------------------------------

VORLAGEN: dict[str, tuple[str, tuple[str, ...]]] = {
    "bad": (
        "Bad renovieren",
        (
            "Wünsche sammeln und Maße aufschreiben",
            "Budget festlegen",
            "Angebote für Sanitär, Fliesen und Elektro einholen",
            "Angebote vergleichen und beauftragen",
            "Fliesen, Becken und Armaturen aussuchen",
            "Termine abstimmen und Dusche für die Bauzeit klären",
            "Altes Bad ausbauen",
            "Leitungen und Abdichtung, vor dem Fliesen fotografieren",
            "Fliesen und Montage",
            "Gemeinsam abnehmen und Mängel aufschreiben",
            "Fliesen, Fugenfarbe und Armaturen notieren",
        ),
    ),
    "zimmer": (
        "Zimmer streichen",
        (
            "Farbe aussuchen und Probe streichen",
            "Wände messen und Farbe berechnen",
            "Farbe, Rollen, Kreppband und Folie kaufen",
            "Möbel rücken und abdecken",
            "Löcher spachteln und abkleben",
            "Decke streichen",
            "Wände streichen",
            "Aufräumen und Farbton notieren",
        ),
    ),
    "garten": (
        "Garten oder Terrasse",
        (
            "Fläche messen und Skizze machen",
            "Klären, ob eine Genehmigung nötig ist",
            "Material aussuchen",
            "Angebote einholen und vergleichen",
            "Lage von Leitungen klären, bevor gegraben wird",
            "Entsorgung und Anlieferung planen",
            "Unterbau und Gefälle anlegen",
            "Belag verlegen oder pflanzen",
            "Abnehmen und Material notieren",
        ),
    ),
    "heizung": (
        "Heizung tauschen",
        (
            "Verbrauch und Alter der Heizung heraussuchen",
            "Energieberatung vereinbaren",
            "Heizlast berechnen lassen",
            "Angebote einholen",
            "Förderung klären, bevor ihr den Auftrag fest vergebt",
            "Angebote vergleichen und beauftragen",
            "Termin außerhalb der Heizzeit abstimmen",
            "Einbau und hydraulischer Abgleich",
            "Einweisung, Abnahme und Unterlagen",
            "Nachweise für die Förderung einreichen",
            "Wartung unter Haushalt eintragen",
        ),
    ),
}


# --- Startseite und Suche ----------------------------------------------------------------------


def _anstehend(con: sqlite3.Connection, heute: date) -> list[anstehend.Punkt]:
    projekte = {p.id: p for p in alle(con, Projekt)}
    seit = (datetime.now(UTC) - RUECKGAENGIG).isoformat(timespec="seconds")
    out = []
    for s in alle(con, Schritt):
        p = projekte[s.projekt_id]
        if p.lage != "laeuft" or not s.faellig or s.faellig > heute + SCHRITT_VORLAUF:
            continue
        punkt = anstehend.Punkt(s.faellig, s.name, "erledigt", f"/projekte/{p.id}", "werkzeug")
        if not s.erledigt:
            text = f"{wann(s.faellig, heute)}, {p.name}"
            out.append(replace(punkt, text=text, erledigen=f"/projekte/schritte/{s.id}/erledigt"))
        elif s.zeit >= seit:
            out.append(replace(punkt, zuruecknehmen=f"/projekte/schritte/{s.id}/offen"))
    for a in ablaufende(alle(con, Angebot), heute):
        p = projekte[a.projekt_id]
        if p.lage not in ("fertig", "verworfen"):
            titel, text = f"Angebot läuft ab: {a.firma}", f"{wann(a.gueltig, heute)}, {p.name}"
            out.append(anstehend.Punkt(a.gueltig, titel, text, f"/projekte/{p.id}", "werkzeug"))
    for r in alle(con, Rechnung):
        p = projekte[r.projekt_id]
        if r.bezahlt or not r.faellig or r.faellig > heute + ZAHLUNG_VORLAUF:
            continue
        if r.geplant and p.lage in ("idee", "verworfen"):
            continue
        titel, text = f"Zahlung: {r.titel}", f"{wann(r.faellig, heute)}, {p.name}"
        out.append(anstehend.Punkt(r.faellig, titel, text, f"/projekte/{p.id}#kosten", "werkzeug"))
    for p in projekte.values():
        # Erinnerungen ohne Frist stehen auf heute, sonst wären sie sofort überfällig
        if (
            p.foerderung
            and not p.foerderung_da
            and p.foerderung_am
            and p.foerderung_am <= heute
            and p.lage in ("laeuft", "fertig")
        ):
            text = f"erwartet seit {datum(p.foerderung_am, heute)}, {p.name}"
            ziel = f"/projekte/{p.id}#foerderung"
            punkt = anstehend.Punkt(heute, "Ist die Förderung angekommen?", text, ziel, "werkzeug")
            out.append(punkt)
        if p.lage in ("idee", "geplant") and p.jahr and p.jahr < heute.year:
            text = f"war für {p.jahr} vorgesehen"
            ziel = f"/projekte/plan#v-{p.id}"
            out.append(
                anstehend.Punkt(heute, f"Neues Jahr wählen: {p.name}", text, ziel, "werkzeug")
            )
        if (
            p.lage == "fertig"
            and p.gewaehr
            and not p.gewaehr_gesehen
            and plus_monate(p.gewaehr, -GEWAEHR_VORLAUF) <= heute <= p.gewaehr
        ):
            out.append(
                anstehend.Punkt(
                    p.gewaehr,
                    f"Auf Mängel prüfen: {p.name}",
                    f"Gewährleistung endet {wann(p.gewaehr, heute)}",
                    f"/projekte/{p.id}",
                    "werkzeug",
                    f"/projekte/{p.id}/gewaehrleistung",
                )
            )
    return out


def _suche(con: sqlite3.Connection, begriff: str) -> list[suche.Treffer]:
    """Je Projekt ein Treffer, mit der Stelle, an der es gefunden wurde."""
    begriff = begriff.casefold()
    stellen: dict[int, list[tuple[str, str]]] = {}
    for art, was in ((Angebot, "Angebot von"), (Rechnung, "Rechnung von")):
        for x in alle(con, art):
            inhalt = f"{x.firma}\n{x.notiz}\n{getattr(x, 'wofuer', '')}\n{getattr(x, 'was', '')}"
            text = f"Zahlung an {x.firma}" if getattr(x, "geplant", False) else f"{was} {x.firma}"
            stellen.setdefault(x.projekt_id, []).append((inhalt, text))
    for s in alle(con, Schritt):
        stellen.setdefault(s.projekt_id, []).append((s.name, f"Schritt: {s.name}"))
    out = []
    for p in alle(con, Projekt):
        selbst = (f"{p.name}\n{p.wunsch}\n{p.notiz}\n{p.verbaut}", f"Projekt, {p.stand_name}")
        for inhalt, text in (selbst, *stellen.get(p.id, [])):
            if begriff in inhalt.casefold():
                out.append(suche.Treffer(p.name, text, f"/projekte/{p.id}", "Projekte"))
                break
    return out


anstehend.QUELLEN["projekte"] = _anstehend
suche.QUELLEN["projekte"] = _suche
