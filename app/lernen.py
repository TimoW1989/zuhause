"""Lernen: Themen, Lektionen und Karten je Person, dazu die Einheit für heute.

Eine Verständnisfrage ist eine Karte ohne Fälligkeit. Sie kommt nach dem Lesen der Lektion dran
und wird mit der ersten Antwort zur Karteikarte.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from markupsafe import Markup, escape

from app import suche
from app.einstellungen import EingabeFehler, adresse_pruefen

VORWISSEN = {"neu": "Ich fange neu an", "grundlagen": "Grundlagen", "fortgeschritten": "Geübt"}
NOTEN = ("nochmal", "ging", "gewusst")
# Tage bis zur nächsten Wiederholung, je Stufe. „Nochmal“ kommt am selben Tag wieder.
ABSTAENDE = (0, 1, 3, 7, 16, 35, 90, 180)
SITZT_AB = 4  # die Antwort war auch nach einer Woche Abstand noch da
KARTEN_AM_TAG = 10
KARTEN_GRENZEN = (3, 40)

NAME_MAX, ZIEL_MAX, TITEL_MAX = 80, 200, 120
FRAGE_MAX, ANTWORT_MAX, INHALT_MAX = 300, 1000, 12000


# --- Startpläne --------------------------------------------------------------------------------


def _plaene() -> dict[str, dict]:
    ordner = Path(__file__).parent / "lernplaene"
    plaene = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in ordner.glob("*.json")}
    return dict(sorted(plaene.items(), key=lambda x: x[1]["name"], reverse=True))


PLAENE = _plaene()


# --- Text --------------------------------------------------------------------------------------

_LISTE = re.compile(r"\s*(?:[-*•]|(\d+)[.)])\s+(.*)")
_FETT = re.compile(r"\*\*(\S(?:.*?\S)?)\*\*")


def _zeile(text: str) -> Markup:
    """Erst alles entschärfen, dann nur `code` und **fett** erlauben."""
    teile = re.split(r"`([^`]+)`", text)
    return Markup("").join(
        Markup("<code>{}</code>").format(t)
        if i % 2
        else Markup(_FETT.sub(r"<strong>\1</strong>", str(escape(t))))  # noqa: S704
        for i, t in enumerate(teile)
    )


def formatiert(text: str) -> Markup:
    """Absätze, Listen, Code und fett. Alles andere bleibt sichtbarer Text, auch HTML."""
    aus: list[Markup] = []
    absatz: list[str] = []
    liste: list[str] = []
    art = ""
    code: list[str] | None = None

    def abschliessen() -> None:
        if absatz:
            aus.append(Markup("<p>{}</p>").format(_zeile(" ".join(absatz))))
        if liste:
            punkte = Markup("").join(Markup("<li>{}</li>").format(_zeile(p)) for p in liste)
            huelle = Markup("<ol>{}</ol>") if art == "ol" else Markup("<ul>{}</ul>")
            aus.append(huelle.format(punkte))
        absatz.clear()
        liste.clear()

    def code_abschliessen() -> None:
        aus.append(Markup('<pre tabindex="0"><code>{}</code></pre>').format("\n".join(code)))

    for z in text.splitlines():
        if z.strip().startswith("```"):
            if code is None:
                abschliessen()
                code = []
            else:
                code_abschliessen()
                code = None
        elif code is not None:
            code.append(z)
        elif not z.strip():
            abschliessen()
        elif z.startswith("#") and (titel := z.lstrip("#").strip()):
            abschliessen()
            aus.append(Markup("<p><strong>{}</strong></p>").format(titel))
        elif m := _LISTE.fullmatch(z):
            neu = "ol" if m[1] else "ul"
            if absatz or neu != art:
                abschliessen()
            art = neu
            liste.append(m[2])
        elif liste:
            liste[-1] += " " + z.strip()
        else:
            absatz.append(z.strip())
    if code is not None:
        code_abschliessen()
    abschliessen()
    return Markup("\n").join(aus)


def eingabe(text: str, was: str, hoechstens: int, pflicht: bool = True, zeilen=False) -> str:
    text = text.replace("\r\n", "\n").strip() if zeilen else " ".join(text.split())
    if pflicht and not text:
        raise EingabeFehler(f"{was}: Bitte ausfüllen.")
    if len(text) > hoechstens:
        raise EingabeFehler(f"{was}: Bitte höchstens {hoechstens} Zeichen.")
    return text


# --- Themen ------------------------------------------------------------------------------------


def themen(con: sqlite3.Connection, person: int) -> list[sqlite3.Row]:
    """Alle Themen der Person. Zuerst, was am längsten nicht dran war."""
    return con.execute(
        """
        SELECT t.*, COUNT(l.id) AS lektionen, COUNT(l.gelernt) AS gelernt,
               COALESCE(MAX(l.gelernt), '') AS zuletzt
        FROM lernen_thema t LEFT JOIN lernen_lektion l ON l.thema = t.id
        WHERE t.person = ? GROUP BY t.id ORDER BY t.pause, zuletzt, t.id
        """,
        (person,),
    ).fetchall()


def thema(con: sqlite3.Connection, person: int, tid: int) -> sqlite3.Row | None:
    return next((t for t in themen(con, person) if t["id"] == tid), None)


def thema_speichern(
    con: sqlite3.Connection,
    person: int,
    tid: int | None,
    name: str,
    ziel: str,
    vorwissen: str,
    pause: bool = False,
) -> int:
    name, ziel = eingabe(name, "Thema", NAME_MAX), eingabe(ziel, "Ziel", ZIEL_MAX)
    if vorwissen not in VORWISSEN:
        raise EingabeFehler("Bitte auswählen, was du schon kannst.")
    if tid is None:
        return con.execute(
            "INSERT INTO lernen_thema (person, name, ziel, vorwissen) VALUES (?, ?, ?, ?)",
            (person, name, ziel, vorwissen),
        ).lastrowid
    con.execute(
        "UPDATE lernen_thema SET name = ?, ziel = ?, vorwissen = ?, pause = ?"
        " WHERE id = ? AND person = ?",
        (name, ziel, vorwissen, pause, tid, person),
    )
    return tid


def thema_entfernen(con: sqlite3.Connection, tid: int) -> None:
    con.execute("DELETE FROM lernen_thema WHERE id = ?", (tid,))


def plan_uebernehmen(con: sqlite3.Connection, person: int, kennung: str) -> int:
    """Legt einen mitgelieferten Startplan an, je Person nur einmal."""
    alt = con.execute(
        "SELECT id FROM lernen_thema WHERE person = ? AND vorlage = ?", (person, kennung)
    ).fetchone()
    if alt:
        return alt["id"]
    p = PLAENE[kennung]
    tid = thema_speichern(con, person, None, p["name"], p["ziel"], p["vorwissen"])
    con.execute("UPDATE lernen_thema SET vorlage = ? WHERE id = ?", (kennung, tid))
    for etappe in p["etappen"]:
        for x in etappe["lektionen"]:
            lid = lektion_anlegen(con, tid, etappe["name"], x["titel"], "\n\n".join(x["inhalt"]))
            for k in x["karten"]:
                karte_anlegen(con, tid, k["frage"], k["antwort"], None, lid)
    return tid


# --- Lektionen ---------------------------------------------------------------------------------


def lektionen(con: sqlite3.Connection, tid: int) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT * FROM lernen_lektion WHERE thema = ? ORDER BY nr, id", (tid,)
    ).fetchall()


def lektion(con: sqlite3.Connection, person: int, lid: int) -> sqlite3.Row | None:
    return con.execute(
        "SELECT l.*, t.name AS thema_name FROM lernen_lektion l"
        " JOIN lernen_thema t ON t.id = l.thema WHERE l.id = ? AND t.person = ?",
        (lid, person),
    ).fetchone()


def fertig(x: sqlite3.Row) -> bool:
    """Ob es etwas zu lesen gibt; geplante Lektionen haben nur einen Titel."""
    return bool(x["inhalt"] or x["link"])


def naechste(con: sqlite3.Connection, tid: int) -> sqlite3.Row | None:
    return next((x for x in lektionen(con, tid) if not x["gelernt"]), None)


def lektion_anlegen(
    con: sqlite3.Connection,
    tid: int,
    etappe: str,
    titel: str,
    inhalt: str = "",
    link: str = "",
    modell: bool = False,
) -> int:
    return con.execute(
        "INSERT INTO lernen_lektion (thema, nr, etappe, titel, inhalt, link, modell)"
        " SELECT ?, COALESCE(MAX(nr), 0) + 1, ?, ?, ?, ?, ? FROM lernen_lektion WHERE thema = ?",
        (tid, etappe, titel, inhalt, link, modell, tid),
    ).lastrowid


def lektion_speichern(
    con: sqlite3.Connection, tid: int, lid: int | None, titel: str, inhalt: str, link: str
) -> int:
    titel = eingabe(titel, "Titel", TITEL_MAX)
    inhalt = eingabe(inhalt, "Text", INHALT_MAX, pflicht=False, zeilen=True)
    link = adresse_pruefen(link) if link.strip() else ""
    if not inhalt and not link:
        raise EingabeFehler("Bitte einen Text oder einen Link eingeben.")
    if lid is None:
        alle = lektionen(con, tid)
        etappe = alle[-1]["etappe"] if alle else "Eigene Lektionen"
        return lektion_anlegen(con, tid, etappe, titel, inhalt, link)
    con.execute(
        "UPDATE lernen_lektion SET titel = ?, inhalt = ?, link = ?,"
        " modell = modell AND inhalt = ? WHERE id = ?",
        (titel, inhalt, link, inhalt, lid),
    )
    return lid


def lektion_entfernen(con: sqlite3.Connection, lid: int) -> None:
    """Fragen, die noch nie dran waren, gehen mit. Gelernte Karten bleiben."""
    con.execute("DELETE FROM lernen_karte WHERE lektion = ? AND faellig IS NULL", (lid,))
    con.execute("DELETE FROM lernen_lektion WHERE id = ?", (lid,))


def gelesen(con: sqlite3.Connection, lid: int, tag: date) -> bool:
    """`True` nur beim ersten Mal."""
    return bool(
        con.execute(
            "UPDATE lernen_lektion SET gelernt = ? WHERE id = ? AND gelernt IS NULL"
            " AND (inhalt != '' OR link != '')",
            (tag.isoformat(), lid),
        ).rowcount
    )


# --- Karten ------------------------------------------------------------------------------------


def karte(con: sqlite3.Connection, person: int, kid: int) -> sqlite3.Row | None:
    return con.execute(
        "SELECT k.*, t.name AS thema_name FROM lernen_karte k"
        " JOIN lernen_thema t ON t.id = k.thema WHERE k.id = ? AND t.person = ?",
        (kid, person),
    ).fetchone()


def karten(con: sqlite3.Connection, tid: int) -> list[sqlite3.Row]:
    """Alle Karten, die schon im Umlauf sind, Wackelndes zuerst."""
    return con.execute(
        f"SELECT *, {_STAND} AS stand FROM lernen_karte WHERE thema = ? AND faellig IS NOT NULL"  # noqa: S608
        " ORDER BY stand = 'wackelt' DESC, stufe, id",
        (tid,),
    ).fetchall()


def karte_anlegen(
    con: sqlite3.Connection,
    tid: int,
    frage: str,
    antwort: str,
    tag: date | None,
    lid: int | None = None,
) -> int:
    """Ohne `tag` ist es eine Frage zur Lektion `lid`."""
    frage = eingabe(frage, "Frage", FRAGE_MAX)
    antwort = eingabe(antwort, "Antwort", ANTWORT_MAX, zeilen=True)
    return con.execute(
        "INSERT INTO lernen_karte (thema, lektion, frage, antwort, faellig) VALUES (?, ?, ?, ?, ?)",
        (tid, lid, frage, antwort, tag.isoformat() if tag else None),
    ).lastrowid


def karte_aendern(con: sqlite3.Connection, kid: int, frage: str, antwort: str) -> None:
    frage = eingabe(frage, "Frage", FRAGE_MAX)
    antwort = eingabe(antwort, "Antwort", ANTWORT_MAX, zeilen=True)
    con.execute(
        "UPDATE lernen_karte SET frage = ?, antwort = ? WHERE id = ?", (frage, antwort, kid)
    )


def karte_entfernen(con: sqlite3.Connection, kid: int) -> None:
    con.execute("DELETE FROM lernen_karte WHERE id = ?", (kid,))


def neue_stufe(stufe: int, note: str) -> int:
    if note == "nochmal":
        return 0
    if note == "ging":
        return max(1, stufe - 1)
    return min(stufe + 1, len(ABSTAENDE) - 1)


def bewerten(con: sqlite3.Connection, person: int, k: sqlite3.Row, note: str, jetzt: datetime):
    """Zählt nur, wenn die Karte dran ist: Ein zweiter Tipp auf dieselbe Karte ändert nichts."""
    if note not in NOTEN:
        raise EingabeFehler("Diese Bewertung gibt es nicht.")
    tag = jetzt.date()
    if k["faellig"] is None:
        gelernt = con.execute(
            "SELECT gelernt FROM lernen_lektion WHERE id = ?", (k["lektion"],)
        ).fetchone()
        if not gelernt or not gelernt["gelernt"]:
            return
    elif k["faellig"] > tag.isoformat():
        return
    else:
        con.execute(
            "INSERT INTO lernen_tag VALUES (?, ?, 1)"
            " ON CONFLICT (person, tag) DO UPDATE SET wiederholt = wiederholt + 1",
            (person, tag.isoformat()),
        )
    stufe = neue_stufe(k["stufe"], note)
    faellig = tag + timedelta(days=ABSTAENDE[stufe])
    con.execute(
        "UPDATE lernen_karte SET stufe = ?, note = ?, faellig = ?, zuletzt = ? WHERE id = ?",
        (stufe, note, faellig.isoformat(), jetzt.isoformat(timespec="microseconds"), k["id"]),
    )


_STAND = f"""CASE WHEN note = '' THEN 'neu'
    WHEN note != 'gewusst' THEN 'wackelt'
    WHEN stufe >= {SITZT_AB} THEN 'sitzt' ELSE 'aufbau' END"""


def bestand(con: sqlite3.Connection, person: int, tid: int | None = None) -> dict[str, int]:
    zahlen = dict.fromkeys(("sitzt", "aufbau", "wackelt", "neu"), 0)
    zeilen = con.execute(
        f"SELECT {_STAND} AS stand, COUNT(*) AS n FROM lernen_karte"  # noqa: S608
        " WHERE faellig IS NOT NULL AND thema IN"
        " (SELECT id FROM lernen_thema WHERE person = ? AND (? IS NULL OR id = ?)) GROUP BY stand",
        (person, tid, tid),
    )
    return zahlen | {z["stand"]: z["n"] for z in zeilen}


# --- Einstellungen je Person -------------------------------------------------------------------


@dataclass(frozen=True)
class Wahl:
    karten: int = KARTEN_AM_TAG
    startseite: bool = True


def wahl(con: sqlite3.Connection, person: int) -> Wahl:
    z = con.execute("SELECT * FROM lernen_person WHERE person = ?", (person,)).fetchone()
    return Wahl(z["karten"], bool(z["startseite"])) if z else Wahl()


def wahl_setzen(con: sqlite3.Connection, person: int, w: Wahl) -> None:
    con.execute(
        "INSERT OR REPLACE INTO lernen_person VALUES (?, ?, ?)", (person, w.karten, w.startseite)
    )


# --- Heute -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Heute:
    themen: list[sqlite3.Row]
    frage: sqlite3.Row | None  # Verständnisfrage zu einer gelesenen Lektion
    fragen: int
    karte: sqlite3.Row | None
    offen: int  # so viele Karten sind heute noch dran
    wiederholt: int
    warten: int  # fällig, aber über der Obergrenze für heute
    vorschlaege: list[tuple[sqlite3.Row, sqlite3.Row]]  # (Thema, nächste Lektion)
    gelesen: int
    bestand: dict[str, int]

    @property
    def lektion(self) -> tuple[sqlite3.Row, sqlite3.Row] | None:
        """Lesbares zuerst, sonst die erste, die noch geschrieben werden muss."""
        lesbar = (v for v in self.vorschlaege if fertig(v[1]))
        return next(lesbar, self.vorschlaege[0] if self.vorschlaege else None)

    @property
    def schritt(self) -> str:
        if self.frage:
            return "frage"
        if self.karte:
            return "karte"
        if not self.gelesen and self.lektion:
            return "lektion"
        return "geschafft" if self.gelesen or self.wiederholt else "leer"

    @property
    def minuten(self) -> int:
        dauer = (self.offen + self.fragen) * 0.4
        if not self.gelesen and self.lektion:
            dauer += lesezeit(self.lektion[1])
        return max(1, round(dauer))


def lesezeit(x: sqlite3.Row) -> int:
    """Minuten zum Lesen, dazu eine für die Fragen."""
    return min(10, round(len(x["inhalt"].split()) / 100) + 1) if x["inhalt"] else 5


def heute(con: sqlite3.Connection, person: int, tag: date) -> Heute:
    alle = themen(con, person)
    fragen = con.execute(
        """
        SELECT k.*, t.name AS thema_name FROM lernen_karte k
        JOIN lernen_thema t ON t.id = k.thema JOIN lernen_lektion l ON l.id = k.lektion
        WHERE t.person = ? AND NOT t.pause AND k.faellig IS NULL AND l.gelernt IS NOT NULL
        ORDER BY l.gelernt, l.id, k.id
        """,
        (person,),
    ).fetchall()
    # Unsicheres zuerst. Was heute schon dran war, kommt ans Ende.
    faellig = con.execute(
        """
        SELECT k.*, t.name AS thema_name FROM lernen_karte k JOIN lernen_thema t ON t.id = k.thema
        WHERE t.person = ? AND NOT t.pause AND k.faellig <= ?
        ORDER BY CASE WHEN k.zuletzt >= ? THEN k.zuletzt ELSE '' END, k.stufe, k.faellig, k.id
        """,
        (person, tag.isoformat(), tag.isoformat()),
    ).fetchall()
    z = con.execute(
        "SELECT wiederholt FROM lernen_tag WHERE person = ? AND tag = ?", (person, tag.isoformat())
    ).fetchone()
    wiederholt = z["wiederholt"] if z else 0
    offen = min(len(faellig), max(0, wahl(con, person).karten - wiederholt))
    gelesen_heute = con.execute(
        "SELECT COUNT(*) FROM lernen_lektion l JOIN lernen_thema t ON t.id = l.thema"
        " WHERE t.person = ? AND l.gelernt = ?",
        (person, tag.isoformat()),
    ).fetchone()[0]
    return Heute(
        themen=alle,
        frage=fragen[0] if fragen else None,
        fragen=len(fragen),
        karte=faellig[0] if offen else None,
        offen=offen,
        wiederholt=wiederholt,
        warten=len(faellig) - offen,
        vorschlaege=[(t, x) for t in alle if not t["pause"] and (x := naechste(con, t["id"]))],
        gelesen=gelesen_heute,
        bestand=bestand(con, person),
    )


def suchen(con: sqlite3.Connection, text: str, person: int) -> list[suche.Treffer]:
    """Eigene Themen und gelesene Lektionen. Ungelesenes nimmt sonst etwas vorweg."""
    m = suche.muster(text)
    themen_ = con.execute(
        "SELECT id, name FROM lernen_thema WHERE person = ? AND name LIKE ? ESCAPE '!'", (person, m)
    )
    out = [
        suche.Treffer(z["name"], "Thema", f"/lernen/themen/{z['id']}", "Lernen") for z in themen_
    ]
    lektionen_ = con.execute(
        "SELECT l.id, l.titel, t.name FROM lernen_lektion l JOIN lernen_thema t ON t.id = l.thema"
        " WHERE t.person = ? AND l.gelernt IS NOT NULL"
        " AND (l.titel LIKE ? ESCAPE '!' OR l.inhalt LIKE ? ESCAPE '!') ORDER BY l.id",
        (person, m, m),
    )
    return out + [
        suche.Treffer(z["titel"], z["name"], f"/lernen/lektion/{z['id']}", "Lernen")
        for z in lektionen_
    ]


suche.PERSOENLICH["lernen"] = suchen
