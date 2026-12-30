"""Lernen: Themen mit Stufen, Lektionen, Projekten und Prüfungen, dazu die Einheit für heute.

Ein Thema gehört einer Person und kann gemeinsam sein. Wer es lernt, hat einen Eintrag in
`lernen_weg`; der Lernstand gehört immer einer Person. Karten stehen in `app/lernkarten.py`.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta

from app import lernkarten, suche
from app.einstellungen import EingabeFehler, adresse_pruefen
from app.lernplan import ARTEN, PLAENE, SPRACHEN, STUNDEN, VORWISSEN
from app.lerntext import eingabe, formatiert  # noqa: F401

NAME_MAX, ZIEL_MAX, TITEL_MAX = 80, 200, 120
INHALT_MAX, UEBUNG_MAX, NOTIZ_MAX = 12000, 2000, 2000
URTEILE = {"sitzt": "Sitzt", "wackelt": "Wackelt noch"}


# --- Themen ------------------------------------------------------------------------------------

# Wer in `lernen_weg` steht, lernt das Thema und darf hinein
_THEMA = """
    SELECT t.*, w.ab, w.eingestuft, w.pause, COALESCE((SELECT MAX(f.gelernt)
        FROM lernen_fortschritt f JOIN lernen_lektion l ON l.id = f.lektion
        WHERE f.person = w.person AND l.thema = t.id), '') AS zuletzt
    FROM lernen_thema t JOIN lernen_weg w ON w.thema = t.id AND w.person = ?"""


def themen(con: sqlite3.Connection, person: int) -> list[sqlite3.Row]:
    """Alles, was die Person lernt. Zuerst, was am längsten nicht dran war."""
    return con.execute(f"{_THEMA} ORDER BY w.pause, zuletzt, t.id", (person,)).fetchall()


def thema(con: sqlite3.Connection, person: int, tid: int) -> sqlite3.Row | None:
    return con.execute(f"{_THEMA} WHERE t.id = ?", (person, tid)).fetchone()


def angebote(con: sqlite3.Connection, person: int) -> list[sqlite3.Row]:
    """Gemeinsame Themen anderer, die diese Person noch nicht mitlernt."""
    return con.execute(
        "SELECT t.id, t.name, t.ziel, p.name AS von FROM lernen_thema t"
        " JOIN person p ON p.id = t.person WHERE t.gemeinsam AND NOT EXISTS"
        " (SELECT 1 FROM lernen_weg w WHERE w.thema = t.id AND w.person = ?) ORDER BY t.id",
        (person,),
    ).fetchall()


def mitlernende(con: sqlite3.Connection, person: int, tid: int) -> list[sqlite3.Row]:
    """Die anderen, die dieses Thema lernen."""
    return con.execute(
        "SELECT p.id, p.name FROM lernen_weg w JOIN person p ON p.id = w.person"
        " WHERE w.thema = ? AND p.id != ? ORDER BY p.name",
        (tid, person),
    ).fetchall()


def angaben_pruefen(name: str, ziel: str, vorwissen: str, stunden: str = "2") -> dict:
    if vorwissen not in VORWISSEN:
        raise EingabeFehler("Bitte auswählen, was du schon kannst.")
    if stunden not in map(str, STUNDEN):
        raise EingabeFehler("Bitte auswählen, wie viel Zeit du hast.")
    return {
        "name": eingabe(name, "Thema", NAME_MAX),
        "ziel": eingabe(ziel, "Ziel", ZIEL_MAX),
        "vorwissen": vorwissen,
        "stunden": int(stunden),
    }


def thema_anlegen(
    con: sqlite3.Connection, person: int, a: dict, gemeinsam: bool = False, vorlage: str = ""
) -> int:
    tid = con.execute(
        "INSERT INTO lernen_thema (person, name, ziel, vorwissen, stunden, gemeinsam, vorlage)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (person, a["name"], a["ziel"], a["vorwissen"], a["stunden"], gemeinsam, vorlage),
    ).lastrowid
    con.execute("INSERT INTO lernen_weg (person, thema) VALUES (?, ?)", (person, tid))
    return tid


def pausieren(con: sqlite3.Connection, person: int, tid: int, pause: bool) -> None:
    con.execute(
        "UPDATE lernen_weg SET pause = ? WHERE person = ? AND thema = ?", (pause, person, tid)
    )


def thema_aendern(
    con: sqlite3.Connection, person: int, t: sqlite3.Row, a: dict, pause: bool, gemeinsam: bool
) -> None:
    """Nur, wer das Thema angelegt hat. Mitlernende können es für sich `pausieren`."""
    if t["person"] != person:
        raise EingabeFehler("Das Thema ändert nur, wer es angelegt hat.")
    if not gemeinsam and (andere := mitlernende(con, person, t["id"])):
        raise EingabeFehler(
            f"{andere[0]['name']} lernt hier mit. Das Thema bleibt so lange gemeinsam."
        )
    con.execute(
        "UPDATE lernen_thema SET name = ?, ziel = ?, vorwissen = ?, stunden = ?, gemeinsam = ?"
        " WHERE id = ?",
        (a["name"], a["ziel"], a["vorwissen"], a["stunden"], gemeinsam, t["id"]),
    )
    pausieren(con, person, t["id"], pause)


def mitlernen(con: sqlite3.Connection, person: int, tid: int) -> bool:
    if not any(t["id"] == tid for t in angebote(con, person)):
        return False
    con.execute("INSERT INTO lernen_weg (person, thema) VALUES (?, ?)", (person, tid))
    lernkarten.verteilen(con, tid)
    return True


def thema_entfernen(con: sqlite3.Connection, person: int, t: sqlite3.Row) -> None:
    """Lernt noch jemand das Thema, geht nur der eigene Lernstand, das Thema bleibt."""
    tid, andere = t["id"], mitlernende(con, person, t["id"])
    if not andere:
        con.execute("DELETE FROM lernen_thema WHERE id = ?", (tid,))
        return
    con.execute("DELETE FROM lernen_weg WHERE person = ? AND thema = ?", (person, tid))
    con.execute("DELETE FROM lernen_karte WHERE person = ? AND thema = ?", (person, tid))
    for tabelle, spalte, quelle in (
        ("lernen_stapel", "karte", "lernen_karte"),
        ("lernen_fortschritt", "lektion", "lernen_lektion"),
        ("lernen_stufenstand", "stufe", "lernen_stufe"),
        ("lernen_tutor", "lektion", "lernen_lektion"),
    ):
        con.execute(
            f"DELETE FROM {tabelle} WHERE person = ?"  # noqa: S608
            f" AND {spalte} IN (SELECT id FROM {quelle} WHERE thema = ?)",
            (person, tid),
        )
    if t["person"] == person:
        con.execute("UPDATE lernen_thema SET person = ? WHERE id = ?", (andere[0]["id"], tid))


# --- Pläne -------------------------------------------------------------------------------------


def plan_uebernehmen(con: sqlite3.Connection, person: int, kennung: str) -> int:
    """Legt einen mitgelieferten Startplan an, je Person nur einmal."""
    alt = con.execute(
        "SELECT t.id FROM lernen_thema t JOIN lernen_weg w ON w.thema = t.id AND w.person = ?"
        " WHERE t.vorlage = ?",
        (person, kennung),
    ).fetchone()
    if alt:
        return alt["id"]
    p = PLAENE[kennung]
    angaben = {k: p[k] for k in ("name", "ziel", "vorwissen")} | {"stunden": p.get("stunden", 2)}
    tid = thema_anlegen(con, person, angaben, vorlage=kennung)
    if "stufen" in p:
        stufen_anlegen(con, tid, p)
        return tid
    for etappe in p["etappen"]:
        for x in etappe["lektionen"]:
            lid = lektion_anlegen(con, tid, etappe["name"], x["titel"], "\n\n".join(x["inhalt"]))
            for k in x["karten"]:
                lernkarten.anlegen(con, tid, k["frage"], k["antwort"], lid)
    return tid


def stufen_anlegen(
    con: sqlite3.Connection,
    tid: int,
    plan: dict,
    gestrichen: frozenset[str] = frozenset(),
    raus: frozenset[str] = frozenset(),
) -> None:
    """`gestrichen` nennt Lektionen als „Stufe.Nummer“ ab 0, `raus` Kennungen von Quellen."""
    quellen = {}
    for q in plan["quellen"]:
        quellen[q["id"]] = con.execute(
            "INSERT INTO lernen_quelle (thema, art, titel, von, url, isbn, jahr, sprache, kosten,"
            " warum, niveau, befund, geprueft, raus)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                *(tid, q["art"], q["titel"], q["von"], q.get("url", ""), q.get("isbn", "")),
                *(q.get("jahr"), q["sprache"], q["kosten"], q["warum"], q["niveau"]),
                *(q["befund"], q["geprueft"], q["id"] in raus),
            ),
        ).lastrowid
    con.execute(
        "UPDATE lernen_thema SET test = ? WHERE id = ?",
        (json.dumps(plan["test"], ensure_ascii=False), tid),
    )
    b = plan.get("beispiel")
    for si, s in enumerate(plan["stufen"]):
        lektionen = [
            (li, x) for li, x in enumerate(s["lektionen"]) if f"{si}.{li}" not in gestrichen
        ]
        sid = con.execute(
            "INSERT INTO lernen_stufe (thema, nr, name, koennen, wochen, projekt, pruefung)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                *(tid, s["nr"], s["name"], s["koennen"], s["wochen"]),
                json.dumps(s["projekt"], ensure_ascii=False) if s["projekt"] else "",
                json.dumps(s["pruefung"], ensure_ascii=False),
            ),
        ).lastrowid
        for li, x in lektionen:
            lid = lektion_anlegen(con, tid, s["name"], x["titel"], stufe=sid)
            con.execute(
                "UPDATE lernen_lektion SET kern = ?, minuten = ? WHERE id = ?",
                (x["kern"], x["min"], lid),
            )
            for q in x["quellen"]:
                con.execute("INSERT INTO lernen_lektion_quelle VALUES (?, ?)", (lid, quellen[q]))
            if b and (b["stufe"], b["lektion"]) == (s["nr"], li):
                text = "\n\n".join(b["text"])
                karten = [(k["frage"], k["antwort"], False) for k in b["karten"]]
                lektion_fuellen(con, lid, text, b["uebung"], karten)


def test(t: sqlite3.Row) -> list[dict]:
    return json.loads(t["test"]) if t["test"] else []


def einstufen(con: sqlite3.Connection, person: int, tid: int, ab: int) -> None:
    con.execute(
        "UPDATE lernen_weg SET ab = ?, eingestuft = 1 WHERE person = ? AND thema = ?",
        (ab, person, tid),
    )


def vorschlag(fragen: list[dict], antworten: list[int | None]) -> int:
    """Die niedrigste Stufe mit einer falschen Antwort, sonst die höchste gefragte."""
    falsch = [f["stufe"] for f, a in zip(fragen, antworten, strict=False) if a != f["richtig"]]
    return min(falsch) if falsch else max((f["stufe"] for f in fragen), default=1)


# --- Lernkarte ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Station:
    art: str  # lektion, projekt, pruefung
    nr: int  # Nummer der Lektion oder der Stufe
    titel: str
    stand: str  # sitzt, wackelt, gelesen, fertig, bestanden, neu, uebersprungen
    minuten: int = 0
    lesbar: bool = True
    zuletzt: str = ""

    @property
    def erledigt(self) -> bool:
        return self.stand not in ("neu", "uebersprungen")

    @property
    def ziel(self) -> str:
        return f"/lernen/{self.art}/{self.nr}"


@dataclass(frozen=True)
class Stufe:
    name: str
    stationen: list[Station]
    id: int | None = None  # leer: Etappe ohne Projekt und Prüfung
    nr: int = 0
    koennen: str = ""
    wochen: int = 0
    uebersprungen: bool = False

    @property
    def lektionen(self) -> list[Station]:
        return [s for s in self.stationen if s.art == "lektion"]

    @property
    def gelernt(self) -> int:
        return sum(s.erledigt for s in self.lektionen)


@dataclass(frozen=True)
class Weg:
    """Ein Thema mit dem Lernstand einer Person."""

    thema: sqlite3.Row
    stufen: list[Stufe]
    stationen: list[Station] = field(init=False)

    def __post_init__(self):
        object.__setattr__(self, "stationen", [x for s in self.stufen for x in s.stationen])

    @property
    def lektionen(self) -> list[Station]:
        return [s for s in self.stationen if s.art == "lektion"]

    @property
    def gelernt(self) -> int:
        return sum(s.erledigt for s in self.lektionen)

    @property
    def dran(self) -> Station | None:
        return next((s for s in self.stationen if s.stand == "neu"), None)

    @property
    def lektion(self) -> Station | None:
        """Die nächste Lektion, auch wenn davor noch ein Projekt offen ist."""
        return next((s for s in self.lektionen if s.stand == "neu"), None)


def lesezeit(x: sqlite3.Row) -> int:
    if x["minuten"]:
        return x["minuten"]
    return min(10, round(len(x["inhalt"].split()) / 100) + 1) if x["inhalt"] else 5


def lesbar(x: sqlite3.Row) -> bool:
    """Mit Kern und Quellen geht es auch ohne ausformulierten Text."""
    return bool(x["inhalt"] or x["link"] or x["kern"])


def geschrieben(x: sqlite3.Row) -> bool:
    return bool(x["inhalt"] or x["link"])


def lektionen(con: sqlite3.Connection, person: int, tid: int) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT l.*, s.nr AS stufe_nr, f.gelernt, COALESCE(f.urteil, '') AS urteil,"
        " COALESCE(f.zuletzt, '') AS zuletzt, COALESCE(f.notiz, '') AS notiz"
        " FROM lernen_lektion l LEFT JOIN lernen_stufe s ON s.id = l.stufe"
        " LEFT JOIN lernen_fortschritt f ON f.lektion = l.id AND f.person = ?"
        " WHERE l.thema = ? ORDER BY s.nr IS NULL, s.nr, l.nr, l.id",
        (person, tid),
    ).fetchall()


def weg(con: sqlite3.Connection, person: int, t: sqlite3.Row) -> Weg:
    zeilen = lektionen(con, person, t["id"])

    def station(x: sqlite3.Row, vorbei: bool) -> Station:
        stand = (x["urteil"] or "gelesen") if x["gelernt"] else "uebersprungen" if vorbei else "neu"
        werte = (lesezeit(x), lesbar(x), x["zuletzt"])
        return Station("lektion", x["id"], x["titel"], stand, *werte)

    stufen = []
    for s in con.execute(
        "SELECT s.*, st.projekt AS fertig, st.pruefung AS bestanden FROM lernen_stufe s"
        " LEFT JOIN lernen_stufenstand st ON st.stufe = s.id AND st.person = ?"
        " WHERE s.thema = ? ORDER BY s.nr",
        (person, t["id"]),
    ).fetchall():
        vorbei = s["nr"] < t["ab"]
        offen = "uebersprungen" if vorbei else "neu"
        stationen = [station(x, vorbei) for x in zeilen if x["stufe"] == s["id"]]
        if s["projekt"]:
            titel = json.loads(s["projekt"])["titel"]
            stationen.append(Station("projekt", s["id"], titel, "fertig" if s["fertig"] else offen))
        if json.loads(s["pruefung"]):
            stand = "bestanden" if s["bestanden"] else offen
            stationen.append(Station("pruefung", s["id"], "Stufenprüfung", stand))
        werte = (s["id"], s["nr"], s["koennen"], s["wochen"], vorbei)
        stufen.append(Stufe(s["name"], stationen, *werte))
    # Themen von früher und eigene Lektionen: Etappen ohne Projekt und Prüfung
    for x in zeilen:
        if x["stufe"] is None:
            if not stufen or stufen[-1].id is not None or stufen[-1].name != x["etappe"]:
                stufen.append(Stufe(x["etappe"], []))
            stufen[-1].stationen.append(station(x, False))
    return Weg(t, stufen)


# --- Lektionen ---------------------------------------------------------------------------------


def lektion(con: sqlite3.Connection, person: int, lid: int) -> sqlite3.Row | None:
    return con.execute(
        "SELECT l.*, t.name AS thema_name, s.nr AS stufe_nr, s.name AS stufe_name, f.gelernt,"
        " COALESCE(f.urteil, '') AS urteil, COALESCE(f.notiz, '') AS notiz"
        " FROM lernen_lektion l JOIN lernen_thema t ON t.id = l.thema"
        " JOIN lernen_weg w ON w.thema = t.id AND w.person = ?"
        " LEFT JOIN lernen_stufe s ON s.id = l.stufe"
        " LEFT JOIN lernen_fortschritt f ON f.lektion = l.id AND f.person = w.person"
        " WHERE l.id = ?",
        (person, lid),
    ).fetchone()


def lektion_anlegen(
    con: sqlite3.Connection,
    tid: int,
    etappe: str,
    titel: str,
    inhalt: str = "",
    link: str = "",
    modell: bool = False,
    stufe: int | None = None,
) -> int:
    return con.execute(
        "INSERT INTO lernen_lektion (thema, nr, etappe, titel, inhalt, link, modell, stufe)"
        " SELECT ?, COALESCE(MAX(nr), 0) + 1, ?, ?, ?, ?, ?, ? FROM lernen_lektion WHERE thema = ?",
        (tid, etappe, titel, inhalt, link, modell, stufe, tid),
    ).lastrowid


def lektion_fuellen(
    con: sqlite3.Connection,
    lid: int,
    inhalt: str,
    uebung: str,
    karten: list[tuple[str, str, bool]],
) -> bool:
    """Was ein Modell geschrieben hat. Eigenes, das inzwischen dasteht, bleibt."""
    neu = con.execute(
        "UPDATE lernen_lektion SET inhalt = ?, uebung = ?, modell = 1"
        " WHERE id = ? AND inhalt = '' AND link = ''",
        (inhalt, uebung, lid),
    )
    if not neu.rowcount:
        return False
    tid = con.execute("SELECT thema FROM lernen_lektion WHERE id = ?", (lid,)).fetchone()[0]
    for frage, antwort, umkehr in karten:
        lernkarten.anlegen(con, tid, frage, antwort, lid, umkehr=umkehr)
    lernkarten.verteilen(con, tid)  # vielleicht hat sie schon jemand nur mit dem Kern gelernt
    return True


def lektion_speichern(
    con: sqlite3.Connection,
    person: int,
    tid: int,
    x: sqlite3.Row | None,
    titel: str,
    inhalt: str,
    link: str,
    uebung: str = "",
) -> int:
    titel = eingabe(titel, "Titel", TITEL_MAX)
    inhalt = eingabe(inhalt, "Text", INHALT_MAX, pflicht=False, zeilen=True)
    uebung = eingabe(uebung, "Übung", UEBUNG_MAX, pflicht=False, zeilen=True)
    if link.strip():
        try:
            link = adresse_pruefen(link)
        except EingabeFehler:
            raise EingabeFehler(
                "Link: Bitte eine Adresse wie https://seite.example/artikel eingeben."
            ) from None
    else:
        link = ""
    if not (inhalt or link or (x and x["kern"])):
        raise EingabeFehler("Bitte einen Text oder einen Link eingeben.")
    if x is None:
        alle = [y for y in lektionen(con, person, tid) if y["stufe"] is None]
        lid = lektion_anlegen(
            con, tid, alle[-1]["etappe"] if alle else "Eigene Lektionen", titel, inhalt, link
        )
    else:
        lid = x["id"]
        con.execute(
            "UPDATE lernen_lektion SET titel = ?, inhalt = ?, link = ?,"
            " modell = modell AND inhalt = ? WHERE id = ?",
            (titel, inhalt, link, inhalt, lid),
        )
    con.execute("UPDATE lernen_lektion SET uebung = ? WHERE id = ?", (uebung, lid))
    return lid


def lektion_entfernen(con: sqlite3.Connection, lid: int) -> None:
    """Fragen, die noch nie dran waren, gehen mit. Gelernte Karten bleiben."""
    con.execute(
        "DELETE FROM lernen_karte WHERE lektion = ? AND NOT EXISTS"
        " (SELECT 1 FROM lernen_stapel s WHERE s.karte = lernen_karte.id AND s.antworten > 0)",
        (lid,),
    )
    con.execute("DELETE FROM lernen_lektion WHERE id = ?", (lid,))


def notiz_speichern(con: sqlite3.Connection, person: int, lid: int, notiz: str) -> None:
    notiz = eingabe(notiz, "Notiz", NOTIZ_MAX, pflicht=False, zeilen=True)
    con.execute(
        "INSERT INTO lernen_fortschritt (person, lektion, notiz) VALUES (?, ?, ?)"
        " ON CONFLICT (person, lektion) DO UPDATE SET notiz = excluded.notiz",
        (person, lid, notiz),
    )


def lektion_fertig(
    con: sqlite3.Connection, person: int, x: sqlite3.Row, urteil: str, tag: date
) -> None:
    """Gelernt bleibt beim ersten Mal, das Urteil darf sich ändern. Danach kommen die Karten."""
    if urteil not in URTEILE:
        raise EingabeFehler("Bitte wählen, wie es sitzt.")
    if not lesbar(x):
        raise EingabeFehler("Diese Lektion ist noch nicht geschrieben.")
    con.execute(
        "INSERT INTO lernen_fortschritt (person, lektion, gelernt, urteil, zuletzt)"
        " VALUES (?1, ?2, ?3, ?4, ?3) ON CONFLICT (person, lektion) DO UPDATE SET"
        " gelernt = COALESCE(gelernt, excluded.gelernt), urteil = excluded.urteil,"
        " zuletzt = excluded.zuletzt",
        (person, x["id"], tag.isoformat(), urteil),
    )
    lernkarten.verteilen(con, x["thema"])


# --- Projekt und Prüfung -----------------------------------------------------------------------


def stufe(con: sqlite3.Connection, person: int, sid: int) -> dict | None:
    z = con.execute(
        "SELECT s.*, t.name AS thema_name, COALESCE(st.haken, '[]') AS haken,"
        " COALESCE(st.notiz, '') AS notiz, st.projekt AS fertig, st.pruefung AS bestanden"
        " FROM lernen_stufe s JOIN lernen_thema t ON t.id = s.thema"
        " JOIN lernen_weg w ON w.thema = t.id AND w.person = ?"
        " LEFT JOIN lernen_stufenstand st ON st.stufe = s.id AND st.person = w.person"
        " WHERE s.id = ?",
        (person, sid),
    ).fetchone()
    if z is None:
        return None
    return dict(z) | {
        "projekt": json.loads(z["projekt"]) if z["projekt"] else None,
        "pruefung": json.loads(z["pruefung"]),
        "haken": json.loads(z["haken"]),
    }


def _stufenstand(con: sqlite3.Connection, person: int, sid: int, **werte) -> None:
    con.execute(
        "INSERT OR IGNORE INTO lernen_stufenstand (person, stufe) VALUES (?, ?)", (person, sid)
    )
    con.execute(
        f"UPDATE lernen_stufenstand SET {', '.join(f'{k} = ?' for k in werte)}"  # noqa: S608
        " WHERE person = ? AND stufe = ?",
        (*werte.values(), person, sid),
    )


def projekt_speichern(
    con: sqlite3.Connection,
    person: int,
    s: dict,
    haken: list[str],
    notiz: str,
    was: str,
    tag: date,
) -> str:
    """`was` ist speichern, fertig oder offen. Liefert die Meldung dazu."""
    punkte = range(len(s["projekt"]["fertig_wenn"]))
    gesetzt = [i for i in punkte if str(i) in haken]
    notiz = eingabe(notiz, "Notiz", NOTIZ_MAX, pflicht=False, zeilen=True)
    if was == "offen":
        _stufenstand(con, person, s["id"], projekt=None)
        return "Das Projekt ist wieder offen."
    _stufenstand(con, person, s["id"], haken=json.dumps(gesetzt), notiz=notiz)
    if was != "fertig":
        return "Gespeichert."
    if len(gesetzt) < len(punkte):
        raise EingabeFehler("Gespeichert. Abschließen geht, sobald alle Punkte abgehakt sind.")
    _stufenstand(con, person, s["id"], projekt=tag.isoformat())
    return "Projekt abgeschlossen."


def pruefung_werten(
    con: sqlite3.Connection, person: int, s: dict, konnte: list[bool], tag: date
) -> bool:
    bestanden = len(konnte) == len(s["pruefung"]) and all(konnte)
    if bestanden:
        _stufenstand(con, person, s["id"], pruefung=tag.isoformat())
    return bestanden


# --- Quellen -----------------------------------------------------------------------------------


def quellen(con: sqlite3.Connection, tid: int, lid: int | None = None) -> list[sqlite3.Row]:
    """Zu einer Lektion ohne die aussortierten."""
    if lid is None:
        return con.execute(
            "SELECT * FROM lernen_quelle WHERE thema = ? ORDER BY raus, id", (tid,)
        ).fetchall()
    return con.execute(
        "SELECT q.* FROM lernen_quelle q JOIN lernen_lektion_quelle z ON z.quelle = q.id"
        " WHERE z.lektion = ? AND NOT q.raus ORDER BY q.id",
        (lid,),
    ).fetchall()


def quelle_setzen(con: sqlite3.Connection, tid: int, qid: int, raus: bool) -> bool:
    return bool(
        con.execute(
            "UPDATE lernen_quelle SET raus = ? WHERE id = ? AND thema = ?", (raus, qid, tid)
        ).rowcount
    )


def quellen_filtern(alle: list[sqlite3.Row], art: str, sprache: str) -> list[sqlite3.Row]:
    return [
        q
        for q in alle
        if (art not in ARTEN or q["art"] == art)
        and (sprache not in SPRACHEN or q["sprache"] == sprache)
    ]


# --- Heute -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Heute:
    wege: list[Weg]
    stapel: lernkarten.Stapel
    wackelt: list[tuple[Weg, Station]]  # Lektionen, die noch einmal dran sind
    gelesen: int

    @property
    def vorschlaege(self) -> list[tuple[Weg, Station]]:
        """Je Thema die nächste Station; wartet dort ein Projekt, dazu die nächste Lektion."""
        aus = []
        for w in self.wege:
            if not w.thema["pause"]:
                aus += [(w, s) for s in dict.fromkeys((w.dran, w.lektion)) if s]
        return aus

    @property
    def weiter(self) -> tuple[Weg, Station] | None:
        """Lesbares zuerst, sonst die erste, die noch geschrieben werden muss."""
        lesbar_ = (v for v in self.vorschlaege if v[1].lesbar)
        return next(lesbar_, self.vorschlaege[0] if self.vorschlaege else None)

    @property
    def schritt(self) -> str:
        if self.stapel.abfragen:
            return "karte"
        if self.wackelt:
            return "wackelt"
        if not self.gelesen and self.weiter:
            return "weiter"
        return "geschafft" if self.gelesen or self.stapel.wiederholt else "leer"

    @property
    def zu_tun(self) -> bool:
        return self.schritt in ("karte", "wackelt", "weiter")

    @property
    def minuten(self) -> int:
        dauer = self.stapel.offen * 0.4 + sum(s.minuten for _, s in self.wackelt)
        if not self.gelesen and self.weiter:
            dauer += self.weiter[1].minuten or 10
        return max(1, round(dauer))


def heute(con: sqlite3.Connection, person: int, tag: date) -> Heute:
    wege = [weg(con, person, t) for t in themen(con, person)]
    gelesen = con.execute(
        "SELECT COUNT(*) FROM lernen_fortschritt WHERE person = ? AND gelernt = ?",
        (person, tag.isoformat()),
    ).fetchone()[0]
    wackelt = [
        (w, s)
        for w in wege
        if not w.thema["pause"]
        for s in w.lektionen
        if s.stand == "wackelt" and s.zuletzt < tag.isoformat()
    ]
    return Heute(wege, lernkarten.heute(con, person, tag), wackelt, gelesen)


@dataclass(frozen=True)
class Woche:
    lektionen: int
    karten: int
    stufen: int


def woche(con: sqlite3.Connection, person: int, ab: date) -> Woche:
    """Was die Person in den sieben Tagen ab `ab` geschafft hat."""
    von, bis = ab.isoformat(), (ab + timedelta(days=6)).isoformat()
    return Woche(
        *(
            con.execute(sql, (person, von, bis)).fetchone()[0]
            for sql in (
                "SELECT COUNT(*) FROM lernen_fortschritt"
                " WHERE person = ? AND gelernt BETWEEN ? AND ?",
                "SELECT COUNT(*) FROM lernen_antwort"
                " WHERE person = ? AND tag BETWEEN ? AND ? AND art != 'gleich'",
                "SELECT COUNT(*) FROM lernen_stufenstand"
                " WHERE person = ? AND pruefung BETWEEN ? AND ?",
            )
        )
    )


# --- Suche und „Steht an“ ----------------------------------------------------------------------


def suchen(con: sqlite3.Connection, text: str, person: int) -> list[suche.Treffer]:
    """Eigene Themen, Lektionen, Quellen und Karten. Der Text einer Lektion zählt erst, wenn sie
    gelernt ist, eine Karte erst, wenn sie im eigenen Stapel liegt."""
    m = suche.muster(text)
    out = [
        suche.Treffer(z["name"], "Thema", f"/lernen/themen/{z['id']}", "Lernen")
        for z in con.execute(
            "SELECT t.id, t.name FROM lernen_thema t JOIN lernen_weg w ON w.thema = t.id"
            " WHERE w.person = ? AND t.name LIKE ? ESCAPE '!'",
            (person, m),
        )
    ]
    out += [
        suche.Treffer(z["titel"], z["name"], f"/lernen/lektion/{z['id']}", "Lernen")
        for z in con.execute(
            "SELECT l.id, l.titel, t.name FROM lernen_lektion l"
            " JOIN lernen_thema t ON t.id = l.thema"
            " JOIN lernen_weg w ON w.thema = t.id AND w.person = ?"
            " LEFT JOIN lernen_fortschritt f ON f.lektion = l.id AND f.person = w.person"
            " WHERE l.titel LIKE ? ESCAPE '!'"
            " OR (f.gelernt IS NOT NULL AND l.inhalt LIKE ? ESCAPE '!') ORDER BY l.id",
            (person, m, m),
        )
    ]
    out += [
        suche.Treffer(
            z["titel"], f"Quelle, {z['name']}", f"/lernen/themen/{z['thema']}/quellen", "Lernen"
        )
        for z in con.execute(
            "SELECT q.titel, q.thema, t.name FROM lernen_quelle q"
            " JOIN lernen_thema t ON t.id = q.thema JOIN lernen_weg w ON w.thema = t.id"
            " WHERE w.person = ? AND NOT q.raus"
            " AND (q.titel LIKE ? ESCAPE '!' OR q.von LIKE ? ESCAPE '!') ORDER BY q.id",
            (person, m, m),
        )
    ]
    # In Python: Die Klammern der Lückentexte stehen mitten im Satz
    klein = text.casefold()
    for k in con.execute(
        "SELECT k.id, k.frage, k.antwort, t.name FROM lernen_karte k"
        " JOIN lernen_thema t ON t.id = k.thema WHERE EXISTS (SELECT 1 FROM lernen_stapel s"
        " WHERE s.karte = k.id AND s.person = ? AND NOT s.weg) ORDER BY k.id",
        (person,),
    ):
        frage = " ".join(lernkarten.ohne_luecken(k["frage"]).split())
        if klein in frage.casefold() or klein in k["antwort"].casefold():
            kurz = frage if len(frage) <= 100 else f"{frage[:99].rstrip()}…"
            ziel = f"/lernen/karte/{k['id']}"
            out.append(suche.Treffer(kurz, f"Karte, {k['name']}", ziel, "Lernen"))
    return out


suche.PERSOENLICH["lernen"] = suchen
