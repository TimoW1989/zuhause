"""Hausprojekte: Idee, Schritte, Angebote, Kosten und was man Jahre später noch wissen will.

Startseite und Suche nennen nie Beträge.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta

from app import anstehend, dokumente, einstellungen, suche, zahlungsbedingungen
from app.einstellungen import EingabeFehler
from app.geld import betrag, euro, plus_monate, prozent, prozent_text
from app.haushalt import RUECKGAENGIG, datum, name_pruefen, tag_pruefen, wann
from app.haushalt import text as text_pruefen

DRINGEND = {"muss": "Muss", "soll": "Soll", "kann": "Kann"}
STAENDE = {"idee": "Idee", "geplant": "geplant", "laeuft": "läuft", "fertig": "fertig"}
WUNSCH_MAX = 60
NOTIZ_MAX = 2000
SCHRITT_VORLAUF = timedelta(days=1)
ANGEBOT_VORLAUF = timedelta(days=7)
ZAHLUNG_VORLAUF = timedelta(days=7)
ABNAHME_VORLAUF = timedelta(days=7)
GEWAEHR_VORLAUF = 3  # Monate
# § 634a BGB: fünf Jahre bei Arbeiten am Bauwerk, sonst zwei, jeweils ab der Abnahme
GEWAEHR = {
    "5": "5 Jahre, Arbeiten am Haus",
    "2": "2 Jahre, alles andere",
    "0": "keine, selbst gemacht",
}
BEI_AUFTRAEGEN = "a"  # beim Abschließen: Die Fristen stehen schon bei den einzelnen Aufträgen
WERTUNGEN = {"offen": "offen", "ja": "ja", "nein": "nein"}
NACHTRAG = {"angefragt": "angefragt", "freigegeben": "freigegeben", "abgelehnt": "abgelehnt"}
MERKMALE_MAX = 20  # je Gewerk, so viele Reihen kennt projekte.css
# § 35a Abs. 3 EStG: ab diesem Jahr Prozent vom Lohn und Höchstbetrag in Cent.
# Der Entwurf für 2027 (15 %, 900 €) war im Dezember 2026 nicht beschlossen.
STEUER = {2009: (20, 1200_00)}
STEUER_UNSICHER_AB = 2027
_SCHLUSS = re.compile(r"\b(schluss|rest)", re.IGNORECASE)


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
    schlagwort: str = ""  # in Paperless, leer: nicht kennzeichnen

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
    lohn: int | None = None  # im Preis enthalten, `None`: steht nicht im Angebot
    beginn: date | None = None
    bedingungen: str = ""
    grund: str = ""  # warum dieses
    abnahme: date | None = None  # in der Zukunft der Termin, sonst der Tag
    gewaehr: date | None = None
    gewaehr_gesehen: bool = False


@dataclass(frozen=True)
class Merkmal:
    """Eigener Punkt im Vergleich, zum Beispiel „Demontage enthalten?“."""

    id: int
    projekt_id: int
    gewerk: str
    name: str


@dataclass(frozen=True)
class Wertung:
    angebot_id: int
    merkmal_id: int
    stand: str = "offen"
    aufschlag: int = 0  # geschätzt, zählt nur, solange es nicht enthalten ist
    notiz: str = ""


@dataclass(frozen=True)
class Nachtrag:
    id: int
    projekt_id: int
    angebot_id: int
    merkmal_id: int | None  # diese fehlende Leistung ist damit abgedeckt
    datum: date
    was: str
    grund: str
    betrag: int  # negativ: etwas entfällt
    stand: str


@dataclass(frozen=True)
class Unterlage:
    """Verweis auf ein Dokument in Paperless. Titel und Datum stehen hier für Zeiten ohne."""

    id: int
    projekt_id: int
    nr: int | None  # leer, solange Paperless es noch einliest
    auftrag: str
    fehler: str
    art: str
    titel: str
    absender: str
    datum: date | None
    gekennzeichnet: int


@dataclass(frozen=True)
class Rechnung:
    """`betrag` und `lohn` sind immer das, was wirklich gezahlt wird: ohne Einbehalt, der ein
    eigener Eintrag ist, und nach Skonto, sobald er gezogen wurde."""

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
    angebot_id: int | None = None  # zu diesem Auftrag
    zusatz: bool = False  # gehört ausdrücklich zu keinem
    schritt_id: int | None = None  # wird fällig, wenn der Schritt erledigt ist
    schluss: bool = False  # danach kommt zum Auftrag nichts mehr
    skonto: int = 0  # Tausendstel Prozent
    skonto_bis: date | None = None
    abzug: int = 0  # gezogener Skonto
    abzug_lohn: int = 0
    einbehalt_zu: int | None = None
    # aus Angebot und Schritt dazugelesen
    ruht: bool = False  # geplant, aber der Zuschlag ist zurückgenommen
    schritt: str = ""
    schritt_fertig: date | None = None
    schritt_termin: date | None = None

    @property
    def titel(self) -> str:
        return self.was or self.firma

    @property
    def brutto(self) -> int:
        """Vor Skonto."""
        return self.betrag + self.abzug

    @property
    def termin(self) -> date | None:
        """Eigener Termin, sonst bei einer geplanten Zahlung der ihres Schritts."""
        if self.faellig or not self.geplant:
            return self.faellig
        return self.schritt_fertig or self.schritt_termin

    @property
    def skonto_betrag(self) -> int:
        """So viel spart, wer rechtzeitig zahlt."""
        return anteil(self.betrag, self.skonto) if self.skonto and not self.bezahlt else 0

    def skonto_geht(self, heute: date) -> bool:
        return bool(self.skonto_betrag and self.skonto_bis and heute <= self.skonto_bis)


def anteil(wert: int, tausendstel: int) -> int:
    """Tausendstel Prozent von einem Betrag, kaufmännisch gerundet."""
    return (wert * tausendstel + 50_000) // 100_000


# --- Lesen und Schreiben -----------------------------------------------------------------------

_TAGE = {"faellig", "erledigt", "gueltig", "datum", "bezahlt", "abschluss", "gewaehr"}
_TAGE |= {"foerderung_am", "foerderung_da", "fin_da", "verworfen"}
_TAGE |= {"beginn", "abnahme", "skonto_bis", "schritt_fertig", "schritt_termin", "frist"}
_WAHR = {"gefoerdert", "gewaehr_gesehen", "angenommen", "ueberweisung", "geplant"}
_WAHR |= {"zusatz", "schluss", "ruht", "mangel"}
_TABELLEN = {
    Projekt: ("projekte_projekt", "name COLLATE NOCASE, id"),
    Schritt: ("projekte_schritt", "nr, id"),
    Angebot: ("projekte_angebot", "betrag, id"),
    Rechnung: (
        "projekte_rechnung",
        # Ohne Termin steht hinter allem mit Tag, die Schlussrechnung hinter den Abschlägen
        "COALESCE(faellig, CASE WHEN geplant THEN COALESCE(schritt_fertig, schritt_termin)"
        " ELSE datum END) NULLS LAST, schluss, id",
    ),
    Merkmal: ("projekte_merkmal", "id"),
    Nachtrag: ("projekte_nachtrag", "datum, id"),
    Unterlage: ("projekte_unterlage", "datum DESC, id DESC"),
}
_GELESEN = {  # wo mehr als die eigene Tabelle nötig ist
    Rechnung: """(SELECT r.*, r.geplant AND a.id IS NOT NULL AND NOT a.angenommen AS ruht,
        COALESCE(s.name, '') AS schritt, s.erledigt AS schritt_fertig, s.faellig AS schritt_termin
        FROM projekte_rechnung r LEFT JOIN projekte_angebot a ON a.id = r.angebot_id
        LEFT JOIN projekte_schritt s ON s.id = r.schritt_id)"""
}


def _lesen(art, z: sqlite3.Row):
    w = {k: z[k] for k in art.__dataclass_fields__}
    w |= {k: date.fromisoformat(w[k]) for k in _TAGE & w.keys() if w[k]}
    return art(**{**w, **{k: bool(w[k]) for k in _WAHR & w.keys()}})


def alle(con: sqlite3.Connection, art, pid: int | None = None) -> list:
    tabelle, ordnung = _TABELLEN[art]
    tabelle = _GELESEN.get(art, tabelle)
    wo = "" if pid is None else " WHERE projekt_id = ?"
    sql = f"SELECT * FROM {tabelle}{wo} ORDER BY {ordnung}"  # noqa: S608
    return [_lesen(art, z) for z in con.execute(sql, () if pid is None else (pid,))]


def holen(con: sqlite3.Connection, art, nr: int):
    tabelle = _GELESEN.get(art, _TABELLEN[art][0])
    z = con.execute(f"SELECT * FROM {tabelle} WHERE id = ?", (nr,)).fetchone()  # noqa: S608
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
    if (jahre := w.get("jahre", "")) not in (*GEWAEHR, BEI_AUFTRAEGEN):
        raise EingabeFehler("Bitte die Gewährleistung auswählen.")
    bis = tag_pruefen(w.get("gewaehr", ""), "Eigenes Datum", pflicht=False)
    if bis and bis < tag:
        raise EingabeFehler("Die Gewährleistung endet vor dem Abschluss.")
    if not bis and jahre not in ("0", BEI_AUFTRAEGEN):
        bis = plus_monate(tag, 12 * int(jahre))
    speichern(
        con,
        Projekt,
        p.id,
        stand="fertig",
        abschluss=tag,
        gewaehr=bis,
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
    summe = betrag(w.get("betrag", ""), "Preis")
    lohn = betrag(w["lohn"], "Davon Lohn", null=True) if w.get("lohn", "").strip() else None
    if lohn is not None and lohn > summe:
        raise EingabeFehler("Davon Lohn: Das ist mehr als der ganze Preis.")
    werte = {
        "firma": _zeile(w.get("firma", ""), "Firma", pflicht=True),
        "wofuer": _zeile(w.get("wofuer", ""), "Wofür", 40),
        "betrag": summe,
        "lohn": lohn,
        "gueltig": tag_pruefen(w.get("gueltig", ""), "Gültig bis", pflicht=False),
        "beginn": tag_pruefen(w.get("beginn", ""), "Frühester Termin", pflicht=False),
        "bedingungen": _zeile(w.get("bedingungen", ""), "Zahlungsbedingungen", 300),
        "link": _link(w.get("link", "")),
        "notiz": _notiz(w.get("notiz", "")),
    }
    if "grund" in w:
        werte["grund"] = _zeile(w["grund"], "Warum dieses", 200)
    if a is None:
        nr = speichern(con, Angebot, None, projekt_id=pid, **werte)
    else:
        nr = speichern(con, Angebot, a.id, **werte)
        _gewerk_gewechselt(con, a, werte["wofuer"])
    neu = holen(con, Angebot, nr)
    _werten(con, neu, w)
    unterlage_merken(con, pid, neu.link, "angebot", neu.firma)
    if neu.angenommen:  # im neuen Gewerk darf es nur eines geben
        annehmen(con, neu)
    return nr


def _gewerk_gewechselt(con: sqlite3.Connection, a: Angebot, neu: str) -> None:
    """Heißt nur das Gewerk anders, ziehen seine Punkte mit um. Wechselt ein Angebot in ein
    anderes, gelten dort andere Punkte."""
    if neu.casefold() == a.wofuer.casefold():
        return
    andere = [x for x in alle(con, Angebot, a.projekt_id) if x.id != a.id]
    alte, neue = merkmale(con, a.projekt_id, a.wofuer), merkmale(con, a.projekt_id, neu)
    if not neue and all(x.wofuer.casefold() != a.wofuer.casefold() for x in andere):
        for m in alte:
            speichern(con, Merkmal, m.id, gewerk=neu)
        return
    for m in alte:
        con.execute(
            "DELETE FROM projekte_wertung WHERE angebot_id = ? AND merkmal_id = ?", (a.id, m.id)
        )


def merkmale(con: sqlite3.Connection, pid: int, gewerk: str) -> list[Merkmal]:
    return [m for m in alle(con, Merkmal, pid) if m.gewerk.casefold() == gewerk.casefold()]


def merkmal_anlegen(con: sqlite3.Connection, pid: int, gewerk: str, name: str) -> None:
    name = _zeile(name, "Punkt", 80, pflicht=True)
    if all(a.wofuer.casefold() != gewerk.casefold() for a in alle(con, Angebot, pid)):
        raise EingabeFehler("Dieses Gewerk gibt es nicht mehr.")
    vorhanden = merkmale(con, pid, gewerk)
    if any(m.name.casefold() == name.casefold() for m in vorhanden):
        return  # zweimal getippt
    if len(vorhanden) >= MERKMALE_MAX:
        raise EingabeFehler(f"Mehr als {MERKMALE_MAX} Punkte vergleicht niemand mehr.")
    speichern(con, Merkmal, None, projekt_id=pid, gewerk=gewerk, name=name)


def merkmal_umbenennen(con: sqlite3.Connection, m: Merkmal, name: str) -> None:
    name = _zeile(name, "Punkt", 80, pflicht=True)
    if any(
        x.id != m.id and x.name.casefold() == name.casefold()
        for x in merkmale(con, m.projekt_id, m.gewerk)
    ):
        raise EingabeFehler(f"„{name}“ gibt es schon.")
    speichern(con, Merkmal, m.id, name=name)


def wertungen(con: sqlite3.Connection, pid: int | None = None) -> list[Wertung]:
    sql = "SELECT w.* FROM projekte_wertung w JOIN projekte_merkmal m ON m.id = w.merkmal_id"
    if pid is None:
        zeilen = con.execute(sql)
    else:
        zeilen = con.execute(f"{sql} WHERE m.projekt_id = ?", (pid,))
    return [Wertung(**z) for z in zeilen]


def _werten(con: sqlite3.Connection, a: Angebot, w: dict[str, str]) -> None:
    """Felder `stand-<Punkt>`, `aufschlag-<Punkt>` und `merknotiz-<Punkt>` des Formulars."""
    for m in merkmale(con, a.projekt_id, a.wofuer):
        if (stand := w.get(f"stand-{m.id}")) is None:
            continue
        if stand not in WERTUNGEN:
            raise EingabeFehler(f"{m.name}: Bitte ja, nein oder offen wählen.")
        roh = "" if stand == "ja" else w.get(f"aufschlag-{m.id}", "")
        aufschlag = betrag(roh, f"{m.name}, Aufschlag", leer=0, null=True)
        notiz = _zeile(w.get(f"merknotiz-{m.id}", ""), f"{m.name}, Notiz", 200)
        con.execute(
            "INSERT OR REPLACE INTO projekte_wertung VALUES (?, ?, ?, ?, ?)",
            (a.id, m.id, stand, aufschlag, notiz),
        )


def angebot_entfernen(con: sqlite3.Connection, a: Angebot) -> None:
    """Was nur geplant war, geht mit. Rechnungen bleiben."""
    con.execute("DELETE FROM projekte_rechnung WHERE angebot_id = ? AND geplant", (a.id,))
    entfernen(con, Angebot, a.id)
    if not alle(con, Angebot, a.projekt_id) or all(
        x.wofuer.casefold() != a.wofuer.casefold() for x in alle(con, Angebot, a.projekt_id)
    ):
        for m in merkmale(con, a.projekt_id, a.wofuer):
            entfernen(con, Merkmal, m.id)


@dataclass(frozen=True)
class Vergleich:
    """Ein Angebot im Vergleich seines Gewerks."""

    a: Angebot
    punkte: list[tuple[Merkmal, Wertung]]

    @property
    def aufschlag(self) -> int:
        return sum(w.aufschlag for _, w in self.punkte)

    @property
    def summe(self) -> int:
        return self.a.betrag + self.aufschlag

    @property
    def fehlt(self) -> list[str]:
        """Was vor einer Entscheidung noch zu klären ist."""
        felder = (("Lohnanteil", self.a.lohn is None), ("Gültigkeit", not self.a.gueltig))
        felder += (("Termin", not self.a.beginn), ("Zahlungsbedingungen", not self.a.bedingungen))
        out = [name for name, leer in felder if leer]
        out += [m.name for m, w in self.punkte if w.stand == "offen"]
        return out + [
            f"Aufschlag für {m.name}"
            for m, w in self.punkte
            if w.stand == "nein" and not w.aufschlag
        ]


def vergleich(
    angebote: list[Angebot], merkmale_: list[Merkmal], wertungen_: list[Wertung]
) -> list[tuple[str, list[Merkmal], list[Vergleich]]]:
    """Je Gewerk die Punkte und die Angebote, nach Preis mit Aufschlag."""
    je = {(w.angebot_id, w.merkmal_id): w for w in wertungen_}
    out = []
    for name, liste in gewerke(angebote):
        eigene = [m for m in merkmale_ if m.gewerk.casefold() == name.casefold()]
        spalten = [
            Vergleich(a, [(m, je.get((a.id, m.id)) or Wertung(a.id, m.id)) for m in eigene])
            for a in liste
        ]
        out.append((name, eigene, sorted(spalten, key=lambda x: (x.summe, x.a.id))))
    return out


def annehmen(con: sqlite3.Connection, a: Angebot) -> None:
    """Je Gewerk eines, das vorige verliert die Zusage."""
    for x in alle(con, Angebot, a.projekt_id):
        if x.wofuer.casefold() == a.wofuer.casefold():
            speichern(con, Angebot, x.id, angenommen=x.id == a.id)


_VERGLEICHEN = re.compile(r"\bangebote?\b.*\b(vergleichen|beauftragen)\b", re.IGNORECASE)


def vergleich_abhaken(con: sqlite3.Connection, pid: int, heute: date) -> str:
    """Ist jedes Gewerk vergeben, ist der Schritt „Angebote vergleichen und beauftragen“ getan.
    Liefert seinen Namen."""
    if not all(liste[0].angenommen for _, liste in gewerke(alle(con, Angebot, pid))):
        return ""
    for s in alle(con, Schritt, pid):
        if not s.erledigt and _VERGLEICHEN.search(s.name):
            abhaken(con, s, True, heute, datetime.now(UTC))
            return s.name
    return ""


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


# --- Kosten ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Auftrag:
    """Ein angenommenes Angebot mit seinen Nachträgen und Zahlungen."""

    angebot: Angebot
    nachtraege: list[Nachtrag]
    zahlungen: list[Rechnung]
    fehlendes: int = 0  # geschätzte Aufschläge für Leistungen, die nicht enthalten sind

    @property
    def freigegeben(self) -> int:
        return sum(n.betrag for n in self.nachtraege if n.stand == "freigegeben")

    @property
    def angefragt(self) -> int:
        return sum(max(n.betrag, 0) for n in self.nachtraege if n.stand == "angefragt")

    @property
    def summe(self) -> int:
        return max(self.angebot.betrag + self.freigegeben, 0)

    @property
    def abgerechnet(self) -> bool:
        return any(r.schluss and not r.geplant for r in self.zahlungen)

    @property
    def unverplant(self) -> int:
        """Beauftragt, aber weder berechnet noch als Zahlung geplant."""
        return 0 if self.abgerechnet else max(self.summe - sum(r.brutto for r in self.zahlungen), 0)

    @property
    def darueber(self) -> int:
        """So viel mehr als beauftragt steht in Rechnungen und Zahlungsplan."""
        return max(sum(r.brutto for r in self.zahlungen) - self.summe, 0)


def auftraege(
    angebote: list[Angebot],
    rechnungen: list[Rechnung],
    nachtraege: list[Nachtrag],
    wertungen_: list[Wertung],
) -> list[Auftrag]:
    out = []
    for a in angebote:
        if not a.angenommen:
            continue
        eigene = [n for n in nachtraege if n.angebot_id == a.id]
        gedeckt = {n.merkmal_id for n in eigene if n.stand != "abgelehnt"}
        fehlendes = sum(
            w.aufschlag
            for w in wertungen_
            if w.angebot_id == a.id and w.stand != "ja" and w.merkmal_id not in gedeckt
        )
        zahlungen = [r for r in rechnungen if r.angebot_id == a.id]
        out.append(Auftrag(a, eigene, zahlungen, fehlendes))
    return out


@dataclass(frozen=True)
class Kosten:
    budget: int | None
    beauftragt: int  # mit freigegebenen Nachträgen
    ausgegeben: int  # Rechnungen, bezahlt oder nicht
    offen: int  # davon noch nicht bezahlt
    geplant: int = 0  # Zahlungen, zu denen noch keine Rechnung da ist
    unverplant: int = 0  # beauftragt, aber noch in keiner Zahlung
    angefragt: int = 0  # Nachträge ohne Entscheidung
    fehlendes: int = 0  # geschätzt für Leistungen, die im Auftrag fehlen
    skonto: int = 0  # gespart
    auftraege: tuple[Auftrag, ...] = ()

    @property
    def rest(self) -> int:
        return (self.budget or 0) - self.ausgegeben

    @property
    def berechnet(self) -> int:
        return self.ausgegeben + self.skonto

    @property
    def bezahlt(self) -> int:
        return self.ausgegeben - self.offen

    @property
    def noch(self) -> int:
        """Was sicher noch zu zahlen ist."""
        return self.offen + self.geplant + self.unverplant

    @property
    def sicher(self) -> int:
        return self.bezahlt + self.noch

    @property
    def risiko(self) -> int:
        return self.angefragt + self.fehlendes


def kosten(
    p: Projekt,
    angebote: list[Angebot],
    rechnungen: list[Rechnung],
    nachtraege: list[Nachtrag] | tuple = (),
    wertungen_: list[Wertung] | tuple = (),
) -> Kosten:
    """Die einzige Stelle, die das Geld eines Projekts zusammenzählt."""
    alle_eigenen = [r for r in rechnungen if r.projekt_id == p.id and not r.ruht]
    eigene = [r for r in alle_eigenen if not r.geplant]
    liste = auftraege(
        [a for a in angebote if a.projekt_id == p.id], alle_eigenen, nachtraege, wertungen_
    )
    laufend = p.lage not in ("fertig", "verworfen")
    # Was niemand zugeordnet hat, kann zum Auftrag gehören: lieber nicht doppelt zählen
    lose = sum(r.brutto for r in alle_eigenen if r.angebot_id is None and not r.zusatz)
    return Kosten(
        p.budget,
        sum(a.summe for a in liste),
        sum(r.betrag for r in eigene),
        sum(r.betrag for r in eigene if not r.bezahlt),
        sum(r.betrag for r in alle_eigenen if r.geplant),
        max(sum(a.unverplant for a in liste) - lose, 0) if laufend else 0,
        sum(a.angefragt for a in liste) if laufend else 0,
        sum(a.fehlendes for a in liste if not a.abgerechnet) if laufend else 0,
        sum(r.abzug for r in eigene),
        tuple(liste),
    )


def kosten_von(con: sqlite3.Connection, p: Projekt) -> Kosten:
    return kosten(
        p,
        alle(con, Angebot, p.id),
        alle(con, Rechnung, p.id),
        alle(con, Nachtrag, p.id),
        wertungen(con, p.id),
    )


def _auftrag_von(con: sqlite3.Connection, pid: int, firma: str) -> int | None:
    """Der eine Auftrag dieser Firma. Bei mehreren entscheidet ein Mensch."""
    passend = [
        a.id
        for a in alle(con, Angebot, pid)
        if a.angenommen and a.firma.casefold() == firma.casefold()
    ]
    return passend[0] if len(passend) == 1 else None


def _zuordnung(
    con: sqlite3.Connection, pid: int, r: Rechnung | None, w: dict[str, str], firma: str
) -> dict:
    """Feld `zu`: „a7“ ist ein Auftrag, „0“ keiner. Fehlt es, entscheidet die Firma."""
    zu = w.get("zu")
    if zu == "0":
        return {"angebot_id": None, "zusatz": True}
    if zu and zu[:1] == "a":
        a = holen(con, Angebot, int(zu[1:])) if zu[1:].isascii() and zu[1:].isdecimal() else None
        bisher = r is not None and a is not None and r.angebot_id == a.id
        if a is None or a.projekt_id != pid or not (a.angenommen or bisher):
            raise EingabeFehler("Gehört zu: Diesen Auftrag gibt es nicht mehr. Bitte neu wählen.")
        return {"angebot_id": a.id, "zusatz": False}
    if zu == "" and r and not r.geplant:
        return {"angebot_id": None, "zusatz": False}
    if zu == "" and not r and gehoert_zu(con, pid):
        nr = _auftrag_von(con, pid, firma)
        if nr and not any(x.geplant and x.angebot_id == nr for x in alle(con, Rechnung, pid)):
            return {"angebot_id": nr}
        raise EingabeFehler("Gehört zu: Bitte wählen, sonst zählt der Betrag vielleicht doppelt.")
    if r and (r.angebot_id or r.zusatz or not r.geplant):
        return {}
    return {"angebot_id": _auftrag_von(con, pid, firma)}


def gehoert_zu(
    con: sqlite3.Connection, pid: int, geplante: bool = True, bisher: int | None = None
) -> list[tuple[str, str]]:
    """Zur Auswahl für `zu`: offene geplante Zahlungen, dann die Aufträge. `bisher` bleibt
    wählbar, auch wenn dieses Angebot den Zuschlag nicht mehr hat."""
    out = []
    if geplante:
        for r in alle(con, Rechnung, pid):
            if r.geplant and not r.ruht:
                out.append((str(r.id), f"{r.was}, {r.firma}, {euro(r.betrag)} geplant"))
    for a in alle(con, Angebot, pid):
        if a.angenommen or a.id == bisher:
            zusatz = f", {a.wofuer}" if a.wofuer else ""
            out.append((f"a{a.id}", f"Auftrag {a.firma}{zusatz}"))
    return out


def _skonto(w: dict[str, str], vom: date) -> dict:
    if not w.get("skonto", "").strip():
        return {"skonto": 0, "skonto_bis": None}
    satz = prozent(w["skonto"], "Skonto", 20)
    bis = tag_pruefen(w.get("skonto_bis", ""), "Skonto bis", pflicht=bool(satz))
    if bis and bis < vom:
        raise EingabeFehler("Skonto bis: Das liegt vor dem Datum der Rechnung.")
    return {"skonto": satz, "skonto_bis": bis if satz else None}


def einbehalt_zu(con: sqlite3.Connection, r: Rechnung | None) -> Rechnung | None:
    if r is None:
        return None
    return next(
        (x for x in alle(con, Rechnung, r.projekt_id) if x.einbehalt_zu == r.id),
        None,
    )


def _bezahlt(w: dict[str, str], feld: str, name: str, heute: date) -> date | None:
    tag = tag_pruefen(w.get(feld, ""), name, pflicht=False)
    if tag and tag > heute:
        raise EingabeFehler(f"{name}: Das Datum liegt in der Zukunft.")
    return tag


def rechnung_speichern(
    con: sqlite3.Connection, pid: int, r: Rechnung | None, w: dict[str, str], heute: date
) -> int:
    """Das Formular nennt die Beträge, wie sie auf der Rechnung stehen. Einbehalt und gezogener
    Skonto werden hier abgeteilt, damit überall sonst nur zählt, was wirklich fließt."""
    summe = betrag(w.get("betrag", ""), "Betrag")
    lohn = betrag(w.get("lohn", ""), "Davon Lohn", leer=0, null=True)
    if lohn > summe:
        raise EingabeFehler("Davon Lohn: Das ist mehr als der ganze Betrag.")
    bezahlt = _bezahlt(w, "bezahlt", "Bezahlt am", heute)
    vom = tag_pruefen(w.get("datum", ""), "Rechnung vom")
    firma = _zeile(w.get("firma", ""), "Firma oder Laden", pflicht=True)
    behalten = betrag(w.get("einbehalt", ""), "Einbehalt", leer=0, null=True)
    if behalten >= summe:
        raise EingabeFehler("Einbehalt: Das muss weniger sein als der ganze Betrag.")
    # Der Lohn wird im Jahr der Zahlung angerechnet, also anteilig mit einbehalten
    behalten_lohn = lohn * behalten // summe
    jetzt_betrag, jetzt_lohn = summe - behalten, lohn - behalten_lohn
    skonto = _skonto(w, vom)
    abzug = abzug_lohn = 0
    if w.get("skonto_gezogen") == "1":
        if not (skonto["skonto"] and bezahlt):
            raise EingabeFehler("Skonto abgezogen: Dafür fehlen der Satz oder der Tag der Zahlung.")
        abzug = anteil(jetzt_betrag, skonto["skonto"])
        abzug_lohn = anteil(jetzt_lohn, skonto["skonto"])
    werte = {
        "firma": firma,
        "was": _zeile(w.get("was", r.was if r else ""), "Wofür", 60),
        "datum": vom,
        "faellig": tag_pruefen(w.get("faellig", ""), "Zahlen bis", pflicht=False),
        "betrag": jetzt_betrag - abzug,
        "lohn": jetzt_lohn - abzug_lohn,
        "abzug": abzug,
        "abzug_lohn": abzug_lohn,
        "ueberweisung": w.get("ueberweisung") == "1",
        "bezahlt": bezahlt,
        "link": _link(w.get("link", "")),
        "notiz": _notiz(w.get("notiz", "")),
        "schluss": w.get("schluss") == "1",
        "geplant": False,
        **skonto,
        **_zuordnung(con, pid, r, w, firma),
    }
    if bezahlt != (r.bezahlt if r else None):
        werte["bezahlt_zeit"] = jetzt_text() if bezahlt else ""
    nr = speichern(con, Rechnung, r.id if r else None, projekt_id=pid, **werte)
    neu = holen(con, Rechnung, nr)
    _einbehalten(con, neu, behalten, behalten_lohn, w, heute)
    unterlage_merken(con, pid, neu.link, "rechnung", firma, vom)
    if bezahlt or (r and r.bezahlt):
        _frist_erledigen(con, neu.link, bezahlt)
    return nr


def _frist_erledigen(con: sqlite3.Connection, link: str, tag: date | None) -> None:
    if (nr := dokumentnummer(link)) is not None:
        dokumente.bezahlt(con, nr, tag)


def _einbehalten(
    con: sqlite3.Connection, r: Rechnung, summe: int, lohn: int, w: dict[str, str], heute: date
) -> None:
    alt = einbehalt_zu(con, r)
    if not summe:
        if alt:
            entfernen(con, Rechnung, alt.id)
        return
    bis = tag_pruefen(w.get("einbehalt_bis", ""), "Einbehalt bis")
    bezahlt = _bezahlt(w, "einbehalt_bezahlt", "Einbehalt ausgezahlt am", heute)
    werte = {
        "firma": r.firma,
        "was": "Einbehalt",
        "datum": r.datum,
        "faellig": bis,
        "betrag": summe,
        "lohn": lohn,
        "ueberweisung": r.ueberweisung,
        "bezahlt": bezahlt,
        "link": r.link,
        "notiz": "",
        "angebot_id": r.angebot_id,
        "zusatz": r.zusatz,
        "einbehalt_zu": r.id,
    }
    if bezahlt != (alt.bezahlt if alt else None):
        werte["bezahlt_zeit"] = jetzt_text() if bezahlt else ""
    speichern(con, Rechnung, alt.id if alt else None, projekt_id=r.projekt_id, **werte)


def _schritt(con: sqlite3.Connection, pid: int, roh: str) -> int | None:
    if not roh:
        return None
    s = holen(con, Schritt, int(roh)) if roh.isascii() and roh.isdecimal() else None
    if s is None or s.projekt_id != pid:
        raise EingabeFehler("Nach welchem Schritt: Den gibt es nicht mehr. Bitte neu wählen.")
    return s.id


def zahlung_planen(
    con: sqlite3.Connection, pid: int, r: Rechnung | None, w: dict[str, str], heute: date
) -> int:
    """Eine Zahlung, zu der es noch keine Rechnung gibt. Kommt sie, wird derselbe Eintrag zur
    Rechnung, so zählt nichts doppelt."""
    firma = _zeile(w.get("firma", ""), "An wen", pflicht=True)
    werte = {
        "was": _zeile(w.get("was", ""), "Wofür", 60, pflicht=True),
        "firma": firma,
        "betrag": betrag(w.get("betrag", ""), "Betrag"),
        "faellig": tag_pruefen(w.get("faellig", ""), "Wann", pflicht=False),
        "schritt_id": _schritt(con, pid, w.get("schritt", "")),
        **_zuordnung(con, pid, r, w, firma),
    }
    if r:
        return speichern(con, Rechnung, r.id, **werte)
    return _geplant(con, pid, heute, **werte)


def _geplant(con: sqlite3.Connection, pid: int, heute: date, **werte) -> int:
    rest = {"lohn": 0, "ueberweisung": True, "link": "", "notiz": "", "geplant": True}
    return speichern(con, Rechnung, None, projekt_id=pid, datum=heute, **rest, **werte)


def zu_verplanen(k: Kosten) -> list[tuple[Auftrag, int]]:
    """Aufträge, von denen noch nicht alles in Rechnungen oder im Zahlungsplan steht, mit dem
    Betrag. Nicht zugeordnete Rechnungen gehen zuerst von denen derselben Firma ab."""
    rest, out = k.unverplant, []
    for a in k.auftraege:
        teil = min(a.unverplant, rest)
        rest -= teil
        if teil:
            out.append((a, teil))
    return out


def schlussrest(k: Kosten, r: Rechnung) -> int:
    """Was zur geplanten Schlussrechnung noch dazukommt, etwa freigegebene Nachträge. Nur, wenn
    danach nichts mehr geplant ist: Ein Rest kann sonst auch in einem Abschlag stecken."""
    a = next((a for a in k.auftraege if a.angebot.id == r.angebot_id), None)
    if a is None or not _SCHLUSS.search(r.was) or sum(x.geplant for x in a.zahlungen) != 1:
        return 0
    return next((summe for x, summe in zu_verplanen(k) if x is a), 0)


def ratenvorschlag(a: Auftrag) -> list[tuple[int, str]]:
    """Anteil in Tausendstel Prozent und Name. Gibt es schon Zahlungen, bleibt ein Rest."""
    if a.zahlungen:
        return [(100_000, "Restzahlung")]
    return zahlungsbedingungen.raten(a.angebot.bedingungen) or zahlungsbedingungen.UEBLICH


RATEN_MAX = 8


def raten_lesen(con: sqlite3.Connection, pid: int, w: dict[str, str]) -> list[dict]:
    out = []
    for i in range(1, RATEN_MAX + 1):
        if not w.get(f"prozent-{i}", "").strip():
            if w.get(f"was-{i}", "").strip():
                raise EingabeFehler(f"{i}. Zahlung: Wie viel Prozent sind es?")
            continue
        satz = prozent(w[f"prozent-{i}"], f"{i}. Zahlung", 100)
        if satz:
            out.append(
                {
                    "satz": satz,
                    "was": _zeile(w.get(f"was-{i}", ""), f"{i}. Zahlung, wofür", 60, pflicht=True),
                    "faellig": tag_pruefen(w.get(f"faellig-{i}", ""), f"{i}. Zahlung", False),
                    "schritt_id": _schritt(con, pid, w.get(f"schritt-{i}", "")),
                }
            )
    # Drei Drittel sind 99,9 oder 99,999 Prozent, die letzte Zahlung nimmt den Rest
    if abs(sum(x["satz"] for x in out) - 100_000) > 100:
        zusammen = prozent_text(sum(x["satz"] for x in out))
        raise EingabeFehler(f"Zusammen sind es {zusammen} Prozent, es müssen 100 sein.")
    return out


def zahlungsplan(
    con: sqlite3.Connection,
    p: Projekt,
    heute: date,
    nr: int | None = None,
    raten: list[dict] | None = None,
) -> int:
    """Abschläge auf den Cent genau über das, was noch nicht verplant ist. Ohne `raten` gilt der
    Vorschlag, ohne `nr` für alle Aufträge. Liefert, wie viele Zahlungen entstanden sind."""
    anzahl = 0
    for a, summe in zu_verplanen(kosten_von(con, p)):
        if nr is not None and a.angebot.id != nr:
            continue
        teile = raten or [{"satz": s, "was": was} for s, was in ratenvorschlag(a)]
        rest = summe
        for i, teil in enumerate(teile, 1):
            wert = rest if i == len(teile) else min(summe * teil["satz"] // 100_000, rest)
            rest -= wert
            if wert:
                mehr = {k: w for k, w in teil.items() if k != "satz"}
                mehr |= {"firma": a.angebot.firma, "angebot_id": a.angebot.id, "betrag": wert}
                _geplant(con, p.id, heute, **mehr)
                anzahl += 1
    return anzahl


def bezahlen(con: sqlite3.Connection, r: Rechnung, heute: date, mit_skonto: bool = False) -> None:
    if r.bezahlt:
        return
    werte = {"datum": heute, "geplant": False} if r.geplant else {}
    if mit_skonto and r.skonto_betrag:
        ab, ab_lohn = r.skonto_betrag, anteil(r.lohn, r.skonto)
        werte |= {"betrag": r.betrag - ab, "abzug": ab}
        werte |= {"lohn": r.lohn - ab_lohn, "abzug_lohn": ab_lohn}
    speichern(con, Rechnung, r.id, bezahlt=heute, bezahlt_zeit=jetzt_text(), **werte)
    if not r.einbehalt_zu:
        _frist_erledigen(con, r.link, heute)


# --- Nachträge ---------------------------------------------------------------------------------


def nachtrag_speichern(
    con: sqlite3.Connection, pid: int, n: Nachtrag | None, w: dict[str, str], heute: date
) -> int:
    nummer = w.get("angebot", "")
    a = holen(con, Angebot, int(nummer)) if nummer.isascii() and nummer.isdecimal() else None
    if a is None or a.projekt_id != pid or not (a.angenommen or (n and n.angebot_id == a.id)):
        raise EingabeFehler("Bitte wählen, zu welchem Auftrag der Nachtrag gehört.")
    merkmal = w.get("merkmal", "")
    eigene = {str(m.id): m.id for m in merkmale(con, pid, a.wofuer)}
    if merkmal and merkmal not in eigene:
        raise EingabeFehler("Diese fehlende Leistung gehört nicht zu dem Auftrag.")
    stand = w.get("stand", n.stand if n else "angefragt")
    if stand not in NACHTRAG:
        raise EingabeFehler("Bitte einen Stand auswählen.")
    werte = {
        "angebot_id": a.id,
        "merkmal_id": eigene.get(merkmal),
        "was": _zeile(w.get("was", ""), "Was kommt dazu?", 80, pflicht=True),
        "grund": _zeile(w.get("grund", ""), "Warum?", 200),
        "betrag": betrag(w.get("betrag", ""), "Betrag", minus=True),
        "datum": tag_pruefen(w.get("datum", "") or heute.isoformat(), "Vom"),
        "stand": stand,
    }
    return speichern(con, Nachtrag, n.id if n else None, projekt_id=pid, **werte)


# --- Abnahme je Auftrag ------------------------------------------------------------------------


def abnahme_speichern(con: sqlite3.Connection, a: Angebot, w: dict[str, str]) -> None:
    """Die Frist trägt ein Mensch ein. Die üblichen Jahre sind nur ein Vorschlag."""
    tag = tag_pruefen(w.get("abnahme", ""), "Abnahme am", pflicht=False)
    bis = tag_pruefen(w.get("gewaehr", ""), "Gewährleistung bis", pflicht=False)
    jahre = w.get("jahre", "")
    if jahre not in ("", "2", "4", "5"):
        raise EingabeFehler("Bitte die Gewährleistung auswählen.")
    if jahre and not bis:
        if not tag:
            raise EingabeFehler("Abnahme am: Ohne den Tag lässt sich die Frist nicht rechnen.")
        bis = plus_monate(tag, 12 * int(jahre))
    if tag and bis and bis < tag:
        raise EingabeFehler("Die Gewährleistung endet vor der Abnahme.")
    gesehen = a.gewaehr_gesehen and bis == a.gewaehr
    speichern(con, Angebot, a.id, abnahme=tag, gewaehr=bis, gewaehr_gesehen=gesehen)


# --- Unterlagen --------------------------------------------------------------------------------


def dokumentnummer(link: str) -> int | None:
    m = re.fullmatch(r"/dokumente/([1-9]\d{0,9})", link)
    return int(m[1]) if m and int(m[1]) < 2**31 else None


def unterlage_merken(
    con: sqlite3.Connection, pid: int, link: str, art: str, absender: str, tag: date | None = None
) -> None:
    """Der Link eines Angebots oder einer Rechnung führt in die Unterlagen des Projekts."""
    nr = dokumentnummer(link)
    if nr is None:
        return
    d = con.execute("SELECT * FROM dokumente_dokument WHERE id = ?", (nr,)).fetchone()
    werte = (d["titel"], d["absender"], d["datum"]) if d else (f"Dokument {nr}", absender, tag)
    con.execute(
        "INSERT OR IGNORE INTO projekte_unterlage (projekt_id, nr, art, titel, absender, datum)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            pid,
            nr,
            art,
            *werte[:2],
            werte[2].isoformat() if isinstance(werte[2], date) else werte[2],
        ),
    )


# --- Steuer ------------------------------------------------------------------------------------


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
    satz, hoechstens = STEUER[max((j for j in STEUER if j <= jahr), default=min(STEUER))]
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
        if r.bezahlt or r.ruht or (r.geplant and p.lage in ("idee", "verworfen")):
            continue
        ziel, bis = f"/projekte/{p.id}#kosten", heute + ZAHLUNG_VORLAUF
        # Ein Schritt ohne laufendes Projekt sagt noch nichts über den Termin
        tag = r.faellig if p.lage == "geplant" else r.termin
        if r.skonto_geht(heute) and r.skonto_bis <= bis:
            titel, text = f"Skonto nutzen: {r.titel}", f"{wann(r.skonto_bis, heute)}, {p.name}"
            out.append(anstehend.Punkt(r.skonto_bis, titel, text, ziel, "werkzeug"))
        elif r.geplant and not r.faellig and r.schritt_fertig and p.lage != "geplant":
            titel, text = f"Rechnung erwartet: {r.titel}", f"„{r.schritt}“ ist erledigt, {p.name}"
            out.append(anstehend.Punkt(heute, titel, text, ziel, "werkzeug"))
        elif tag and tag <= bis:
            titel, text = f"Zahlung: {r.titel}", f"{wann(tag, heute)}, {p.name}"
            punkt = anstehend.Punkt(tag, titel, text, ziel, "werkzeug")
            if not (r.geplant or r.einbehalt_zu) and (nr := dokumentnummer(r.link)):
                punkt = replace(punkt, gleich=f"zahlen-{nr}")
            out.append(punkt)
    for a in alle(con, Angebot):
        p = projekte[a.projekt_id]
        if not a.angenommen or p.lage == "verworfen":
            continue
        ziel = f"/projekte/{p.id}#abnahme"
        # Mit eingetragener Gewährleistung ist sie heute schon gewesen
        war_schon = a.abnahme == heute and a.gewaehr
        if a.abnahme and heute <= a.abnahme <= heute + ABNAHME_VORLAUF and not war_schon:
            text = f"{wann(a.abnahme, heute)}, {p.name}"
            out.append(anstehend.Punkt(a.abnahme, f"Abnahme: {a.firma}", text, ziel, "werkzeug"))
        if a.gewaehr and not a.gewaehr_gesehen and _gewaehr_nah(a.gewaehr, heute):
            titel, text = f"Auf Mängel prüfen: {a.firma}", wann(a.gewaehr, heute)
            text = f"Gewährleistung endet {text}, {p.name}"
            weg = f"/projekte/abnahme/{a.id}/gesehen"
            out.append(anstehend.Punkt(a.gewaehr, titel, text, ziel, "werkzeug", weg))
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
            and _gewaehr_nah(p.gewaehr, heute)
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
    return out + [punkt for quelle in WEITERE_PUNKTE for punkt in quelle(con, heute, projekte)]


def _gewaehr_nah(bis: date, heute: date) -> bool:
    return plus_monate(bis, -GEWAEHR_VORLAUF) <= heute <= bis


# Tagebuch und Ähnliches hängen sich hier an: (con, heute, Projekte) → Punkte, (con) → Stellen
WEITERE_PUNKTE: list = []
WEITERE_STELLEN: list = []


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
    for n in alle(con, Nachtrag):
        stellen.setdefault(n.projekt_id, []).append((f"{n.was}\n{n.grund}", f"Nachtrag: {n.was}"))
    for u in alle(con, Unterlage):
        eintrag = (f"{u.titel}\n{u.absender}", f"Dokument: {u.titel}")
        stellen.setdefault(u.projekt_id, []).append(eintrag)
    for quelle in WEITERE_STELLEN:
        for pid, inhalt, text in quelle(con):
            stellen.setdefault(pid, []).append((inhalt, text))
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
