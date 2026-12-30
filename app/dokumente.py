"""Dokumente: Zuordnungen, Regeln, bestätigte Beträge und Fristen.

Die Dokumente selbst liegen in Paperless. Hier stehen nur ihre Nummern mit Titel, Absender und
Datum, damit Listen und Fristen auch ohne Paperless da sind.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from app import anstehend, einstellungen, suche
from app.dienste.paperless import Dok
from app.einstellungen import EingabeFehler
from app.fundstellen import ARTEN
from app.geld import eingabe

# Kennung → Name und Symbol
BEREICHE = {
    "haus": ("Haus", "haus"),
    "auto": ("Auto", "auto"),
    "versicherung": ("Versicherung", "schirm"),
    "gesundheit": ("Gesundheit", "puls"),
    "finanzen": ("Finanzen", "euro"),
    "steuer": ("Steuer", "tabelle"),
    "geraete": ("Geräte", "werkzeug"),
    "sonstiges": ("Sonstiges", "dokument"),
}
OHNE = "ohne"  # angesehen, nichts zu tun
THEMEN = {
    "handwerker": "Handwerker und haushaltsnahe Leistungen",
    "versicherungen": "Versicherungen",
    "arbeit": "Arbeit",
    "spenden": "Spenden",
    "kinder": "Kinder und Betreuung",
    "photovoltaik": "Photovoltaik",
    "sonstiges": "Sonstiges",
}
FELDER = {"absender": "Absender", "titel": "Titel", "text": "Text"}
_FILTER = {
    "absender": "correspondent__name__icontains",
    "titel": "title__icontains",
    "text": "content__icontains",
}
VORLAUF = 14
BETRAG_MAX = 10_000_000_00
_MONATE = [
    "Jan.",
    "Feb.",
    "März",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "Aug.",
    "Sept.",
    "Okt.",
    "Nov.",
    "Dez.",
]


# --- Anzeige und Eingabe -------------------------------------------------------------------------


def euro(cent: int) -> str:
    ganze, rest = divmod(cent, 100)
    return f"{ganze:,}".replace(",", ".") + f",{rest:02d}\u00a0€"


def tag_text(tag: date, heute: date | None = None) -> str:
    jahr = "" if heute and tag.year == heute.year else f" {tag.year}"
    return f"{tag.day}. {_MONATE[tag.month - 1]}{jahr}"


def wann(tag: date, heute: date) -> str:
    tage = (tag - heute).days
    if tage < -1:
        return f"seit {-tage} Tagen vorbei"
    nah = {-1: "seit gestern vorbei", 0: "heute", 1: "bis morgen"}
    # Im nächsten halben Jahr ist klar, welches Jahr gemeint ist
    return nah.get(tage) or f"bis {tag_text(tag, tag if tage < 180 else heute)}"


def betrag_lesen(roh: str) -> int | None:
    text = re.sub(r"\s|€|EUR", "", roh, flags=re.IGNORECASE)
    if not text:
        return None
    m = re.fullmatch(r"(\d{1,9}|\d{1,3}(?:\.\d{3})+)(?:,(\d{1,2}))?", text) or re.fullmatch(
        r"(\d{1,9})\.(\d{1,2})", text
    )
    wert = int(m[1].replace(".", "")) * 100 + int((m[2] or "0").ljust(2, "0")) if m else 0
    if not 0 < wert <= BETRAG_MAX:
        raise EingabeFehler("Betrag: Bitte einen Betrag wie 84,50 eingeben.")
    return wert


def tag_lesen(roh: str, name: str = "Frist") -> date:
    try:
        tag = date.fromisoformat(roh.strip())
    except ValueError:
        tag = date.min
    if not 1990 <= tag.year <= 2100:
        raise EingabeFehler(f"{name}: Bitte ein gültiges Datum eingeben.")
    return tag


def jahr_lesen(roh: str) -> int:
    if not re.fullmatch(r"\d{4}", roh.strip()) or not 1990 <= int(roh) <= 2100:
        raise EingabeFehler("Steuerjahr: Bitte ein Jahr wie 2026 eingeben.")
    return int(roh)


def ohne_betrag(text: str) -> str:
    """Titel aus Paperless können Beträge enthalten, auf der Startseite stehen keine."""
    text = re.sub(
        r"(?:(?:€|\bEUR)\s?\d[\d.]*(?:,\d{1,2})?)|(?:\d[\d.]*(?:,\d{1,2})?\s?(?:€|EUR\b|Euro\b))"
        r"|\b\d[\d.]*,\d{2}\b",
        "",
        text,
    )
    return " ".join(text.split()).strip(" ,-:") or "Dokument"


# --- Einstellungen -------------------------------------------------------------------------------


def ab(con: sqlite3.Connection, heute: date) -> date:
    """Was früher in Paperless kam, gilt nicht als neu."""
    wert = einstellungen.lesen(con, "dokumente", {}).get("ab")
    return date.fromisoformat(wert) if wert else heute


def ab_setzen(con: sqlite3.Connection, tag: date) -> None:
    alt = einstellungen.lesen(con, "dokumente", {})
    einstellungen.setzen(con, "dokumente", {**alt, "ab": tag.isoformat()})


def verbunden(con: sqlite3.Connection, link: str, heute: date) -> None:
    """Beim ersten Verbinden beginnt „neu“ mit dem heutigen Tag."""
    alt = einstellungen.lesen(con, "dokumente", {})
    einstellungen.setzen(con, "dokumente", {"ab": heute.isoformat(), **alt, "link": link})


def link(con: sqlite3.Connection) -> str:
    """Adresse für den Browser, falls sie von der des Servers abweicht."""
    return einstellungen.lesen(con, "dokumente", {}).get("link", "")


def link_pruefen(roh: str) -> str:
    if not roh.strip():
        return ""
    return einstellungen.adresse_pruefen(roh).split("?")[0].split("#")[0].rstrip("/")


# --- Zuordnungen ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Eintrag:
    id: int
    titel: str
    absender: str
    datum: date
    bereich: str = ""  # leer: angesehen, nichts zu tun
    thema: str = ""  # leer: nicht für die Steuer
    jahr: int | None = None
    betrag: int | None = None
    frist: date | None = None
    art: str = ""
    erledigt: str | None = None  # Tag, an dem die Frist erledigt wurde

    @property
    def bereich_name(self) -> str:
        return BEREICHE[self.bereich][0] if self.bereich else "Ohne Bereich"

    @property
    def bereich_pfad(self) -> str:
        return f"/dokumente/bereich/{self.bereich or OHNE}"


_SPALTEN = "id, titel, absender, datum, bereich, thema, jahr, betrag, frist, art, erledigt"


def _eintrag(z: sqlite3.Row) -> Eintrag:
    w = dict(z)
    w["datum"] = date.fromisoformat(w["datum"])
    w["frist"] = date.fromisoformat(w["frist"]) if w["frist"] else None
    return Eintrag(**w)


def _suchen(con: sqlite3.Connection, bedingung: str, *werte) -> list[Eintrag]:
    sql = f"SELECT {_SPALTEN} FROM dokumente_dokument WHERE {bedingung}"  # noqa: S608
    return [_eintrag(z) for z in con.execute(sql, werte)]


def eintrag(con: sqlite3.Connection, nr: int) -> Eintrag | None:
    return next(iter(_suchen(con, "id = ?", nr)), None)


def uebernahme(con: sqlite3.Connection, nr: int) -> dict[str, str]:
    """Was ein Formular in einem anderen Bereich aus einem eingeordneten Dokument vorausfüllt."""
    e = eintrag(con, nr) if 0 < nr < 2**31 else None
    if e is None:
        return {}
    return {
        "titel": e.titel,
        "absender": e.absender,
        "datum": e.datum.isoformat(),
        "betrag": eingabe(e.betrag) if e.betrag else "",
        "link": f"/dokumente/{nr}",
        "bereich": e.bereich,
        # Nur beim Zahlen sagt die Frist etwas über eine Rechnung
        "faellig": e.frist.isoformat() if e.art == "zahlen" and e.frist else "",
        "bezahlt": (e.erledigt or "") if e.art == "zahlen" and e.frist else "",
    }


def bekannte(con: sqlite3.Connection) -> set[int]:
    return {z["id"] for z in con.execute("SELECT id FROM dokumente_dokument")}


def neu(bereich: str, dok: Dok, thema: str = "", **mehr) -> Eintrag:
    if thema:
        mehr.setdefault("jahr", dok.datum.year)
    return Eintrag(dok.id, dok.titel, dok.absender, dok.datum, bereich, thema, **mehr)


def speichern(con: sqlite3.Connection, e: Eintrag, nur_neu: bool = False) -> bool:
    """`nur_neu` lässt stehen, was schon jemand zugeordnet hat."""
    if e.bereich and e.bereich not in BEREICHE:
        raise EingabeFehler("Bitte einen Bereich wählen.")
    if e.thema and e.thema not in THEMEN:
        raise EingabeFehler("Bitte ein Thema für die Steuer wählen.")
    werte = {**vars(e), "datum": e.datum.isoformat(), "frist": e.frist and e.frist.isoformat()}
    if nur_neu and eintrag(con, e.id):
        return False
    con.execute(
        f"INSERT OR REPLACE INTO dokumente_dokument ({_SPALTEN}) VALUES ("  # noqa: S608
        + ", ".join(f":{s}" for s in _SPALTEN.split(", "))
        + ")",
        werte,
    )
    return True


def vergessen(con: sqlite3.Connection, nr: int) -> None:
    con.execute("DELETE FROM dokumente_dokument WHERE id = ?", (nr,))


def erledigen(con: sqlite3.Connection, nr: int, heute: date) -> None:
    con.execute(
        "UPDATE dokumente_dokument SET erledigt = ?"
        " WHERE id = ? AND frist IS NOT NULL AND erledigt IS NULL",
        (heute.isoformat(), nr),
    )


def bezahlt(con: sqlite3.Connection, nr: int, tag: date | None) -> None:
    """Die Rechnung dazu ist bezahlt, also ist auch die Frist zum Zahlen erledigt. Ohne `tag` war
    es ein Irrtum, sie ist wieder offen. Eine andere Frist, etwa für einen Widerspruch, bleibt."""
    e = eintrag(con, nr)
    if e and e.art == "zahlen":
        if tag:
            erledigen(con, nr, tag)
        else:
            con.execute("UPDATE dokumente_dokument SET erledigt = NULL WHERE id = ?", (nr,))


def offene_fristen(con: sqlite3.Connection, bis: date = date.max) -> list[Eintrag]:
    return _suchen(
        con,
        "frist IS NOT NULL AND erledigt IS NULL AND frist <= ? ORDER BY frist, titel",
        bis.isoformat(),
    )


def je_bereich(con: sqlite3.Connection) -> dict[str, int]:
    zeilen = con.execute("SELECT bereich, COUNT(*) FROM dokumente_dokument GROUP BY bereich")
    return {z[0]: z[1] for z in zeilen}


def im_bereich(con: sqlite3.Connection, bereich: str) -> dict[int, list[Eintrag]]:
    """Nach Jahr, das Neueste zuerst."""
    jahre: dict[int, list[Eintrag]] = {}
    for e in _suchen(con, "bereich = ? ORDER BY datum DESC, id DESC", bereich):
        jahre.setdefault(e.datum.year, []).append(e)
    return jahre


def finden(con: sqlite3.Connection, text: str, hoechstens: int = 20) -> list[Eintrag]:
    """Nur in Titel und Absender des Zugeordneten, dafür ohne Paperless."""
    suchwort = text.casefold()
    alle = _suchen(con, "1 ORDER BY datum DESC, id DESC")
    return [e for e in alle if suchwort in f"{e.titel} {e.absender}".casefold()][:hoechstens]


# --- Regeln --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Regel:
    id: int
    feld: str
    enthaelt: str
    bereich: str
    thema: str

    @property
    def text(self) -> str:
        return f"{FELDER[self.feld]} enthält „{self.enthaelt}“"

    @property
    def filter(self) -> dict[str, str]:
        """Dieselbe Bedingung als Abfrage in Paperless."""
        return {_FILTER[self.feld]: self.enthaelt}

    def passt(self, dok: Dok) -> bool:
        return self.enthaelt.casefold() in getattr(dok, self.feld).casefold()


def regeln(con: sqlite3.Connection) -> list[Regel]:
    return [
        Regel(**z)
        for z in con.execute(
            "SELECT id, feld, enthaelt, bereich, thema FROM dokumente_regel ORDER BY id"
        )
    ]


def regel_fuer(liste: list[Regel], dok: Dok) -> Regel | None:
    """Die erste, die passt."""
    return next((r for r in liste if r.passt(dok)), None)


def regel_speichern(
    con: sqlite3.Connection, feld: str, enthaelt: str, bereich: str, thema: str = ""
) -> int:
    """Gibt es die Bedingung schon, bekommt sie das neue Ziel."""
    enthaelt = " ".join(enthaelt.split())
    if feld not in FELDER:
        raise EingabeFehler("Bitte wählen, wo gesucht wird.")
    if not 3 <= len(enthaelt) <= 100:
        raise EingabeFehler("Bitte einen Suchtext mit 3 bis 100 Zeichen eingeben.")
    if bereich not in BEREICHE:
        raise EingabeFehler("Bitte einen Bereich wählen.")
    if thema and thema not in THEMEN:
        raise EingabeFehler("Bitte ein Thema für die Steuer wählen.")
    for r in regeln(con):
        if (r.feld, r.enthaelt.casefold()) == (feld, enthaelt.casefold()):
            con.execute(
                "UPDATE dokumente_regel SET bereich = ?, thema = ? WHERE id = ?",
                (bereich, thema, r.id),
            )
            return r.id
    return con.execute(
        "INSERT INTO dokumente_regel (feld, enthaelt, bereich, thema) VALUES (?, ?, ?, ?)",
        (feld, enthaelt, bereich, thema),
    ).lastrowid


def regel_entfernen(con: sqlite3.Connection, rid: int) -> None:
    con.execute("DELETE FROM dokumente_regel WHERE id = ?", (rid,))


# --- Steuer --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Thema:
    kennung: str
    name: str
    liste: list[Eintrag]

    @property
    def summe(self) -> int:
        return sum(e.betrag or 0 for e in self.liste)

    @property
    def offen(self) -> int:
        return sum(e.betrag is None for e in self.liste)


@dataclass(frozen=True)
class Erwartet:
    """Gab es im Vorjahr zu diesem Thema von diesem Absender."""

    thema: str
    absender: str
    stand: str  # „da“, „fehlt“ oder „abgehakt“

    @property
    def thema_name(self) -> str:
        return THEMEN[self.thema]


def steuerjahre(con: sqlite3.Connection, heute: date) -> list[int]:
    """Vorgeschlagen ist bis Juli das Vorjahr, danach das laufende."""
    zeilen = con.execute("SELECT DISTINCT jahr FROM dokumente_dokument WHERE thema != ''")
    return sorted({heute.year, heute.year - 1} | {z["jahr"] for z in zeilen}, reverse=True)


def steuerjahr(heute: date) -> int:
    return heute.year - (heute.month <= 7)


def steuer(con: sqlite3.Connection, jahr: int) -> list[Thema]:
    alle = _suchen(con, "thema != '' AND jahr = ? ORDER BY datum, id", jahr)
    themen = [Thema(k, n, [e for e in alle if e.thema == k]) for k, n in THEMEN.items()]
    return [t for t in themen if t.liste]


def _wer(e: Eintrag) -> str:
    """Ohne Absender hilft der Titel, aber ohne Jahreszahl."""
    return e.absender or " ".join(re.sub(r"\d+", "", e.titel).split()) or e.titel


def erwartet(con: sqlite3.Connection, jahr: int) -> list[Erwartet]:
    def paare(j: int) -> dict[tuple[str, str], str]:
        liste = _suchen(con, "thema != '' AND jahr = ? ORDER BY absender, titel", j)
        return {(e.thema, _wer(e).casefold()): _wer(e) for e in liste}

    da = paare(jahr)
    zeilen = con.execute("SELECT thema, absender FROM dokumente_abgehakt WHERE jahr = ?", (jahr,))
    weg = {(z["thema"], z["absender"]) for z in zeilen}
    return [
        Erwartet(k[0], name, "da" if k in da else "abgehakt" if k in weg else "fehlt")
        for k, name in sorted(
            paare(jahr - 1).items(), key=lambda p: (list(THEMEN).index(p[0][0]), p[0][1])
        )
    ]


def abhaken(con: sqlite3.Connection, jahr: int, thema: str, absender: str, ja: bool) -> None:
    schluessel = (jahr, thema, absender.casefold())
    if not ja:
        con.execute(
            "DELETE FROM dokumente_abgehakt WHERE jahr = ? AND thema = ? AND absender = ?",
            schluessel,
        )
    elif any((e.thema, e.absender.casefold()) == schluessel[1:] for e in erwartet(con, jahr)):
        con.execute("INSERT OR IGNORE INTO dokumente_abgehakt VALUES (?, ?, ?)", schluessel)


# --- Startseite und Suche ------------------------------------------------------------------------


def _anstehend(con: sqlite3.Connection, heute: date) -> list[anstehend.Punkt]:
    return [
        anstehend.Punkt(
            e.frist,
            f"{ARTEN[e.art]}: {ohne_betrag(e.titel)}",
            ", ".join(filter(None, (wann(e.frist, heute), e.absender))),
            f"/dokumente/{e.id}",
            "dokument",
            f"/dokumente/{e.id}/erledigt",
            gleich=f"zahlen-{e.id}" if e.art == "zahlen" else "",
        )
        for e in offene_fristen(con, heute + timedelta(days=VORLAUF))
    ]


def _suche(con: sqlite3.Connection, text: str) -> list[suche.Treffer]:
    return [
        suche.Treffer(
            e.titel,
            ", ".join(filter(None, (e.absender, tag_text(e.datum), e.bereich_name))),
            f"/dokumente/{e.id}",
            "Dokumente",
        )
        for e in finden(con, text)
    ]


anstehend.QUELLEN["dokumente"] = _anstehend
suche.QUELLEN["dokumente"] = _suche
suche.WEITER["dokumente"] = ("In allen Dokumenten suchen", "/dokumente/suche")
