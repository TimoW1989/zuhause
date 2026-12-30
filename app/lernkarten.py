"""Karteikarten nach dem Vorbild von Anki, der Zeitplan kommt von FSRS (Paket `fsrs`).

Eine Karte gehört zu einem Thema oder einer Person. Jede Person hat zu jeder Karte eigene Abfragen
im Stapel: eine vorwärts, bei Umkehrkarten eine zweite, bei Lückentext eine je Lücke. In den Stapel
kommen die Karten einer Lektion erst, wenn die Person die Lektion gelernt hat.

FSRS rechnet mit zwei Zahlen je Abfrage: wie stabil sie sitzt (Tage, nach denen man sie noch mit
90 % Wahrscheinlichkeit weiß) und wie schwer sie ist. Gerechnet wird in ganzen Tagen.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

import fsrs
from markupsafe import Markup

from app import einstellungen
from app.einstellungen import EingabeFehler
from app.lerntext import eingabe

NOTEN = {1: "Nochmal", 2: "Schwer", 3: "Gut", 4: "Leicht"}
PATZER_MAX = 8
SITZT_AB = 14  # Tage Stabilität
ABSTAND_MAX = 3650
FRAGE_MAX, ANTWORT_MAX = 500, 2000
KARTEN, KARTEN_GRENZEN = 30, (0, 500)  # Wiederholungen am Tag
NEU, NEU_GRENZEN = 10, (0, 100)
RUECKSTAND_AB = 2  # Tagesmengen; ist mehr fällig, bleiben neue Karten von selbst weg
BEHALTEN, BEHALTEN_GRENZEN = 90, (80, 95)  # Prozent
TAGE_VORAUS = 7
TAGE_ZURUECK = 30


# --- Wahl je Person ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Wahl:
    karten: int = KARTEN
    startseite: bool = True
    neu: int = NEU
    behalten: int = BEHALTEN


def wahl(con: sqlite3.Connection, person: int) -> Wahl:
    z = con.execute("SELECT * FROM lernen_person WHERE person = ?", (person,)).fetchone()
    return Wahl(z["karten"], bool(z["startseite"]), z["neu"], z["behalten"]) if z else Wahl()


def wahl_setzen(con: sqlite3.Connection, person: int, w: Wahl) -> None:
    con.execute(
        "INSERT OR REPLACE INTO lernen_person (person, karten, startseite, neu, behalten)"
        " VALUES (?, ?, ?, ?, ?)",
        (person, w.karten, w.startseite, w.neu, w.behalten),
    )


# --- Lückentext --------------------------------------------------------------------------------

_LUECKE = re.compile(r"\{\{c(\d{1,2})::((?:(?!\}\}).)+?)(?:::(.*?))?\}\}", re.DOTALL)


def teile(frage: str, umkehr: bool) -> list[int]:
    """Welche Abfragen eine Karte hat: 0 vorwärts, -1 umgekehrt, sonst die Nummern der Lücken."""
    if nummern := sorted({int(m[1]) for m in _LUECKE.finditer(frage)} - {0}):
        return nummern
    return [0, -1] if umkehr else [0]


def ist_luecke(frage: str) -> bool:
    return teile(frage, False) != [0]


def luecken(frage: str, teil: int, offen: bool) -> Markup:
    """Die gefragte Lücke ist zu oder hervorgehoben, die übrigen stehen als Text da."""
    aus, stelle = Markup(""), 0
    for m in _LUECKE.finditer(frage):
        aus += frage[stelle : m.start()]
        if int(m[1]) != teil:
            aus += m[2]
        elif offen:
            aus += Markup("<strong>{}</strong>").format(m[2])
        else:
            aus += Markup('<span class="luecke">[{}]</span>').format(m[3] or "…")
        stelle = m.end()
    return aus + frage[stelle:]


def ohne_luecken(frage: str) -> str:
    return _LUECKE.sub(lambda m: m[2], frage)


def vorderseite(z: sqlite3.Row) -> Markup:
    if z["teil"] > 0:
        return luecken(z["frage"], z["teil"], False)
    return Markup("{}").format(z["antwort"] if z["teil"] < 0 else z["frage"])


def rueckseite(z: sqlite3.Row) -> Markup:
    if z["teil"] > 0:
        text = luecken(z["frage"], z["teil"], True)
        return text + Markup("\n\n{}").format(z["antwort"]) if z["antwort"] else text
    return Markup("{}").format(z["frage"] if z["teil"] < 0 else z["antwort"])


def pruefen(frage: str, antwort: str) -> tuple[str, str]:
    frage = eingabe(frage, "Frage", FRAGE_MAX, zeilen=True)
    if "{{c" in frage and not ist_luecke(frage):
        raise EingabeFehler("Frage: Lücken schreibst du so: {{c1::Wort}}.")
    pflicht = not ist_luecke(frage)
    return frage, eingabe(antwort, "Antwort", ANTWORT_MAX, pflicht, zeilen=True)


# --- Karten ------------------------------------------------------------------------------------


def anlegen(
    con: sqlite3.Connection,
    tid: int,
    frage: str,
    antwort: str,
    lid: int | None = None,
    person: int | None = None,
    umkehr: bool = False,
) -> int:
    """Mit `person` ist es eine eigene Karte, ohne gehört sie zum Thema. Danach `verteilen`."""
    frage, antwort = pruefen(frage, antwort)
    return con.execute(
        "INSERT INTO lernen_karte (thema, lektion, frage, antwort, umkehr, person)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (tid, lid, frage, antwort, umkehr and not ist_luecke(frage), person),
    ).lastrowid


def aendern(con: sqlite3.Connection, kid: int, frage: str, antwort: str, umkehr: bool) -> None:
    frage, antwort = pruefen(frage, antwort)
    con.execute(
        "UPDATE lernen_karte SET frage = ?, antwort = ?, umkehr = ? WHERE id = ?",
        (frage, antwort, umkehr and not ist_luecke(frage), kid),
    )
    verteilen(con, con.execute("SELECT thema FROM lernen_karte WHERE id = ?", (kid,)).fetchone()[0])


def verteilen(con: sqlite3.Connection, tid: int) -> None:
    """Legt fehlende Abfragen an und räumt weg, was es nach einer Änderung nicht mehr gibt."""
    personen = [z[0] for z in con.execute("SELECT person FROM lernen_weg WHERE thema = ?", (tid,))]
    for k in con.execute("SELECT * FROM lernen_karte WHERE thema = ?", (tid,)).fetchall():
        soll = teile(k["frage"], k["umkehr"])
        for pid in personen if k["person"] is None else [k["person"]]:
            ist = {
                z["teil"]: z
                for z in con.execute(
                    "SELECT * FROM lernen_stapel WHERE karte = ? AND person = ?", (k["id"], pid)
                )
            }
            for teil in set(ist) - set(soll):
                con.execute("DELETE FROM lernen_stapel WHERE id = ?", (ist[teil]["id"],))
            if k["lektion"] is not None and not ist and not _gelernt(con, pid, k["lektion"]):
                continue
            weg = any(z["weg"] for z in ist.values())
            for teil in soll:
                if teil not in ist:
                    con.execute(
                        "INSERT INTO lernen_stapel (person, karte, teil, weg) VALUES (?, ?, ?, ?)",
                        (pid, k["id"], teil, weg),
                    )


def _gelernt(con: sqlite3.Connection, person: int, lid: int) -> bool:
    return bool(
        con.execute(
            "SELECT 1 FROM lernen_fortschritt"
            " WHERE person = ? AND lektion = ? AND gelernt IS NOT NULL",
            (person, lid),
        ).fetchone()
    )


def karte(con: sqlite3.Connection, person: int, kid: int) -> sqlite3.Row | None:
    """Nur Karten aus Themen, die diese Person lernt, und keine eigenen Karten anderer."""
    return con.execute(
        "SELECT k.*, t.name AS thema_name FROM lernen_karte k"
        " JOIN lernen_thema t ON t.id = k.thema"
        " JOIN lernen_weg w ON w.thema = t.id AND w.person = ?"
        " WHERE k.id = ? AND (k.person IS NULL OR k.person = ?)",
        (person, kid, person),
    ).fetchone()


def zur_lektion(con: sqlite3.Connection, person: int, lid: int) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT * FROM lernen_karte k WHERE lektion = ? AND (person IS NULL OR person = ?)"
        " AND NOT EXISTS (SELECT 1 FROM lernen_stapel s"
        "  WHERE s.karte = k.id AND s.person = ? AND s.weg) ORDER BY id",
        (lid, person, person),
    ).fetchall()


def streichen(con: sqlite3.Connection, person: int, k: sqlite3.Row) -> None:
    """Lernt noch jemand das Thema, verschwindet eine gemeinsame Karte nur für diese Person."""
    andere = con.execute(
        "SELECT 1 FROM lernen_weg WHERE thema = ? AND person != ?", (k["thema"], person)
    ).fetchone()
    if k["person"] is None and andere:
        for teil in teile(k["frage"], k["umkehr"]):
            con.execute(
                "INSERT INTO lernen_stapel (person, karte, teil, weg) VALUES (?, ?, ?, 1)"
                " ON CONFLICT (person, karte, teil) DO UPDATE SET weg = 1",
                (person, k["id"], teil),
            )
    else:
        con.execute("DELETE FROM lernen_karte WHERE id = ?", (k["id"],))


# --- Zeitplan ----------------------------------------------------------------------------------


def _mittag(tag: date) -> datetime:
    return datetime.combine(tag, time(12), UTC)


def _planer(behalten: int) -> fsrs.Scheduler:
    """Ohne Lernschritte in Minuten: „Nochmal“ kommt am selben Tag am Ende des Stapels wieder."""
    return fsrs.Scheduler(
        desired_retention=behalten / 100,
        learning_steps=(),
        relearning_steps=(),
        maximum_interval=ABSTAND_MAX,
        enable_fuzzing=False,
    )


@dataclass(frozen=True)
class Termin:
    tage: int  # 0: heute noch einmal
    stabil: float
    schwer: float

    @property
    def text(self) -> str:
        """Kurz genug für einen Knopf."""
        if self.tage < 2:
            return "morgen" if self.tage else "heute"
        if self.tage < 31:
            return f"{self.tage} Tage"
        if self.tage < 365:
            monate = round(self.tage / 30.4)
            return f"{monate} {'Monat' if monate == 1 else 'Monate'}"
        jahre = f"{self.tage / 365:.1f}".removesuffix(".0").replace(".", ",")
        return f"{jahre} {'Jahr' if jahre == '1' else 'Jahre'}"


def termine(z, tag: date, behalten: int) -> dict[int, Termin]:
    """Was jede der vier Antworten heute bewirkt. Knopf und Bewertung rechnen beide hiermit."""
    planer, neu = _planer(behalten), z["stabil"] is None
    aus: dict[int, Termin] = {}
    for note in NOTEN:
        k = fsrs.Card(card_id=1)
        if not neu:
            zuletzt = min(date.fromisoformat(z["zuletzt"][:10]), tag)
            k = fsrs.Card(
                card_id=1,
                state=fsrs.State.Review,
                stability=z["stabil"],
                difficulty=z["schwer"],
                due=_mittag(zuletzt),
                last_review=_mittag(zuletzt),
            )
        k, _ = planer.review_card(k, fsrs.Rating(note), _mittag(tag))
        tage = 0 if note == 1 else max(1, (k.due.date() - tag).days)
        if note > 2:  # besser gewusst kommt nie früher wieder, „Leicht“ immer später als „Gut“
            tage = max(tage, aus[note - 1].tage + (note == 4))
        aus[note] = Termin(tage, k.stability, k.difficulty)
    return aus


_FELDER = ("stabil", "schwer", "faellig", "zuletzt", "antworten", "patzer", "note", "aus")


def bewerten(
    con: sqlite3.Connection, person: int, sid: int, note: int, gesehen: int, jetzt: datetime
) -> str:
    """Zählt nur, was die Person gesehen hat: Ein zweiter Tipp ändert nichts.

    Liefert „ausgesetzt“, wenn die Karte nach zu vielen Patzern aus dem Stapel fällt.
    """
    if note not in NOTEN:
        raise EingabeFehler("Diese Bewertung gibt es nicht.")
    tag = jetzt.date()
    z = abfrage(con, person, sid)
    if z is None or z["antworten"] != gesehen or not _dran(z, tag):
        return ""
    t = termine(z, tag, wahl(con, person).behalten)[note]
    abstand = (tag - date.fromisoformat(z["zuletzt"][:10])).days if z["zuletzt"] else 0
    art = "neu" if z["stabil"] is None else "wieder" if abstand > 0 else "gleich"
    patzer = z["patzer"] + (note == 1 and art == "wieder")
    aus = patzer >= PATZER_MAX and patzer > z["patzer"]
    con.execute(
        "INSERT INTO lernen_antwort (person, stapel, karte, tag, zeit, note, art, abstand, vorher)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            *(person, sid, z["karte"], tag.isoformat(), jetzt.isoformat(timespec="seconds")),
            *(note, art, max(0, abstand), json.dumps({f: z[f] for f in _FELDER})),
        ),
    )
    con.execute(
        "UPDATE lernen_stapel SET stabil = ?, schwer = ?, faellig = ?, zuletzt = ?,"
        " antworten = antworten + 1, patzer = ?, note = ?, aus = ? WHERE id = ?",
        (
            *(t.stabil, t.schwer, (tag + timedelta(days=t.tage)).isoformat()),
            *(jetzt.isoformat(timespec="microseconds"), patzer, note, aus, sid),
        ),
    )
    return "ausgesetzt" if aus else ""


def letzte_antwort(con: sqlite3.Connection, person: int, tag: date) -> sqlite3.Row | None:
    """Zurücknehmen geht am selben Tag, und nur solange es die Abfrage noch gibt."""
    z = con.execute(
        "SELECT * FROM lernen_antwort WHERE person = ? ORDER BY id DESC LIMIT 1", (person,)
    ).fetchone()
    return z if z and z["tag"] == tag.isoformat() and z["stapel"] is not None else None


def zuruecknehmen(con: sqlite3.Connection, person: int, tag: date, aid: int) -> int | None:
    """Nimmt die Antwort `aid` zurück, wenn sie noch die letzte ist. Liefert die Abfrage."""
    z = letzte_antwort(con, person, tag)
    if z is None or z["id"] != aid:
        return None
    vorher = json.loads(z["vorher"])
    con.execute(
        f"UPDATE lernen_stapel SET {', '.join(f'{f} = ?' for f in _FELDER)}"  # noqa: S608
        " WHERE id = ?",
        (*(vorher[f] for f in _FELDER), z["stapel"]),
    )
    con.execute("DELETE FROM lernen_antwort WHERE id = ?", (aid,))
    return z["stapel"]


# --- Stapel ------------------------------------------------------------------------------------

_ABFRAGE = """
    SELECT s.*, k.thema, k.lektion, k.frage, k.antwort, k.umkehr, k.person AS eigen,
        t.name AS thema_name, w.pause
    FROM lernen_stapel s JOIN lernen_karte k ON k.id = s.karte
    JOIN lernen_thema t ON t.id = k.thema
    JOIN lernen_weg w ON w.thema = t.id AND w.person = s.person
    WHERE s.person = ? AND NOT s.weg"""


def abfrage(con: sqlite3.Connection, person: int, sid: int) -> sqlite3.Row | None:
    return con.execute(f"{_ABFRAGE} AND s.id = ?", (person, sid)).fetchone()


def abfragen(
    con: sqlite3.Connection, person: int, tid: int | None = None, kid: int | None = None
) -> list[sqlite3.Row]:
    return con.execute(
        f"{_ABFRAGE} AND (? IS NULL OR k.thema = ?) AND (? IS NULL OR k.id = ?)"
        " ORDER BY t.name, k.id, s.teil = -1, s.teil",
        (person, tid, tid, kid, kid),
    ).fetchall()


def _dran(z: sqlite3.Row, tag: date) -> bool:
    if z["aus"] or z["pause"] or z["ruht_bis"] > tag.isoformat():
        return False
    return z["stabil"] is None or z["faellig"] <= tag.isoformat()


def stand(z: sqlite3.Row) -> str:
    if z["aus"]:
        return "ausgesetzt"
    if z["stabil"] is None:
        return "neu"
    if z["note"] == 1:
        return "wackelt"
    return "sitzt" if z["stabil"] >= SITZT_AB else "aufbau"


@dataclass(frozen=True)
class Stapel:
    """Was heute noch kommt, der Reihe nach: Wiederholungen, Neues, dann nochmal von heute."""

    abfragen: list[sqlite3.Row]
    wiederholt: int  # heute beantwortet, jede Karte einmal gezählt
    warten: int  # fällig, aber über der Grenze für heute
    neu_warten: int
    rueckstand: int = 0  # so viele sind fällig; über 0 bleiben neue Karten von selbst weg

    @property
    def offen(self) -> int:
        return len(self.abfragen)


def heute(con: sqlite3.Connection, person: int, tag: date) -> Stapel:
    w, t = wahl(con, person), tag.isoformat()
    zahlen = dict(
        con.execute(
            "SELECT art, COUNT(*) FROM lernen_antwort WHERE person = ? AND tag = ? GROUP BY art",
            (person, t),
        ).fetchall()
    )
    beantwortet = {
        z[0]
        for z in con.execute(
            "SELECT DISTINCT karte FROM lernen_antwort WHERE person = ? AND tag = ?", (person, t)
        )
    }
    dran = [z for z in abfragen(con, person) if _dran(z, tag)]
    gleich = sorted((z for z in dran if z["zuletzt"][:10] == t), key=lambda z: z["zuletzt"])
    rest = [z for z in dran if z["zuletzt"][:10] != t]
    # Unsicheres zuerst: Bleibt etwas liegen, dann das, was am festesten sitzt
    wieder = sorted((z for z in rest if z["stabil"] is not None), key=lambda z: z["stabil"])
    neu = [z for z in rest if z["stabil"] is None]
    schon = beantwortet | {z["karte"] for z in gleich}
    # Heute schon Beantwortetes zählt mit, sonst kämen mitten in der Runde wieder neue dazu
    faellig = zahlen.get("wieder", 0) + len({z["karte"] for z in wieder} - schon)
    trotzdem = einstellungen.lesen(con, f"lernen_neue_{person}") == t
    if not (neu and w.neu and w.karten) or trotzdem or faellig <= RUECKSTAND_AB * w.karten:
        faellig = 0

    def nehmen(liste: list[sqlite3.Row], platz: int) -> tuple[list[sqlite3.Row], int]:
        """Zwei Abfragen derselben Karte nie am selben Tag: Eine verriete die andere."""
        aus, zu_viel = [], 0
        for z in liste:
            if z["karte"] in schon:
                continue
            if len(aus) >= platz:
                zu_viel += 1
                continue
            schon.add(z["karte"])
            aus.append(z)
        return aus, zu_viel

    a, warten = nehmen(wieder, w.karten - zahlen.get("wieder", 0))
    b, neu_warten = ([], 0) if faellig else nehmen(neu, w.neu - zahlen.get("neu", 0))
    geschafft = zahlen.get("wieder", 0) + zahlen.get("neu", 0)
    return Stapel(a + b + gleich, geschafft, warten, neu_warten, faellig)


def neue_trotzdem(con: sqlite3.Connection, person: int, tag: date) -> None:
    einstellungen.setzen(con, f"lernen_neue_{person}", tag.isoformat())


def bestand(con: sqlite3.Connection, person: int, tid: int | None = None) -> dict[str, int]:
    zahlen = dict.fromkeys(("sitzt", "aufbau", "wackelt", "neu", "ausgesetzt"), 0)
    for z in abfragen(con, person, tid):
        zahlen[stand(z)] += 1
    return zahlen


# --- Eingriffe ---------------------------------------------------------------------------------


def eingreifen(con: sqlite3.Connection, person: int, sid: int, was: str, tag: date) -> str:
    """Zurückstellen, aussetzen, markieren. Liefert die Meldung dazu."""
    satz = {
        "morgen": ("ruht_bis = ?", "Die Karte kommt morgen wieder."),
        "aussetzen": ("aus = 1", "Die Karte ist ausgesetzt. Du findest sie unter „Alle Karten“."),
        "wieder": ("aus = 0, patzer = 0, ruht_bis = ''", "Die Karte ist wieder im Stapel."),
        "markieren": ("markiert = 1 - markiert", ""),
    }.get(was)
    if satz is None:
        raise EingabeFehler("Das gibt es nicht.")
    werte = ((tag + timedelta(days=1)).isoformat(),) if was == "morgen" else ()
    con.execute(f"UPDATE lernen_stapel SET {satz[0]} WHERE id = ?", (*werte, sid))  # noqa: S608
    return satz[1]


# --- Überblick ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Ueberblick:
    tage: list[tuple[date, int]]  # Wiederholungen, die an diesem Tag fällig werden
    gewusst: int
    gefragt: int

    @property
    def quote(self) -> int | None:
        return round(100 * self.gewusst / self.gefragt) if self.gefragt else None


def ueberblick(con: sqlite3.Connection, person: int, tag: date) -> Ueberblick:
    """Behalten zählt nur nach mindestens einem Tag Abstand, sonst misst es das Kurzzeitwissen."""
    tage = [tag + timedelta(days=i) for i in range(TAGE_VORAUS)]
    zahlen = dict.fromkeys(tage, 0)
    for z in abfragen(con, person):
        if z["aus"] or z["pause"] or z["stabil"] is None:
            continue
        wann = max(z["faellig"], z["ruht_bis"], tag.isoformat())
        if wann <= tage[-1].isoformat():
            zahlen[date.fromisoformat(wann)] += 1
    z = con.execute(
        "SELECT COUNT(*) AS gefragt, COALESCE(SUM(note > 1), 0) AS gewusst FROM lernen_antwort"
        " WHERE person = ? AND art = 'wieder' AND tag > ?",
        (person, (tag - timedelta(days=TAGE_ZURUECK)).isoformat()),
    ).fetchone()
    return Ueberblick(list(zahlen.items()), z["gewusst"], z["gefragt"])
