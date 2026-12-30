"""Haushalt: Aufgaben mit Rhythmus, Geräte, Verlauf und Vorschläge für den Anfang.

Jede Aufgabe hat höchstens einen offenen Termin (`faellig`). „Ab Termin“ rechnet vom `anker` aus,
dem eingetragenen Datum: Verschieben ändert deshalb nur dieses eine Mal, nicht den Rhythmus.
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta

from app import anstehend, einstellungen, personen, suche
from app.config import TZ
from app.einstellungen import EingabeFehler
from app.routes.start import MONATE, WOCHENTAGE

# Art → Name, Symbol, zählt ab dem Termin, Tage vorher melden
ARTEN = {
    "erinnerung": ("Erinnerung", "glocke", True, 0),
    "putzen": ("Putzen", "besen", False, 0),
    "wartung": ("Wartung", "werkzeug", False, 0),
    "auto": ("Auto", "auto", True, 30),
}
# Einheit → Tage, „jede Woche“, Mehrzahl
EINHEITEN = {
    "tage": (1, "jeden Tag", "Tage"),
    "wochen": (7, "jede Woche", "Wochen"),
    "monate": (30, "jeden Monat", "Monate"),
    "jahre": (365, "jedes Jahr", "Jahre"),
}
VORLAUF = {
    0: "am selben Tag",
    1: "einen Tag vorher",
    3: "3 Tage vorher",
    7: "eine Woche vorher",
    14: "2 Wochen vorher",
    30: "30 Tage vorher",
}
GERAETE = {"geraet": ("Gerät", "werkzeug"), "auto": ("Auto", "auto")}
NAME_MAX = 80
NOTIZ_MAX = 1000
GARANTIE_VORLAUF = timedelta(days=30)
RUECKGAENGIG = timedelta(minutes=5)  # so lange bleibt Erledigtes in der Liste stehen


@dataclass(frozen=True)
class Aufgabe:
    id: int
    name: str
    art: str
    geraet_id: int | None
    geraet: str
    anzahl: int  # 0: einmalig
    einheit: str
    ab_termin: bool
    anker: date
    faellig: date | None  # None: einmalig und erledigt
    vorlauf: int
    zustaendig: str  # egal, person, wechsel
    person_id: int | None  # beim Wechsel: wer als Nächstes dran ist
    person: str
    notiz: str

    @property
    def symbol(self) -> str:
        return ARTEN[self.art][1]

    @property
    def rhythmus(self) -> str:
        if not self.anzahl:
            return "einmalig"
        _, einer, mehrere = EINHEITEN[self.einheit]
        return einer if self.anzahl == 1 else f"alle {self.anzahl} {mehrere}"

    @property
    def wer(self) -> str:
        """Leer, wenn es egal ist oder der Zugang der Person entfernt wurde."""
        return self.person if self.zustaendig != "egal" else ""


@dataclass(frozen=True)
class Eintrag:
    id: int
    aufgabe_id: int
    name: str
    tag: date
    person: str
    faellig: date


@dataclass(frozen=True)
class Zeile:
    """Eine Aufgabe in der Übersicht, offen oder gerade erledigt."""

    a: Aufgabe
    faellig: date
    eintrag: int = 0  # gerade erledigt: lässt sich darüber zurücknehmen


@dataclass(frozen=True)
class Geraet:
    id: int
    name: str
    art: str
    kauf: date | None
    garantie: date | None
    garantie_gesehen: bool
    notiz: str
    link: str

    @property
    def symbol(self) -> str:
        return GERAETE[self.art][1]


# --- Datum -------------------------------------------------------------------------------------


def plus(tag: date, anzahl: int, einheit: str) -> date:
    """Am Monatsende der letzte Tag, den es gibt: 31. Januar plus ein Monat ist der 28. Februar."""
    if einheit in ("tage", "wochen"):
        return tag + timedelta(days=anzahl * EINHEITEN[einheit][0])
    monat = tag.month - 1 + anzahl * (12 if einheit == "jahre" else 1)
    jahr, monat = tag.year + monat // 12, monat % 12 + 1
    return date(jahr, monat, min(tag.day, calendar.monthrange(jahr, monat)[1]))


def naechster(a: Aufgabe, erledigt: date) -> date | None:
    if not a.anzahl:
        return None
    if not a.ab_termin:
        return plus(erledigt, a.anzahl, a.einheit)
    nach, i = max(a.faellig or erledigt, erledigt), 1
    while (t := plus(a.anker, i * a.anzahl, a.einheit)) <= nach:
        i += 1
    return t


def datum(t: date, heute: date) -> str:
    """Das Jahr nur, wenn es sonst missverständlich wäre."""
    klar = t.year == heute.year or 0 < (t - heute).days < 300
    return f"{t.day}. {MONATE[t.month - 1]}" + ("" if klar else f" {t.year}")


def wann(t: date, heute: date) -> str:
    tage = (t - heute).days
    if tage < -1:
        return f"seit {-tage} Tagen fällig"
    if tage <= 1:
        return ("seit gestern fällig", "heute", "morgen")[tage + 1]
    return f"am {WOCHENTAGE[t.weekday()]}" if tage < 7 else f"am {datum(t, heute)}"


# --- Eingaben ----------------------------------------------------------------------------------


def text(roh: str, was: str, laenge: int) -> str:
    """Bei Notizen bleiben Zeilenumbrüche stehen."""
    roh = roh.strip()
    if len(roh) > laenge:
        raise EingabeFehler(f"{was}: höchstens {laenge} Zeichen.")
    return roh


def name_pruefen(roh: str) -> str:
    name = text(" ".join(roh.split()), "Name", NAME_MAX)
    if not name:
        raise EingabeFehler("Bitte einen Namen eingeben.")
    return name


def tag_pruefen(roh: str, was: str, pflicht: bool = True) -> date | None:
    if not roh.strip() and not pflicht:
        return None
    try:
        t = date.fromisoformat(roh.strip())
    except ValueError:
        t = None
    if t is None or not 1990 <= t.year <= 2100:
        raise EingabeFehler(f"{was}: Bitte ein Datum angeben.")
    return t


def zustaendig_pruefen(con: sqlite3.Connection, roh: str) -> tuple[str, int | None]:
    """„egal“, „person-1“ oder „wechsel-1“ (diese Person beginnt)."""
    if roh in ("", "egal"):
        return "egal", None
    m = re.fullmatch(r"(person|wechsel)-(\d{1,9})", roh)
    if not m or personen.holen(con, int(m[2])) is None:
        raise EingabeFehler("Bitte auswählen, wer zuständig ist.")
    return m[1], int(m[2])


def _vorlauf(art: str, abstand: int) -> int:
    """Wie früh gemeldet wird. Bei kurzen Abständen später, sonst stünde es immer da."""
    grenze = min(ARTEN[art][3], abstand // 4 if abstand else 30)
    return max(v for v in VORLAUF if v <= grenze)


def aufgabe_speichern(con: sqlite3.Connection, a: Aufgabe | None, w: dict[str, str]) -> int:
    art, einheit = w.get("art", ""), w.get("einheit", "")
    if art not in ARTEN:
        raise EingabeFehler("Bitte eine Art auswählen.")
    name = name_pruefen(w.get("name", ""))
    faellig = tag_pruefen(w.get("faellig", ""), "Fällig am")
    anzahl = 0
    if einheit:
        roh = w.get("anzahl", "").strip() or "1"
        if einheit not in EINHEITEN or not re.fullmatch(r"[0-9]{1,3}", roh) or not int(roh):
            raise EingabeFehler("Wiederholen: Bitte eine Zahl von 1 bis 999 eingeben.")
        anzahl = int(roh)
        if einheit == "jahre" and anzahl > 50:
            raise EingabeFehler("Wiederholen: höchstens alle 50 Jahre.")
    abstand = anzahl * EINHEITEN[einheit][0] if anzahl else 0
    zaehlt = w.get("zaehlt", "")
    ab_termin = ARTEN[art][2] if zaehlt not in ("termin", "erledigen") else zaehlt == "termin"
    roh = w.get("vorlauf", "")
    vorlauf = _vorlauf(art, abstand)
    if roh in {str(v) for v in VORLAUF}:
        vorlauf = int(roh)
        if abstand and vorlauf >= abstand:
            raise EingabeFehler("Erinnern: Das ist länger als der Abstand zum nächsten Mal.")
    zustaendig, person = zustaendig_pruefen(con, w.get("zustaendig", ""))
    gid = w.get("geraet", "")
    g = geraet(con, int(gid)) if re.fullmatch(r"\d{1,9}", gid) else None
    if gid and g is None:
        raise EingabeFehler("Dieses Gerät gibt es nicht mehr.")
    anker = a.anker if a and ab_termin and a.ab_termin and a.faellig == faellig else faellig
    werte = {
        "name": name,
        "art": art,
        "geraet_id": g.id if g else None,
        "anzahl": anzahl,
        "einheit": einheit if anzahl else "",
        "ab_termin": ab_termin,
        "anker": anker.isoformat(),
        "faellig": faellig.isoformat(),
        "vorlauf": vorlauf,
        "zustaendig": zustaendig,
        "person_id": person,
        "notiz": text(w.get("notiz", ""), "Notiz", NOTIZ_MAX),
    }
    if a:
        return _aendern(con, "haushalt_aufgabe", a.id, werte)
    return _anlegen(con, "haushalt_aufgabe", werte)


# Tabelle und Spalten stehen fest im Code, nur die Werte kommen von außen
def _anlegen(con: sqlite3.Connection, tabelle: str, werte: dict) -> int:
    spalten, stellen = ", ".join(werte), ", ".join("?" * len(werte))
    sql = f"INSERT INTO {tabelle} ({spalten}) VALUES ({stellen})"  # noqa: S608
    return con.execute(sql, tuple(werte.values())).lastrowid


def _aendern(con: sqlite3.Connection, tabelle: str, nr: int, werte: dict) -> int:
    sql = f"UPDATE {tabelle} SET {', '.join(f'{k} = ?' for k in werte)} WHERE id = ?"  # noqa: S608
    con.execute(sql, (*werte.values(), nr))
    return nr


# --- Aufgaben ----------------------------------------------------------------------------------

_AUFGABEN = """
    SELECT a.*, COALESCE(p.name, '') AS person, COALESCE(g.name, '') AS geraet
    FROM haushalt_aufgabe a
    LEFT JOIN person p ON p.id = a.person_id
    LEFT JOIN haushalt_geraet g ON g.id = a.geraet_id
"""


def _tag(roh: str | None) -> date | None:
    return date.fromisoformat(roh) if roh else None


def _aufgabe(z: sqlite3.Row) -> Aufgabe:
    w = {k: z[k] for k in Aufgabe.__dataclass_fields__}
    w |= {"ab_termin": bool(z["ab_termin"]), "anker": _tag(z["anker"])}
    return Aufgabe(**{**w, "faellig": _tag(z["faellig"])})


def aufgaben(con: sqlite3.Connection) -> list[Aufgabe]:
    """Offene zuerst nach Termin, erledigte einmalige am Ende."""
    zeilen = con.execute(f"{_AUFGABEN} ORDER BY a.faellig IS NULL, a.faellig, a.id")
    return [_aufgabe(z) for z in zeilen]


def aufgabe(con: sqlite3.Connection, aid: int) -> Aufgabe | None:
    z = con.execute(f"{_AUFGABEN} WHERE a.id = ?", (aid,)).fetchone()
    return _aufgabe(z) if z else None


def aufgabe_entfernen(con: sqlite3.Connection, aid: int) -> None:
    con.execute("DELETE FROM haushalt_aufgabe WHERE id = ?", (aid,))


def erledigen(con: sqlite3.Connection, a: Aufgabe, pid: int, tag: date, jetzt: datetime) -> None:
    """Trägt es ein und setzt den nächsten Termin. Danach ist beim Wechsel die nächste Person dran,
    gezählt ab der, die es wirklich gemacht hat."""
    if a.faellig is None:
        return
    letzter = con.execute(
        "SELECT MAX(tag) FROM haushalt_verlauf WHERE aufgabe_id = ?", (a.id,)
    ).fetchone()[0]
    con.execute(
        "INSERT INTO haushalt_verlauf (aufgabe_id, person_id, tag, zeit, faellig, person_vorher)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (a.id, pid, tag.isoformat(), _zeit(jetzt), a.faellig.isoformat(), a.person_id),
    )
    if letzter and tag.isoformat() < letzter:
        return  # älteres Mal nachgetragen, der Termin steht schon richtig
    person = a.person_id
    if a.zustaendig == "wechsel":
        ids = [p.id for p in personen.alle(con)]
        person = ids[(ids.index(pid) + 1) % len(ids)] if pid in ids else person
    neu = naechster(a, tag)
    con.execute(
        "UPDATE haushalt_aufgabe SET faellig = ?, person_id = ? WHERE id = ?",
        (neu.isoformat() if neu else None, person, a.id),
    )


def verschieben(con: sqlite3.Connection, a: Aufgabe, tage: int, heute: date) -> date:
    ziel = max(a.faellig, heute) + timedelta(days=tage)
    con.execute("UPDATE haushalt_aufgabe SET faellig = ? WHERE id = ?", (ziel.isoformat(), a.id))
    return ziel


VERTEILEN_AB = 4  # so viel Liegengebliebenes, dann gibt es das Angebot zum Verteilen


def liegen_geblieben(con: sqlite3.Connection, heute: date) -> list[Aufgabe]:
    offen = [a for a in aufgaben(con) if a.faellig and a.faellig < heute]
    return sorted(offen, key=lambda a: (a.faellig, a.id))


def verteilen(con: sqlite3.Connection, heute: date) -> int:
    """Nach dem Urlaub: Überfälliges gleichmäßig auf sieben Tage, das Älteste zuerst."""
    offen = liegen_geblieben(con, heute)
    for i, a in enumerate(offen):
        ziel = heute + timedelta(days=i * 7 // len(offen))
        con.execute(
            "UPDATE haushalt_aufgabe SET faellig = ? WHERE id = ?", (ziel.isoformat(), a.id)
        )
    return len(offen)


# --- Verlauf -----------------------------------------------------------------------------------


def _zeit(t: datetime) -> str:
    return t.astimezone(UTC).isoformat(timespec="seconds")


_VERLAUF = """
    SELECT v.*, a.name, COALESCE(p.name, '') AS person
    FROM haushalt_verlauf v
    JOIN haushalt_aufgabe a ON a.id = v.aufgabe_id
    LEFT JOIN person p ON p.id = v.person_id
"""


def _eintrag(z: sqlite3.Row) -> Eintrag:
    w = {k: z[k] for k in Eintrag.__dataclass_fields__}
    return Eintrag(**{**w, "tag": _tag(z["tag"]), "faellig": _tag(z["faellig"])})


def verlauf(con: sqlite3.Connection, aid: int | None = None, anzahl: int = 100) -> list[Eintrag]:
    zeilen = con.execute(
        f"{_VERLAUF} WHERE ? IS NULL OR v.aufgabe_id = ? ORDER BY v.tag DESC, v.id DESC LIMIT ?",
        (aid, aid, anzahl),
    )
    return [_eintrag(z) for z in zeilen]


def letzter_eintrag(con: sqlite3.Connection, aid: int) -> int:
    """Nur dieser lässt sich zurücknehmen, sonst stimmte der Termin nicht mehr."""
    return con.execute(
        "SELECT COALESCE(MAX(id), 0) FROM haushalt_verlauf WHERE aufgabe_id = ?", (aid,)
    ).fetchone()[0]


def zuruecknehmen(con: sqlite3.Connection, vid: int) -> bool:
    z = con.execute("SELECT * FROM haushalt_verlauf WHERE id = ?", (vid,)).fetchone()
    if z is None or letzter_eintrag(con, z["aufgabe_id"]) != vid:
        return False
    con.execute(
        "UPDATE haushalt_aufgabe SET faellig = ?, person_id = ? WHERE id = ?",
        (z["faellig"], z["person_vorher"], z["aufgabe_id"]),
    )
    con.execute("DELETE FROM haushalt_verlauf WHERE id = ?", (vid,))
    return True


def zeilen(con: sqlite3.Connection, jetzt: datetime) -> list[Zeile]:
    """Alles Offene nach Termin. Gerade Erledigtes bleibt kurz an seinem Platz."""
    eben = {
        z["aufgabe_id"]: _eintrag(z)
        for z in con.execute(
            f"{_VERLAUF} WHERE v.zeit >= ? ORDER BY v.id", (_zeit(jetzt - RUECKGAENGIG),)
        )
    }
    out = []
    for a in aufgaben(con):
        if e := eben.get(a.id):
            out.append(Zeile(a, e.faellig, e.id))
        elif a.faellig:
            out.append(Zeile(a, a.faellig))
    return sorted(out, key=lambda z: (z.faellig, z.a.id))


# --- Geräte und Autos --------------------------------------------------------------------------


def _geraet(z: sqlite3.Row) -> Geraet:
    w = {k: z[k] for k in Geraet.__dataclass_fields__}
    w |= {"kauf": _tag(z["kauf"]), "garantie": _tag(z["garantie"])}
    return Geraet(**{**w, "garantie_gesehen": bool(z["garantie_gesehen"])})


def geraete(con: sqlite3.Connection) -> list[Geraet]:
    alle = [_geraet(z) for z in con.execute("SELECT * FROM haushalt_geraet")]
    return sorted(alle, key=lambda g: (g.art, g.name.casefold()))


def geraet(con: sqlite3.Connection, gid: int) -> Geraet | None:
    z = con.execute("SELECT * FROM haushalt_geraet WHERE id = ?", (gid,)).fetchone()
    return _geraet(z) if z else None


def geraet_speichern(con: sqlite3.Connection, g: Geraet | None, w: dict[str, str]) -> int:
    art = w.get("art", "")
    if art not in GERAETE:
        raise EingabeFehler("Bitte Gerät oder Auto auswählen.")
    name = name_pruefen(w.get("name", ""))
    kauf = tag_pruefen(w.get("kauf", ""), "Gekauft am", pflicht=False)
    garantie = tag_pruefen(w.get("garantie", ""), "Garantie bis", pflicht=False)
    if garantie is None and g is None and kauf and art == "geraet":
        garantie = plus(kauf, 2, "jahre")
    if kauf and garantie and garantie < kauf:
        raise EingabeFehler("Die Garantie endet vor dem Kauf.")
    link = w.get("link", "").strip()
    werte = {
        "name": name,
        "art": art,
        "kauf": kauf.isoformat() if kauf else None,
        "garantie": garantie.isoformat() if garantie else None,
        "garantie_gesehen": bool(g and g.garantie_gesehen and g.garantie == garantie),
        "notiz": text(w.get("notiz", ""), "Notiz", NOTIZ_MAX),
        "link": _link(link),
    }
    if g:
        return _aendern(con, "haushalt_geraet", g.id, werte)
    return _anlegen(con, "haushalt_geraet", werte)


def _link(roh: str) -> str:
    """Eine Adresse oder eine Seite in „Zuhause“, etwa der Kaufbeleg unter Dokumente."""
    if roh.startswith("/") and not roh.startswith("//") and "\\" not in roh and roh.isprintable():
        return text(roh, "Link", 500)
    return einstellungen.adresse_pruefen(roh) if roh else ""


def garantie_gesehen(con: sqlite3.Connection, gid: int, gesehen: bool) -> None:
    con.execute("UPDATE haushalt_geraet SET garantie_gesehen = ? WHERE id = ?", (gesehen, gid))


def geraet_entfernen(con: sqlite3.Connection, gid: int) -> None:
    """Die zugehörigen Aufgaben gehen mit."""
    con.execute("DELETE FROM haushalt_geraet WHERE id = ?", (gid,))


def _garantien(con: sqlite3.Connection, heute: date) -> list[Geraet]:
    return [
        g
        for g in geraete(con)
        if g.garantie and heute <= g.garantie <= heute + GARANTIE_VORLAUF and not g.garantie_gesehen
    ]


# --- Vorschläge --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Vorschlag:
    kennung: str
    gruppe: str
    name: str
    art: str
    anzahl: int
    einheit: str
    monat_tag: tuple[int, int] | None = None  # gehört in diese Jahreszeit
    datum: str = ""  # so heißt das Feld, wenn nur ihr das Datum kennt
    vorgabe: bool = False  # am Anfang schon angekreuzt
    vorlauf: int | None = None  # Tage vorher melden, sonst passend zur Art

    @property
    def rhythmus(self) -> str:
        _, einer, mehrere = EINHEITEN[self.einheit]
        takt = einer if self.anzahl == 1 else f"alle {self.anzahl} {mehrere}"
        return f"{takt}, im {MONATE[self.monat_tag[0] - 1]}" if self.monat_tag else takt


AUTO = "Auto"
VORSCHLAEGE = tuple(
    Vorschlag(*v[:6], **(v[6] if len(v) > 6 else {}))
    for v in (
        ("staubsaugen", "Putzen", "Staubsaugen", "putzen", 1, "wochen", {"vorgabe": True}),
        ("bad", "Putzen", "Bad putzen", "putzen", 1, "wochen", {"vorgabe": True}),
        ("wischen", "Putzen", "Böden wischen", "putzen", 2, "wochen"),
        ("bettwaesche", "Putzen", "Bettwäsche wechseln", "putzen", 2, "wochen", {"vorgabe": True}),
        ("staub", "Putzen", "Staub wischen", "putzen", 2, "wochen"),
        ("fenster", "Putzen", "Fenster putzen", "putzen", 3, "monate"),
        ("kuehlschrank", "Küche", "Kühlschrank auswischen", "putzen", 2, "monate"),
        ("sieb", "Küche", "Sieb der Spülmaschine reinigen", "wartung", 1, "monate"),
        ("dunstabzug", "Küche", "Fettfilter der Dunstabzugshaube reinigen", "wartung", 2, "monate"),
        ("entkalken", "Küche", "Kaffeemaschine und Wasserkocher entkalken", "wartung", 2, "monate"),
        ("backofen", "Küche", "Backofen reinigen", "putzen", 3, "monate"),
        (
            "rauchmelder",
            "Haus",
            "Rauchmelder testen",
            "wartung",
            1,
            "jahre",
            {"vorgabe": True},
        ),
        ("waschmaschine", "Haus", "Waschmaschine und Flusensieb reinigen", "wartung", 3, "monate"),
        ("fi", "Haus", "FI-Schalter mit der Prüftaste testen", "wartung", 6, "monate"),
        ("wasserfilter", "Haus", "Wasserfilter am Hausanschluss spülen", "wartung", 2, "monate"),
        (
            "dachrinne",
            "Haus",
            "Dachrinne und Abläufe reinigen",
            "wartung",
            1,
            "jahre",
            {"monat_tag": (11, 15)},
        ),
        (
            "wasserhahn",
            "Haus",
            "Wasserhahn draußen abstellen",
            "wartung",
            1,
            "jahre",
            {"monat_tag": (11, 1)},
        ),
        (
            "heizung",
            "Heizung und Photovoltaik",
            "Heizung warten lassen",
            "wartung",
            1,
            "jahre",
            {"monat_tag": (9, 1), "vorgabe": True, "vorlauf": 30},
        ),
        ("druck", "Heizung und Photovoltaik", "Heizungsdruck prüfen", "wartung", 3, "monate"),
        (
            "ertrag",
            "Heizung und Photovoltaik",
            "Photovoltaik: Ertrag und Meldungen ansehen",
            "wartung",
            1,
            "monate",
        ),
        (
            "module",
            "Heizung und Photovoltaik",
            "Photovoltaik: Module und Kabel ansehen",
            "wartung",
            1,
            "jahre",
            {"monat_tag": (4, 1)},
        ),
        ("tuev", AUTO, "TÜV", "auto", 2, "jahre", {"datum": "TÜV bis"}),
        ("service", AUTO, "Service", "auto", 1, "jahre", {"datum": "Nächster Service"}),
        ("reifendruck", AUTO, "Reifendruck prüfen", "auto", 2, "monate", {"vorlauf": 0}),
        (
            "winterreifen",
            AUTO,
            "Winterreifen aufziehen",
            "auto",
            1,
            "jahre",
            {"monat_tag": (10, 10)},
        ),
        (
            "sommerreifen",
            AUTO,
            "Sommerreifen aufziehen",
            "auto",
            1,
            "jahre",
            {"monat_tag": (4, 10)},
        ),
        (
            "versicherung",
            AUTO,
            "Autoversicherung vergleichen, kündbar bis 30. November",
            "auto",
            1,
            "jahre",
            {"monat_tag": (11, 1), "vorlauf": 0},
        ),
    )
)


def vorschlaege(con: sqlite3.Connection, auto: int | None = None) -> list[Vorschlag]:
    """Was noch fehlt. Mit `auto` nur für dieses Auto; ohne nur, solange es höchstens eines gibt."""
    autos = [g.id for g in geraete(con) if g.art == "auto"]
    auto_nr = autos[0] if auto is None and len(autos) == 1 else auto
    da = {
        (z["vorlage"], z["geraet_id"])
        for z in con.execute("SELECT vorlage, geraet_id FROM haushalt_aufgabe")
    }
    namen = {v for v, _ in da}
    return [
        v
        for v in VORSCHLAEGE
        if (
            (v.kennung, auto_nr) not in da and (auto is not None or len(autos) <= 1)
            if v.gruppe == AUTO
            else auto is None and v.kennung not in namen
        )
    ]


def _erster_termin(v: Vorschlag, stelle: int, heute: date) -> date:
    """Verteilt den Anfang, damit nicht alles am selben Tag ansteht. Das Erste ist gleich dran."""
    if v.monat_tag:
        t = date(heute.year, *v.monat_tag)
        return t if t >= heute else t.replace(year=t.year + 1)
    abstand = v.anzahl * EINHEITEN[v.einheit][0]
    if abstand <= 14:
        return heute + timedelta(days=stelle * 2 % 7)
    return heute + timedelta(days=min(7 + stelle * 5, abstand))


def vorschlaege_uebernehmen(
    con: sqlite3.Connection, w: dict[str, str], heute: date, auto: int | None = None
) -> int:
    gewaehlt = [v for v in vorschlaege(con, auto) if w.get(f"v-{v.kennung}")]
    if not gewaehlt:
        raise EingabeFehler("Bitte mindestens eine Aufgabe ankreuzen.")
    termine = {
        v.kennung: tag_pruefen(w.get(f"d-{v.kennung}", ""), v.datum) for v in gewaehlt if v.datum
    }
    if auto is None and any(v.gruppe == AUTO for v in gewaehlt):
        vorhanden = [g.id for g in geraete(con) if g.art == "auto"]
        auto = (
            vorhanden[0]
            if vorhanden
            else geraet_speichern(con, None, {"name": "Auto", "art": "auto"})
        )
    leute = [p.id for p in personen.alle(con)]
    wechsel = w.get("zustaendig") == "wechsel" and len(leute) > 1
    kurz = lang = 0
    for i, v in enumerate(gewaehlt):
        haeufig = v.anzahl * EINHEITEN[v.einheit][0] <= 14
        nr = kurz if haeufig else lang
        if not (v.monat_tag or v.datum):
            kurz, lang = kurz + haeufig, lang + (not haeufig)
        faellig = termine.get(v.kennung) or _erster_termin(v, nr, heute)
        aid = aufgabe_speichern(
            con,
            None,
            {
                "name": v.name,
                "art": v.art,
                "anzahl": str(v.anzahl),
                "einheit": v.einheit,
                "faellig": faellig.isoformat(),
                "zaehlt": "termin" if v.monat_tag or v.kennung == "tuev" else "erledigen",
                "zustaendig": f"wechsel-{leute[i % len(leute)]}" if wechsel else "egal",
                "vorlauf": "" if v.vorlauf is None else str(v.vorlauf),
                "geraet": str(auto) if v.gruppe == AUTO else "",
            },
        )
        con.execute("UPDATE haushalt_aufgabe SET vorlage = ? WHERE id = ?", (v.kennung, aid))
    return len(gewaehlt)


# --- Nachricht am Morgen -----------------------------------------------------------------------

UHR = "07:00"


def nachricht_einstellung(con: sqlite3.Connection, pid: int) -> dict:
    return einstellungen.lesen(con, f"haushalt_nachricht_{pid}", {"handy": "", "uhr": UHR})


def nachricht_speichern(
    con: sqlite3.Connection,
    pid: int,
    handy: str,
    uhr: str,
    jetzt: datetime,
    lernen: bool = True,
    adresse: str = "",
) -> None:
    """`jetzt` in Ortszeit. Ist die Uhrzeit heute schon vorbei, beginnt es morgen.
    `adresse` öffnet sich beim Antippen der Nachricht."""
    if handy and not re.fullmatch(r"mobile_app_[a-z0-9_]{1,80}", handy):
        raise EingabeFehler("Dieses Handy gibt es nicht.")
    if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", uhr):
        raise EingabeFehler("Bitte eine Uhrzeit wie 07:00 eingeben.")
    einstellungen.setzen(
        con,
        f"haushalt_nachricht_{pid}",
        {"handy": handy, "uhr": uhr, "lernen": lernen, "adresse": adresse},
    )
    if time.fromisoformat(uhr) <= jetzt.time():
        gemeldet_setzen(con, pid, jetzt.date())


def gemeldet(con: sqlite3.Connection, pid: int) -> str:
    return einstellungen.lesen(con, f"haushalt_gemeldet_{pid}", "")


def gemeldet_setzen(con: sqlite3.Connection, pid: int, tag: date) -> None:
    einstellungen.setzen(con, f"haushalt_gemeldet_{pid}", tag.isoformat())


def faelliges(con: sqlite3.Connection, pid: int, heute: date) -> list[str]:
    """Was für diese Person fällig ist; Vorwarnungen nur an ihrem ersten Tag."""
    out = []
    for a in aufgaben(con):
        if a.faellig is None or (a.wer and a.person_id != pid):
            continue
        if a.faellig <= heute or a.faellig - timedelta(days=a.vorlauf) == heute:
            zusatz = [a.geraet, wann(a.faellig, heute) if a.faellig != heute else ""]
            zusatz = ", ".join(filter(None, zusatz))
            out.append(f"{a.name} ({zusatz})" if zusatz else a.name)
    return out + [
        f"Garantie endet {wann(g.garantie, heute)}: {g.name}"
        for g in _garantien(con, heute)
        if g.garantie in (heute, heute + GARANTIE_VORLAUF)
    ]


# --- Startseite und Suche ----------------------------------------------------------------------


def _anstehend(con: sqlite3.Connection, heute: date) -> list[anstehend.Punkt]:
    out = []
    for z in zeilen(con, datetime.now(UTC)):
        a = z.a
        if z.faellig - timedelta(days=a.vorlauf) > heute:
            continue
        ziel = f"/haushalt/aufgaben/{a.id}"
        p = anstehend.Punkt(z.faellig, a.name, "erledigt", ziel, a.symbol)
        if z.eintrag:
            p = replace(p, zuruecknehmen=f"/haushalt/verlauf/{z.eintrag}/zurueck")
        else:
            p = replace(
                p,
                text=", ".join(filter(None, (wann(z.faellig, heute), a.geraet, a.wer))),
                erledigen=f"{ziel}/erledigt?faellig={z.faellig}",
            )
        out.append(p)
    return out + [
        anstehend.Punkt(
            g.garantie,
            f"Garantie endet: {g.name}",
            wann(g.garantie, heute),
            f"/haushalt/geraete/{g.id}",
            g.symbol,
            f"/haushalt/geraete/{g.id}/garantie",
        )
        for g in _garantien(con, heute)
    ]


def _suche(con: sqlite3.Connection, begriff: str) -> list[suche.Treffer]:
    begriff, heute = begriff.casefold(), datetime.now(TZ).date()
    out = [
        suche.Treffer(
            a.name,
            wann(a.faellig, heute) if a.faellig else "erledigt",
            f"/haushalt/aufgaben/{a.id}",
            "Haushalt",
        )
        for a in aufgaben(con)
        if begriff in f"{a.name}\n{a.notiz}".casefold()
    ]
    return out + [
        suche.Treffer(g.name, GERAETE[g.art][0], f"/haushalt/geraete/{g.id}", "Haushalt")
        for g in geraete(con)
        if begriff in f"{g.name}\n{g.notiz}".casefold()
    ]


anstehend.QUELLEN["haushalt"] = _anstehend
suche.QUELLEN["haushalt"] = _suche
