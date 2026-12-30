"""Haushalt: freie Bereiche, Aufgaben mit Rhythmus, Geräte, Verlauf, Vorschläge und Pause.

Jede Aufgabe hat höchstens einen offenen Termin (`faellig`). „Ab Termin“ rechnet vom `anker` aus,
dem eingetragenen Datum: Verschieben ändert deshalb nur dieses eine Mal, nicht den Rhythmus.
Eine Pause verschiebt nur Termine und schreibt nie in den Verlauf.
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
# Bereiche zum Antippen: Name → Symbol. Die Symbole stehen auch für eigene Bereiche zur Wahl.
UEBLICH = {
    "Küche": "topf",
    "Bad": "tropfen",
    "Wohnzimmer": "sofa",
    "Schlafzimmer": "bett",
    "Flur": "tuer",
    "Ganze Wohnung": "besen",
    "Wäsche": "hemd",
    "Keller": "kiste",
    "Garten": "blatt",
    "Balkon": "sonne",
    "Auto": "auto",
    "Haustier": "pfote",
    "Papierkram": "dokument",
    "Haus und Technik": "werkzeug",
}
SYMBOLE = {  # Kennung → Name zum Vorlesen
    "topf": "Topf",
    "tropfen": "Tropfen",
    "sofa": "Sofa",
    "bett": "Bett",
    "tuer": "Tür",
    "besen": "Besen",
    "hemd": "Hemd",
    "kiste": "Kiste",
    "blatt": "Blatt",
    "sonne": "Sonne",
    "auto": "Auto",
    "pfote": "Pfote",
    "dokument": "Papier",
    "werkzeug": "Werkzeug",
    "haus": "Haus",
    "korb": "Korb",
    "stern": "Stern",
}
BEREICHE_MAX = 40
ZEILEN_MAX = 30  # so viele Aufgaben auf einmal, so viele Unterpunkte
# Rhythmus beim Füllen eines Bereichs: Kennung → Anzahl, Einheit, Text
TAKTE = {
    "ohne": (0, "", "ohne Termin"),
    "1-tage": (1, "tage", "jeden Tag"),
    "1-wochen": (1, "wochen", "jede Woche"),
    "2-wochen": (2, "wochen", "alle 2 Wochen"),
    "1-monate": (1, "monate", "jeden Monat"),
    "3-monate": (3, "monate", "alle 3 Monate"),
    "6-monate": (6, "monate", "alle 6 Monate"),
    "1-jahre": (1, "jahre", "jedes Jahr"),
}
# Aufwand in Minuten → Name; so rechnet „Wie viel am Tag?“
AUFWAND = {5: "kurz", 15: "mittel", 30: "länger"}
BUDGETS = {
    0: "keine Grenze",
    15: "etwa 15 Minuten",
    30: "etwa eine halbe Stunde",
    60: "etwa eine Stunde",
}
# Frische ab so viel Prozent → Kennung, Text
ZUSTAENDE = (
    (67, "frisch", "frisch"),
    (34, "gut", "in Ordnung"),
    (1, "bald", "bald dran"),
    (0, "dran", "jetzt dran"),
)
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
    zustaendig: str  # egal, person, wechsel, beide
    person_id: int | None  # beim Wechsel: wer als Nächstes dran ist
    person: str
    notiz: str
    bereich_id: int | None = None
    bereich: str = ""
    bereich_symbol: str = ""
    bereich_pause: bool = False
    bereich_pause_bis: date | None = None
    wochentage: str = ""  # „03“: jeden Montag und Donnerstag
    monate: str = ""  # „4-10“: nur von April bis Oktober
    ohne_termin: bool = False  # offen, steht nur im Bereich
    punkte: str = ""  # Checkliste, ein Punkt je Zeile
    abgehakt: str = ""  # Nummern der abgehakten Punkte
    vorlage: str = ""  # Kennung des Vorschlags, aus dem sie entstand
    aufwand: int = 15  # Minuten
    letzt: date | None = None  # zuletzt wirklich erledigt

    @property
    def symbol(self) -> str:
        return self.bereich_symbol or ARTEN[self.art][1]

    @property
    def offen(self) -> bool:
        return self.faellig is not None or self.ohne_termin

    @property
    def abstand(self) -> int:
        """Tage von einem Mal zum nächsten, 0 bei Einmaligem."""
        if self.wochentage:
            return max(1, 7 // len(self.wochentage))
        return self.anzahl * EINHEITEN[self.einheit][0] if self.anzahl else 0

    @property
    def rhythmus(self) -> str:
        if not self.anzahl:
            return "ohne Termin" if self.ohne_termin else "einmalig"
        if self.wochentage:
            takt = "jeden " + _und([WOCHENTAGE[int(t)] for t in self.wochentage])
        else:
            takt = _takt(self.anzahl, self.einheit)
        return f"{takt}, {monate_text(self.monate)}" if self.monate else takt

    @property
    def wer(self) -> str:
        """Leer, wenn es egal ist oder der Zugang der Person entfernt wurde."""
        if self.zustaendig == "beide":
            return "zusammen"
        return self.person if self.zustaendig != "egal" else ""

    def fuer(self, pid: int) -> bool:
        """Ob diese Person gemeint ist."""
        return self.zustaendig in ("egal", "beide") or not self.person or self.person_id == pid

    @property
    def liste(self) -> list[tuple[int, str, bool]]:
        """Die Unterpunkte: Nummer, Text, abgehakt."""
        fertig = set(self.abgehakt.split(","))
        return [(i, t, str(i) in fertig) for i, t in enumerate(self.punkte.splitlines())]

    def frische(self, heute: date) -> int | None:
        """100 gleich nach dem Erledigen, 0 wenn der Rhythmus abgelaufen ist. Gerechnet wird ab
        dem letzten Erledigen, damit weder Verschieben noch eine Pause den Stand schönt. Bei
        festen Terminen und vor dem ersten Mal zählt der Termin. Ohne Rhythmus kein Stand."""
        if not (self.faellig and self.abstand):
            return None
        if self.letzt and not self.ab_termin:
            weg = (heute - self.letzt).days
        else:
            weg = self.abstand - (self.faellig - heute).days
        return max(0, min(100, 100 - weg * 100 // self.abstand))

    @property
    def fest(self) -> bool:
        """Ein fester Termin wie der TÜV: wartet nicht und rückt in keiner Pause."""
        return bool(self.faellig) and (not self.anzahl or (self.ab_termin and not self.wochentage))

    def ruht(self, heute: date, alles: date | None = None) -> bool:
        """Pause im Bereich oder, mit `alles`, im ganzen Haushalt bis zu diesem Tag."""
        bis = self.bereich_pause_bis
        return bool(alles and heute <= alles) or (self.bereich_pause and (not bis or heute <= bis))


@dataclass(frozen=True)
class Bereich:
    id: int
    name: str
    symbol: str
    stelle: int
    pause: bool = False
    pause_bis: date | None = None

    def ruht(self, heute: date) -> bool:
        return self.pause and (self.pause_bis is None or heute <= self.pause_bis)


@dataclass(frozen=True)
class Stand:
    """Ein Bereich in der Übersicht."""

    b: Bereich
    anzahl: int
    liegt: int  # überfällig
    dran: int  # heute fällig
    naechste: Aufgabe | None
    frische: int | None  # Mittel über alles mit Rhythmus, in Prozent
    ruht: bool

    @property
    def zustand(self) -> tuple[str, str]:
        """Das Wort folgt dem Dringendsten: Was heute dran ist, geht im Mittel nicht unter."""
        dran = self.frische is not None and (self.liegt or self.dran)
        return zustand(0 if dran else self.frische)


@dataclass(frozen=True)
class Eintrag:
    id: int
    aufgabe_id: int
    name: str
    tag: date
    person: str
    faellig: date | None  # Stand davor; leer: war ohne Termin
    art: str = "erledigt"  # erledigt, zusammen, uebersprungen


@dataclass(frozen=True)
class Zeile:
    """Eine Aufgabe in der Übersicht, offen oder gerade erledigt."""

    a: Aufgabe
    faellig: date | None
    eintrag: int = 0  # gerade erledigt: lässt sich darüber zurücknehmen
    uebersprungen: bool = False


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


def zustand(frische: int | None) -> tuple[str, str]:
    """Kennung für die Farbe und das Wort dazu."""
    if frische is None:
        return "", ""
    return next((k, t) for ab, k, t in ZUSTAENDE if frische >= ab)


def _und(teile: list[str]) -> str:
    return " und ".join(filter(None, (", ".join(teile[:-1]), teile[-1])))


def _takt(anzahl: int, einheit: str) -> str:
    _, einer, mehrere = EINHEITEN[einheit]
    return einer if anzahl == 1 else f"alle {anzahl} {mehrere}"


def monate_text(monate: str) -> str:
    von, bis = (MONATE[int(m) - 1] for m in monate.split("-"))
    return f"nur im {von}" if von == bis else f"{von} bis {bis}"


def im_fenster(monate: str, t: date) -> bool:
    """„10-3“ reicht über den Jahreswechsel."""
    if not monate:
        return True
    von, bis = map(int, monate.split("-"))
    return von <= t.month <= bis if von <= bis else t.month >= von or t.month <= bis


def ins_fenster(t: date, monate: str, wochentage: str = "") -> date:
    """Der erste Tag ab `t`, der in die Monate und auf einen der Wochentage fällt."""
    if not im_fenster(monate, t):
        von = int(monate.split("-")[0])
        t = date(t.year + (t.month > von), von, 1)
    while wochentage and str(t.weekday()) not in wochentage:
        t += timedelta(days=1)
    return t if im_fenster(monate, t) else ins_fenster(t, monate, wochentage)


def naechster(a: Aufgabe, erledigt: date) -> date | None:
    """Der nächste Termin im Rhythmus. Feste Wochentage: der nächste solche Tag nach dem Termin,
    auch wenn es früher oder später erledigt wurde."""
    if not a.anzahl:
        return None
    nach = max(a.faellig or erledigt, erledigt)
    if a.wochentage:
        t = nach + timedelta(days=1)
    elif not a.ab_termin:
        t = plus(erledigt, a.anzahl, a.einheit)
    else:
        i = 1
        while (t := plus(a.anker, i * a.anzahl, a.einheit)) <= nach:
            i += 1
    return ins_fenster(t, a.monate, a.wochentage)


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
    """„egal“, „beide“, „person-1“ oder „wechsel-1“ (diese Person beginnt)."""
    if roh in ("", "egal", "beide"):
        return roh or "egal", None
    m = re.fullmatch(r"(person|wechsel)-(\d{1,9})", roh)
    if not m or personen.holen(con, int(m[2])) is None:
        raise EingabeFehler("Bitte auswählen, wer zuständig ist.")
    return m[1], int(m[2])


def _vorlauf(art: str, abstand: int) -> int:
    """Wie früh gemeldet wird. Bei kurzen Abständen später, sonst stünde es immer da."""
    grenze = min(ARTEN[art][3], abstand // 4 if abstand else 30)
    return max(v for v in VORLAUF if v <= grenze)


def _wochentage(w: dict[str, str]) -> str:
    tage = w.get("wochentage") or "".join(t for t in "0123456" if w.get(f"wt-{t}"))
    if not re.fullmatch(r"[0-6]{0,7}", tage) or len(set(tage)) != len(tage):
        raise EingabeFehler("Wochentage: Bitte aus der Liste auswählen.")
    return "".join(sorted(tage))


def _monate(w: dict[str, str]) -> str:
    """„4-10“ oder die beiden Felder „von“ und „bis“. Das ganze Jahr ist keine Einschränkung."""
    von, bis = w.get("monat_von", ""), w.get("monat_bis", "")
    roh = w.get("monate") or (f"{von}-{bis}" if von or bis else "")
    if not roh:
        return ""
    m = re.fullmatch(r"(\d{1,2})-(\d{1,2})", roh)
    if not m or not all(1 <= int(x) <= 12 for x in m.groups()):
        raise EingabeFehler("Nur in den Monaten: Bitte den ersten und den letzten Monat auswählen.")
    von, bis = int(m[1]), int(m[2])
    return "" if (von - bis) % 12 == 1 else f"{von}-{bis}"


def zeilen_pruefen(roh: str, was: str) -> list[str]:
    """Eine Angabe je Zeile, leere Zeilen zählen nicht."""
    out = [" ".join(z.split()) for z in roh.splitlines() if z.strip()]
    if len(out) > ZEILEN_MAX:
        raise EingabeFehler(f"{was}: höchstens {ZEILEN_MAX} Zeilen.")
    if any(len(z) > NAME_MAX for z in out):
        raise EingabeFehler(f"{was}: höchstens {NAME_MAX} Zeichen je Zeile.")
    return out


def aufgabe_speichern(
    con: sqlite3.Connection, a: Aufgabe | None, w: dict[str, str], heute: date | None = None
) -> int:
    """Ohne „art“ bleibt sie, wie sie ist, oder ergibt sich aus Gerät und Rhythmus."""
    heute = heute or datetime.now(TZ).date()
    art, einheit = w.get("art", ""), w.get("einheit", "")
    gid = w.get("geraet", "")
    g = geraet(con, int(gid)) if re.fullmatch(r"\d{1,9}", gid) else None
    if gid and g is None:
        raise EingabeFehler("Dieses Gerät gibt es nicht mehr.")
    tage = _wochentage(w)
    if not art:
        ohne = "putzen" if einheit or tage else "erinnerung"
        art = a.art if a else "auto" if g and g.art == "auto" else "wartung" if g else ohne
    if art not in ARTEN:
        raise EingabeFehler("Bitte eine Art auswählen.")
    name = name_pruefen(w.get("name", ""))
    bid = w.get("bereich", "")
    if bid and not (re.fullmatch(r"\d{1,9}", bid) and bereich(con, int(bid))):
        raise EingabeFehler("Diesen Bereich gibt es nicht mehr.")
    roh = w.get("faellig", "").strip()
    fertig = bool(a and not a.offen)  # einmalig und erledigt: bleibt es ohne neues Datum
    ohne_termin = not roh and not einheit and not tage and not fertig
    if roh or (einheit and not tage):
        faellig = tag_pruefen(roh, "Fällig am")
    else:
        faellig = heute if tage else None
    anzahl = 0
    if tage:
        anzahl, einheit = 1, "wochen"
    elif einheit:
        roh = w.get("anzahl", "").strip() or "1"
        if einheit not in EINHEITEN or not re.fullmatch(r"[0-9]{1,3}", roh) or not int(roh):
            raise EingabeFehler("Wiederholen: Bitte eine Zahl von 1 bis 999 eingeben.")
        anzahl = int(roh)
        if einheit == "jahre" and anzahl > 50:
            raise EingabeFehler("Wiederholen: höchstens alle 50 Jahre.")
    abstand = max(1, 7 // len(tage)) if tage else anzahl * EINHEITEN[einheit][0] if anzahl else 0
    zaehlt = w.get("zaehlt", "")
    ab_termin = ARTEN[art][2] if zaehlt not in ("termin", "erledigen") else zaehlt == "termin"
    ab_termin = ab_termin or bool(tage)
    monate = _monate(w) if anzahl else ""
    if faellig and anzahl:
        faellig = ins_fenster(faellig, monate, tage)
    roh = w.get("vorlauf", "")
    vorlauf = _vorlauf(art, abstand)
    if roh in {str(v) for v in VORLAUF}:
        vorlauf = int(roh)
        if abstand and vorlauf >= abstand:
            raise EingabeFehler("Erinnern: Das ist länger als der Abstand zum nächsten Mal.")
    zustaendig, person = zustaendig_pruefen(con, w.get("zustaendig", ""))
    punkte = "\n".join(zeilen_pruefen(w.get("punkte", ""), "Checkliste"))
    aufwand = w.get("aufwand") or str(a.aufwand if a else 15)
    if aufwand not in {str(k) for k in AUFWAND}:
        raise EingabeFehler("Aufwand: Bitte kurz, mittel oder länger auswählen.")
    anker = a.anker if a and ab_termin and a.ab_termin and a.faellig == faellig else faellig
    werte = {
        "name": name,
        "art": art,
        "geraet_id": g.id if g else None,
        "anzahl": anzahl,
        "einheit": einheit if anzahl else "",
        "ab_termin": ab_termin,
        "anker": (anker or heute).isoformat(),
        "faellig": faellig.isoformat() if faellig else None,
        "vorlauf": vorlauf,
        "zustaendig": "egal" if zustaendig == "beide" else zustaendig,
        "zusammen": zustaendig == "beide",
        "person_id": person,
        "notiz": text(w.get("notiz", ""), "Notiz", NOTIZ_MAX),
        "bereich_id": int(bid) if bid else None,
        "wochentage": tage,
        "monate": monate,
        "ohne_termin": ohne_termin,
        "punkte": punkte,
        "abgehakt": a.abgehakt if a and a.punkte == punkte else "",
        "aufwand": int(aufwand),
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
    SELECT a.*, COALESCE(p.name, '') AS person, COALESCE(g.name, '') AS geraet,
        COALESCE(b.name, '') AS bereich, COALESCE(b.symbol, '') AS bereich_symbol,
        COALESCE(b.pause, 0) AS bereich_pause, b.pause_bis AS bereich_pause_bis,
        (SELECT MAX(v.tag) FROM haushalt_verlauf v
         WHERE v.aufgabe_id = a.id AND v.art != 'uebersprungen') AS letzt
    FROM haushalt_aufgabe a
    LEFT JOIN person p ON p.id = a.person_id
    LEFT JOIN haushalt_geraet g ON g.id = a.geraet_id
    LEFT JOIN haushalt_bereich b ON b.id = a.bereich_id
"""


def _tag(roh: str | None) -> date | None:
    return date.fromisoformat(roh) if roh else None


def _aufgabe(z: sqlite3.Row) -> Aufgabe:
    w = {k: z[k] for k in Aufgabe.__dataclass_fields__}
    w |= {"ab_termin": bool(z["ab_termin"]), "anker": _tag(z["anker"])}
    w |= {"ohne_termin": bool(z["ohne_termin"]), "bereich_pause": bool(z["bereich_pause"])}
    w |= {"bereich_pause_bis": _tag(z["bereich_pause_bis"]), "letzt": _tag(z["letzt"])}
    if z["zusammen"]:
        w["zustaendig"] = "beide"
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


def _eintragen(con, a: Aufgabe, pid: int, tag: date, jetzt: datetime, art: str) -> None:
    """Hält im Verlauf den Stand davor fest, damit es sich zurücknehmen lässt."""
    con.execute(
        "INSERT INTO haushalt_verlauf"
        " (aufgabe_id, person_id, tag, zeit, faellig, person_vorher, art, abgehakt)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            a.id,
            pid,
            tag.isoformat(),
            _zeit(jetzt),
            a.faellig.isoformat() if a.faellig else "",
            a.person_id,
            art,
            a.abgehakt,
        ),
    )


def _weiter(con, a: Aufgabe, neu: date | None, person: int | None, jetzt: datetime) -> None:
    """Setzt den nächsten Termin, während einer Pause gleich hinter ihr Ende."""
    heute = jetzt.astimezone(TZ).date()
    grenzen = [pause(con), a.bereich_pause_bis if a.bereich_pause else None]
    bis = max((g for g in grenzen if g and g >= heute), default=None)
    if neu and bis and neu <= bis and (not a.ab_termin or a.wochentage):  # kein fester Termin
        neu = ins_fenster(bis + timedelta(days=1), a.monate, a.wochentage)
    con.execute(
        "UPDATE haushalt_aufgabe SET faellig = ?, person_id = ?, ohne_termin = 0, abgehakt = ''"
        " WHERE id = ?",
        (neu.isoformat() if neu else None, person, a.id),
    )


def erledigen(con: sqlite3.Connection, a: Aufgabe, pid: int, tag: date, jetzt: datetime) -> None:
    """Trägt es ein und setzt den nächsten Termin. Danach ist beim Wechsel die nächste Person dran,
    gezählt ab der, die es wirklich gemacht hat. Die Checkliste beginnt von vorn."""
    if not a.offen:
        return
    letzter = con.execute(
        "SELECT MAX(tag) FROM haushalt_verlauf WHERE aufgabe_id = ?", (a.id,)
    ).fetchone()[0]
    _eintragen(con, a, pid, tag, jetzt, "zusammen" if a.zustaendig == "beide" else "erledigt")
    if letzter and tag.isoformat() < letzter:
        return  # älteres Mal nachgetragen, der Termin steht schon richtig
    person = a.person_id
    if a.zustaendig == "wechsel":
        ids = [p.id for p in personen.alle(con)]
        person = ids[(ids.index(pid) + 1) % len(ids)] if pid in ids else person
    _weiter(con, a, naechster(a, tag), person, jetzt)


def ueberspringen(con: sqlite3.Connection, a: Aufgabe, pid: int, jetzt: datetime) -> bool:
    """Dieses eine Mal fällt aus. Es zählt nicht als erledigt und wer dran ist, bleibt dran."""
    if not (a.faellig and a.anzahl):
        return False
    heute = jetzt.astimezone(TZ).date()
    _eintragen(con, a, pid, heute, jetzt, "uebersprungen")
    _weiter(con, a, naechster(a, max(heute, a.faellig)), a.person_id, jetzt)
    return True


def punkt_setzen(con: sqlite3.Connection, a: Aufgabe, nr: int) -> None:
    """Hakt einen Unterpunkt ab oder nimmt den Haken wieder weg."""
    if not 0 <= nr < len(a.liste):
        return
    fertig = {i for i, _, ja in a.liste if ja} ^ {nr}
    abgehakt = ",".join(map(str, sorted(fertig)))
    con.execute("UPDATE haushalt_aufgabe SET abgehakt = ? WHERE id = ?", (abgehakt, a.id))


def verschieben(con: sqlite3.Connection, a: Aufgabe, tage: int, heute: date) -> date:
    ziel = max(a.faellig, heute) + timedelta(days=tage)
    con.execute("UPDATE haushalt_aufgabe SET faellig = ? WHERE id = ?", (ziel.isoformat(), a.id))
    return ziel


VERTEILEN_AB = 4  # so viel Liegengebliebenes, dann gibt es das Angebot zum Verteilen


def liegen_geblieben(con: sqlite3.Connection, heute: date) -> list[Aufgabe]:
    offen = [a for a in aufgaben(con) if a.faellig and a.faellig < heute and not a.ruht(heute)]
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


# --- Bereiche ----------------------------------------------------------------------------------


def _bereich(z: sqlite3.Row) -> Bereich:
    w = {k: z[k] for k in Bereich.__dataclass_fields__}
    return Bereich(**{**w, "pause": bool(z["pause"]), "pause_bis": _tag(z["pause_bis"])})


def bereiche(con: sqlite3.Connection) -> list[Bereich]:
    return [_bereich(z) for z in con.execute("SELECT * FROM haushalt_bereich ORDER BY stelle, id")]


def bereich(con: sqlite3.Connection, bid: int) -> Bereich | None:
    z = con.execute("SELECT * FROM haushalt_bereich WHERE id = ?", (bid,)).fetchone()
    return _bereich(z) if z else None


def _bereich_pruefen(con, name: str, symbol: str, ausser: int = 0) -> tuple[str, str]:
    name = name_pruefen(name)
    if any(b.name.casefold() == name.casefold() and b.id != ausser for b in bereiche(con)):
        raise EingabeFehler(f"Den Bereich „{name}“ gibt es schon.")
    if symbol and symbol not in SYMBOLE:
        raise EingabeFehler("Bitte ein Symbol aus der Auswahl nehmen.")
    return name, symbol


def bereich_anlegen(con: sqlite3.Connection, name: str, symbol: str = "") -> int:
    """Ohne Symbol bekommt ein üblicher Bereich seines, jeder andere das Haus."""
    name, symbol = _bereich_pruefen(con, name, symbol)
    alle = bereiche(con)
    if len(alle) >= BEREICHE_MAX:
        raise EingabeFehler(f"Mehr als {BEREICHE_MAX} Bereiche gehen nicht.")
    ueblich = {k.casefold(): v for k, v in UEBLICH.items()}
    werte = {
        "name": name,
        "symbol": symbol or ueblich.get(name.casefold(), "haus"),
        "stelle": max((b.stelle for b in alle), default=0) + 1,
    }
    return _anlegen(con, "haushalt_bereich", werte)


def bereich_aendern(con: sqlite3.Connection, b: Bereich, name: str, symbol: str) -> None:
    name, symbol = _bereich_pruefen(con, name, symbol, b.id)
    _aendern(con, "haushalt_bereich", b.id, {"name": name, "symbol": symbol or b.symbol})


def bereich_schieben(con: sqlite3.Connection, b: Bereich, vor: bool) -> None:
    """Tauscht den Platz mit dem Nachbarn."""
    ids = [x.id for x in bereiche(con)]
    i = ids.index(b.id)
    j = max(0, i - 1) if vor else min(len(ids) - 1, i + 1)
    ids[i], ids[j] = ids[j], ids[i]
    for stelle, bid in enumerate(ids, 1):
        con.execute("UPDATE haushalt_bereich SET stelle = ? WHERE id = ?", (stelle, bid))


def bereich_entfernen(con: sqlite3.Connection, bid: int) -> None:
    """Die Aufgaben bleiben, nur ohne Bereich."""
    con.execute("DELETE FROM haushalt_bereich WHERE id = ?", (bid,))


def bereich_zu(con: sqlite3.Connection, name: str) -> int:
    """Der Bereich mit diesem Namen. Fehlt er, entsteht er."""
    for b in bereiche(con):
        if b.name.casefold() == name.casefold():
            return b.id
    return bereich_anlegen(con, name)


def staende(con: sqlite3.Connection, heute: date) -> list[Stand]:
    """Je Bereich, wie es steht. Am Ende ohne Kennung, was zu keinem Bereich gehört."""
    je: dict[int | None, list[Aufgabe]] = {}
    for a in aufgaben(con):
        je.setdefault(a.bereich_id, []).append(a)
    alle = bereiche(con)
    if None in je:
        alle.append(Bereich(0, "Ohne Bereich", "mehr", 0))
    out = []
    for b in alle:
        offen = [a for a in je.get(b.id or None, []) if a.offen]
        mit = [a for a in offen if a.faellig]
        teile = [s for a in mit if (s := a.frische(heute)) is not None]
        out.append(
            Stand(
                b,
                len(offen),
                sum(a.faellig < heute for a in mit),
                sum(a.faellig == heute for a in mit),
                mit[0] if mit else None,
                sum(teile) // len(teile) if teile else None,
                b.ruht(heute),
            )
        )
    return out


def fuellen(con: sqlite3.Connection, b: Bereich, w: dict[str, str], heute: date) -> int:
    """Mehrere Aufgaben auf einmal: angekreuzte Vorschläge und eine je Zeile, mit gemeinsamem
    Rhythmus. Die ersten Termine verteilen sich. Was es im Bereich schon gibt, entsteht nicht
    noch einmal."""
    takt = w.get("takt", "1-wochen")
    if takt not in TAKTE:
        raise EingabeFehler("Bitte einen Rhythmus auswählen.")
    anzahl, einheit, _ = TAKTE[takt]
    zustaendig = w.get("zustaendig", "egal")
    leute = [p.id for p in personen.alle(con)]
    wechsel = zustaendig == "wechsel" and len(leute) > 1
    if not wechsel:
        zustaendig = "egal" if zustaendig == "wechsel" else zustaendig
        zustaendig_pruefen(con, zustaendig)
    da = {a.name.casefold() for a in aufgaben(con) if a.bereich_id == b.id}
    namen = list(dict.fromkeys(zeilen_pruefen(w.get("aufgaben", ""), "Aufgaben")))
    namen = [n for n in namen if n.casefold() not in da]
    gewaehlt = [v for v in bereich_vorschlaege(con, b) if w.get(f"v-{v.kennung}")]
    if not namen and not gewaehlt:
        raise EingabeFehler("Bitte mindestens eine Aufgabe eintragen oder ankreuzen.")
    spanne = min(anzahl * EINHEITEN[einheit][0], 28) if anzahl else 0
    for i, name in enumerate(namen):
        wer = f"wechsel-{leute[i % len(leute)]}" if wechsel else zustaendig
        termin = heute + timedelta(days=i * spanne // len(namen))
        if len(namen) == 1 and anzahl:  # im Blatt kommt eine nach der anderen
            termin = min(_versetzt(spanne, len(da), heute), heute + timedelta(days=spanne - 1))
        werte = {"name": name, "anzahl": str(anzahl), "einheit": einheit, "zustaendig": wer}
        werte |= {"faellig": termin.isoformat() if anzahl else "", "bereich": str(b.id)}
        aufgabe_speichern(con, None, werte, heute)
    for i, v in enumerate(gewaehlt):
        wer = f"wechsel-{leute[i % len(leute)]}" if wechsel else zustaendig
        _aus_vorschlag(con, v, _erster_termin(v, i, heute), wer, b.id, heute)
    return len(namen) + len(gewaehlt)


def einsortierbar(con: sqlite3.Connection) -> dict[int, str]:
    """Aufgaben ohne Bereich, deren Bereich sich aus Vorschlag oder Auto ergibt."""
    gruppen = {v.kennung: v.gruppe for v in VORSCHLAEGE}
    autos = {g.id for g in geraete(con) if g.art == "auto"}
    out = {}
    for a in aufgaben(con):
        ziel = gruppen.get(a.vorlage) or (AUTO if a.geraet_id in autos else "")
        if a.bereich_id is None and ziel:
            out[a.id] = ziel
    return out


def einsortieren(con: sqlite3.Connection) -> int:
    passend = einsortierbar(con)
    for aid, name in passend.items():
        con.execute(
            "UPDATE haushalt_aufgabe SET bereich_id = ? WHERE id = ?", (bereich_zu(con, name), aid)
        )
    return len(passend)


# --- Pause -------------------------------------------------------------------------------------
#
# Während einer Pause steht nichts unter „Steht an“ und nichts in der Nachricht am Morgen.
# Was im Rhythmus ab dem Erledigen oder an festen Wochentagen läuft, rückt beim Beginn hinter das
# Ende und verteilt sich dort auf sieben Tage. Feste Termine wie der TÜV bleiben, wo sie sind.

PAUSE_MAX = timedelta(days=366)


def pause(con: sqlite3.Connection) -> date | None:
    """Letzter Tag der Pause im ganzen Haushalt. Liegt er zurück, ist sie vorbei."""
    return _tag(einstellungen.lesen(con, "haushalt_pause", ""))


def _beweglich(a: Aufgabe) -> bool:
    return bool(a.faellig) and not a.fest


def _setzen(con: sqlite3.Connection, a: Aufgabe, ziel: date) -> None:
    con.execute("UPDATE haushalt_aufgabe SET faellig = ? WHERE id = ?", (ziel.isoformat(), a.id))


def _verteilt(liste: list[Aufgabe], ab: date) -> list[tuple[Aufgabe, date]]:
    """Das Älteste zuerst über sieben Tage. Feste Wochentage nehmen ihren nächsten Tag."""
    fest = [a for a in liste if a.wochentage]
    frei = sorted((a for a in liste if not a.wochentage), key=lambda a: (a.faellig, a.id))
    tage = [(a, ab + timedelta(days=i * 7 // len(frei))) for i, a in enumerate(frei)]
    tage += [(a, ab) for a in fest]
    return [(a, ins_fenster(t, a.monate, a.wochentage)) for a, t in tage]


def _pause_beginnen(con: sqlite3.Connection, betroffen: list[Aufgabe], bis: date) -> None:
    """Merkt sich die alten Termine, falls die Pause früher endet."""
    vorher = einstellungen.lesen(con, "haushalt_pause_vorher", {})
    offen = [a for a in betroffen if _beweglich(a) and a.faellig <= bis]
    for a, ziel in _verteilt(offen, bis + timedelta(days=1)):
        alt = vorher.get(str(a.id))
        war = alt[0] if alt and alt[1] == a.faellig.isoformat() else a.faellig.isoformat()
        vorher[str(a.id)] = [war, ziel.isoformat()]
        _setzen(con, a, ziel)
    einstellungen.setzen(con, "haushalt_pause_vorher", vorher)


def _pause_beenden(con: sqlite3.Connection, bid: int | None, heute: date) -> None:
    """Holt die alten Termine zurück und verteilt, was inzwischen liegen geblieben ist."""
    vorher = einstellungen.lesen(con, "haushalt_pause_vorher", {})
    for a in aufgaben(con):
        if bid is None or a.bereich_id == bid:
            alt = vorher.pop(str(a.id), None)
            if alt and a.faellig and a.faellig.isoformat() == alt[1]:
                _setzen(con, a, date.fromisoformat(alt[0]))
    einstellungen.setzen(con, "haushalt_pause_vorher", vorher)
    liegt = [
        a
        for a in aufgaben(con)
        if (bid is None or a.bereich_id == bid) and _beweglich(a) and a.faellig < heute
    ]
    for a, ziel in _verteilt(liegt, heute):
        _setzen(con, a, ziel)


def _pause_bis(roh: str, heute: date, pflicht: bool) -> date | None:
    bis = tag_pruefen(roh, "Pause bis", pflicht)
    if bis and bis < heute:
        raise EingabeFehler("Pause bis: Das Datum liegt in der Vergangenheit.")
    if bis and bis > heute + PAUSE_MAX:
        raise EingabeFehler("Pause bis: höchstens ein Jahr.")
    return bis


def pause_setzen(con: sqlite3.Connection, roh: str, heute: date) -> date:
    """Der ganze Haushalt ruht bis einschließlich zu diesem Tag."""
    bis = _pause_bis(roh, heute, pflicht=True)
    if (alt := pause(con)) and alt >= heute:
        _pause_beenden(con, None, heute)
    einstellungen.setzen(con, "haushalt_pause", bis.isoformat())
    _pause_beginnen(con, aufgaben(con), bis)
    return bis


def pause_beenden(con: sqlite3.Connection, heute: date) -> None:
    if (alt := pause(con)) and alt >= heute:
        _pause_beenden(con, None, heute)
    einstellungen.setzen(con, "haushalt_pause", "")


def bereich_pause(con: sqlite3.Connection, b: Bereich, roh: str, heute: date) -> None:
    """Ohne Datum ruht der Bereich, bis ihn jemand fortsetzt."""
    bis = _pause_bis(roh, heute, pflicht=False)
    if b.ruht(heute):
        _pause_beenden(con, b.id, heute)
    werte = {"pause": True, "pause_bis": bis.isoformat() if bis else None}
    _aendern(con, "haushalt_bereich", b.id, werte)
    if bis:
        _pause_beginnen(con, [a for a in aufgaben(con) if a.bereich_id == b.id], bis)


def bereich_fortsetzen(con: sqlite3.Connection, b: Bereich, heute: date) -> None:
    _aendern(con, "haushalt_bereich", b.id, {"pause": False, "pause_bis": None})
    if b.ruht(heute):
        _pause_beenden(con, b.id, heute)


# --- Wie viel am Tag? --------------------------------------------------------------------------


def budget(con: sqlite3.Connection, pid: int | None) -> int:
    """Minuten am Tag, 0: keine Grenze."""
    wert = einstellungen.lesen(con, f"haushalt_budget_{pid}", 0) if pid else 0
    return wert if wert in BUDGETS else 0


def budget_setzen(con: sqlite3.Connection, pid: int, roh: str) -> None:
    if roh not in {str(k) for k in BUDGETS}:
        raise EingabeFehler("Bitte auswählen, wie viel am Tag.")
    einstellungen.setzen(con, f"haushalt_budget_{pid}", int(roh))


def kann_warten(con: sqlite3.Connection, pid: int | None, heute: date) -> set[int]:
    """Was heute für diese Person nicht mehr in die gewählte Menge passt.

    Feste Termine und feste Wochentage warten nie. Vom Rest kommt das Dringendste zuerst, bis
    die Menge voll ist. Was die Person heute schon erledigt hat, zählt mit: So rückt nichts nach
    und die Auswahl bleibt über den Tag dieselbe. Ist noch nichts getan, steht mindestens eine
    Aufgabe da.
    """
    grenze = budget(con, pid)
    if not grenze:
        return set()
    getan = con.execute(
        "SELECT COALESCE(SUM(a.aufwand), 0) FROM haushalt_verlauf v"
        " JOIN haushalt_aufgabe a ON a.id = v.aufgabe_id"
        " WHERE v.tag = ? AND v.person_id = ? AND v.art != 'uebersprungen'",
        (heute.isoformat(), pid),
    ).fetchone()[0]
    ruhe = pause(con)
    offen = [
        a
        for a in aufgaben(con)
        if a.faellig and a.faellig <= heute and not (a.fest or a.wochentage) and a.fuer(pid)
        if not a.ruht(heute, ruhe)
    ]
    # am dringendsten ist, was gemessen am eigenen Rhythmus am längsten liegt
    offen.sort(key=lambda a: (-(heute - a.faellig).days / a.abstand, a.faellig, a.id))
    summe, warten = getan, set()
    for i, a in enumerate(offen):
        summe += a.aufwand
        if summe > grenze and not (i == 0 and not getan):
            warten = {x.id for x in offen[i:]}
            break
    return warten


def heute_offen(con: sqlite3.Connection, pid: int, heute: date) -> int:
    """So viele stehen unter „Heute“, ohne was warten kann."""
    ruhe, warten = pause(con), kann_warten(con, pid, heute)
    return sum(
        bool(a.faellig and a.faellig <= heute and a.id not in warten and not a.ruht(heute, ruhe))
        for a in aufgaben(con)
    )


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
    """Für eine Aufgabe alles, sonst nur, was wirklich erledigt wurde."""
    zeilen = con.execute(
        f"{_VERLAUF} WHERE v.aufgabe_id = ? OR (? IS NULL AND v.art != 'uebersprungen')"
        " ORDER BY v.tag DESC, v.id DESC LIMIT ?",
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
        "UPDATE haushalt_aufgabe SET faellig = ?, person_id = ?, ohne_termin = ?, abgehakt = ?"
        " WHERE id = ?",
        (
            z["faellig"] or None,
            z["person_vorher"],
            not z["faellig"],
            z["abgehakt"],
            z["aufgabe_id"],
        ),
    )
    con.execute("DELETE FROM haushalt_verlauf WHERE id = ?", (vid,))
    return True


def _eben(con: sqlite3.Connection, jetzt: datetime) -> dict[int, Eintrag]:
    """Je Aufgabe der Eintrag der letzten Minuten: Er lässt sich noch zurücknehmen."""
    frisch = con.execute(
        f"{_VERLAUF} WHERE v.zeit >= ? ORDER BY v.id", (_zeit(jetzt - RUECKGAENGIG),)
    )
    return {z["aufgabe_id"]: _eintrag(z) for z in frisch}


def _zeile(a: Aufgabe, eben: dict[int, Eintrag]) -> Zeile:
    if (e := eben.get(a.id)) and e.id:
        return Zeile(a, e.faellig, e.id, e.art == "uebersprungen")
    return Zeile(a, a.faellig)


def zeilen(con: sqlite3.Connection, jetzt: datetime) -> list[Zeile]:
    """Alles Offene nach Termin. Gerade Erledigtes bleibt kurz an seinem Platz. Was ohne Termin
    ist oder in einem Bereich mit Pause liegt, steht nur im Bereich."""
    eben, heute = _eben(con, jetzt), jetzt.astimezone(TZ).date()
    out = [_zeile(a, eben) for a in aufgaben(con)]
    out = [z for z in out if z.faellig and (z.eintrag or not z.a.ruht(heute))]
    return sorted(out, key=lambda z: (z.faellig, z.a.id))


def bereich_zeilen(con: sqlite3.Connection, bid: int | None, jetzt: datetime) -> list[Zeile]:
    """Alles in einem Bereich: nach Termin, dann ohne Termin, Erledigtes am Ende."""
    eben = _eben(con, jetzt)
    out = [_zeile(a, eben) for a in aufgaben(con) if a.bereich_id == bid]
    fern = date.max
    return sorted(
        out,
        key=lambda z: (not (z.eintrag or z.a.offen), z.faellig or fern, z.a.name.casefold()),
    )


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
    gruppe: str  # so heißt der Bereich, in den die Aufgabe kommt
    name: str
    art: str
    anzahl: int
    einheit: str
    monat_tag: tuple[int, int] | None = None  # gehört in diese Jahreszeit
    datum: str = ""  # so heißt das Feld, wenn nur ihr das Datum kennt
    vorgabe: bool = False  # am Anfang schon angekreuzt
    vorlauf: int | None = None  # Tage vorher melden, sonst passend zur Art
    monate: str = ""  # nur in diesen Monaten
    spaeter: bool = False  # steht nicht in der ersten Auswahl, die soll kurz bleiben

    @property
    def aufwand(self) -> int:
        return 5 if self.kennung in _KURZ else 30 if self.kennung in _LAENGER else 15

    @property
    def rhythmus(self) -> str:
        takt = _takt(self.anzahl, self.einheit)
        if self.monate:
            return f"{takt}, {monate_text(self.monate)}"
        return f"{takt}, im {MONATE[self.monat_tag[0] - 1]}" if self.monat_tag else takt


AUTO = "Auto"
_KURZ = frozenset(
    [
        "sieb",
        "rauchmelder",
        "fi",
        "druck",
        "ertrag",
        "reifendruck",
        "giessen",
        "pflanzen",
        "napf",
        "handtuecher",
        "wasserhahn",
        "wasserfilter",
        "zaehler",
        "matratze",
    ]
)
_LAENGER = frozenset(
    [
        "bad",
        "wischen",
        "fenster",
        "backofen",
        "rasen",
        "hecke",
        "dachrinne",
        "steuer",
        "winterreifen",
        "sommerreifen",
    ]
)
_WOHNUNG, _TECHNIK, _KUECHE = "Ganze Wohnung", "Haus und Technik", "Küche"
_SPAETER = {"spaeter": True}
VORSCHLAEGE = tuple(
    Vorschlag(*v[:6], **(v[6] if len(v) > 6 else {}))
    for v in (
        ("staubsaugen", _WOHNUNG, "Staubsaugen", "putzen", 1, "wochen", {"vorgabe": True}),
        ("wischen", _WOHNUNG, "Böden wischen", "putzen", 2, "wochen"),
        ("staub", _WOHNUNG, "Staub wischen", "putzen", 2, "wochen"),
        ("fenster", _WOHNUNG, "Fenster putzen", "putzen", 3, "monate"),
        ("bad", "Bad", "Bad putzen", "putzen", 1, "wochen", {"vorgabe": True}),
        ("dusche", "Bad", "Dusche und Armaturen entkalken", "putzen", 1, "monate", _SPAETER),
        ("abfluss", "Bad", "Abflüsse reinigen", "wartung", 3, "monate", _SPAETER),
        (
            "bettwaesche",
            "Schlafzimmer",
            "Bettwäsche wechseln",
            "putzen",
            2,
            "wochen",
            {"vorgabe": True},
        ),
        ("matratze", "Schlafzimmer", "Matratze wenden", "wartung", 6, "monate", _SPAETER),
        ("kuehlschrank", _KUECHE, "Kühlschrank auswischen", "putzen", 2, "monate"),
        ("sieb", _KUECHE, "Sieb der Spülmaschine reinigen", "wartung", 1, "monate"),
        ("dunstabzug", _KUECHE, "Fettfilter der Dunstabzugshaube reinigen", "wartung", 2, "monate"),
        ("entkalken", _KUECHE, "Kaffeemaschine und Wasserkocher entkalken", "wartung", 2, "monate"),
        ("backofen", _KUECHE, "Backofen reinigen", "putzen", 3, "monate"),
        ("handtuecher", "Wäsche", "Handtücher wechseln", "putzen", 1, "wochen", _SPAETER),
        (
            "waschmaschine",
            "Wäsche",
            "Waschmaschine und Flusensieb reinigen",
            "wartung",
            3,
            "monate",
        ),
        ("rauchmelder", _TECHNIK, "Rauchmelder testen", "wartung", 1, "jahre", {"vorgabe": True}),
        ("fi", _TECHNIK, "FI-Schalter mit der Prüftaste testen", "wartung", 6, "monate"),
        ("wasserfilter", _TECHNIK, "Wasserfilter am Hausanschluss spülen", "wartung", 2, "monate"),
        (
            "dachrinne",
            _TECHNIK,
            "Dachrinne und Abläufe reinigen",
            "wartung",
            1,
            "jahre",
            {"monat_tag": (11, 15)},
        ),
        (
            "heizung",
            _TECHNIK,
            "Heizung warten lassen",
            "wartung",
            1,
            "jahre",
            {"monat_tag": (9, 1), "vorgabe": True, "vorlauf": 30},
        ),
        ("druck", _TECHNIK, "Heizungsdruck prüfen", "wartung", 3, "monate"),
        ("ertrag", _TECHNIK, "Photovoltaik: Ertrag und Meldungen ansehen", "wartung", 1, "monate"),
        (
            "module",
            _TECHNIK,
            "Photovoltaik: Module und Kabel ansehen",
            "wartung",
            1,
            "jahre",
            {"monat_tag": (4, 1)},
        ),
        (
            "wasserhahn",
            "Garten",
            "Wasserhahn draußen abstellen",
            "wartung",
            1,
            "jahre",
            {"monat_tag": (11, 1)},
        ),
        ("rasen", "Garten", "Rasen mähen", "putzen", 1, "wochen", _SPAETER | {"monate": "4-10"}),
        ("giessen", "Garten", "Gießen", "putzen", 2, "tage", _SPAETER | {"monate": "5-9"}),
        (
            "hecke",
            "Garten",
            "Hecke schneiden",
            "wartung",
            1,
            "jahre",
            _SPAETER | {"monat_tag": (10, 1)},
        ),
        ("pflanzen", "Wohnzimmer", "Pflanzen gießen", "putzen", 1, "wochen", _SPAETER),
        ("polster", "Wohnzimmer", "Polster absaugen", "putzen", 1, "monate", _SPAETER),
        ("napf", "Haustier", "Näpfe gründlich reinigen", "putzen", 1, "wochen", _SPAETER),
        (
            "schlafplatz",
            "Haustier",
            "Decken und Schlafplatz waschen",
            "putzen",
            1,
            "monate",
            _SPAETER,
        ),
        ("tierarzt", "Haustier", "Impfung und Tierarzt", "erinnerung", 1, "jahre", _SPAETER),
        ("ablage", "Papierkram", "Post und Ablage durchgehen", "putzen", 2, "wochen", _SPAETER),
        (
            "zaehler",
            "Papierkram",
            "Zählerstände ablesen",
            "erinnerung",
            1,
            "jahre",
            _SPAETER | {"monat_tag": (12, 30)},
        ),
        (
            "steuer",
            "Papierkram",
            "Steuererklärung abgeben",
            "erinnerung",
            1,
            "jahre",
            _SPAETER | {"monat_tag": (5, 1), "vorlauf": 30},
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


def bereich_vorschlaege(con: sqlite3.Connection, b: Bereich) -> list[Vorschlag]:
    """Was zu einem Bereich mit diesem Namen passt. Beim Auto gehören sie zum Fahrzeug."""
    name = b.name.casefold()
    return [v for v in vorschlaege(con) if v.gruppe.casefold() == name and v.gruppe != AUTO]


def _aus_vorschlag(con, v: Vorschlag, faellig: date, wer: str, bid: int, heute: date, auto=None):
    werte = {
        "name": v.name,
        "art": v.art,
        "anzahl": str(v.anzahl),
        "einheit": v.einheit,
        "faellig": faellig.isoformat(),
        "zaehlt": "termin" if v.monat_tag or v.kennung == "tuev" else "erledigen",
        "zustaendig": wer,
        "vorlauf": "" if v.vorlauf is None else str(v.vorlauf),
        "geraet": str(auto) if auto else "",
        "bereich": str(bid),
        "monate": v.monate,
        "aufwand": str(v.aufwand),
    }
    aid = aufgabe_speichern(con, None, werte, heute)
    con.execute("UPDATE haushalt_aufgabe SET vorlage = ? WHERE id = ?", (v.kennung, aid))


def _erster_termin(v: Vorschlag, stelle: int, heute: date) -> date:
    """Verteilt den Anfang, damit nicht alles am selben Tag ansteht. Das Erste ist gleich dran."""
    if v.monat_tag:
        t = date(heute.year, *v.monat_tag)
        return t if t >= heute else t.replace(year=t.year + 1)
    return _versetzt(v.anzahl * EINHEITEN[v.einheit][0], stelle, heute)


def _versetzt(abstand: int, stelle: int, heute: date) -> date:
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
        wer = f"wechsel-{leute[i % len(leute)]}" if wechsel else "egal"
        bid = bereich_zu(con, v.gruppe)  # der passende Bereich entsteht von selbst
        _aus_vorschlag(con, v, faellig, wer, bid, heute, auto if v.gruppe == AUTO else None)
    return len(gewaehlt)


# --- Nachricht am Morgen -----------------------------------------------------------------------

UHR = "07:00"
RUECKBLICK_UHR = "18:00"  # sonntags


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
    *,
    essen: bool = False,
    morgens: bool = True,
    rueckblick: bool = False,
    rueckblick_uhr: str = RUECKBLICK_UHR,
) -> None:
    """`jetzt` in Ortszeit. Ist die Uhrzeit heute schon vorbei, beginnt es morgen, der Rückblick
    am nächsten Sonntag.
    `adresse` öffnet sich beim Antippen der Nachricht."""
    if handy and not re.fullmatch(r"mobile_app_[a-z0-9_]{1,80}", handy):
        raise EingabeFehler("Dieses Handy gibt es nicht.")
    if not all(re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", u) for u in (uhr, rueckblick_uhr)):
        raise EingabeFehler("Bitte eine Uhrzeit wie 07:00 eingeben.")
    einstellungen.setzen(
        con,
        f"haushalt_nachricht_{pid}",
        {
            "handy": handy,
            "uhr": uhr,
            "lernen": lernen,
            "essen": essen,
            "adresse": adresse,
            "morgens": morgens,
            "rueckblick": rueckblick,
            "rueckblick_uhr": rueckblick_uhr,
        },
    )
    if time.fromisoformat(uhr) <= jetzt.time():
        gemeldet_setzen(con, pid, jetzt.date())
    if jetzt.weekday() == 6 and time.fromisoformat(rueckblick_uhr) <= jetzt.time():
        gemeldet_setzen(con, pid, jetzt.date(), "rueckblick")


def gemeldet(con: sqlite3.Connection, pid: int, was: str = "gemeldet") -> str:
    """Wann zuletzt. `was` ist „gemeldet“ für die am Morgen oder „rueckblick“."""
    return einstellungen.lesen(con, f"haushalt_{was}_{pid}", "")


def gemeldet_setzen(con: sqlite3.Connection, pid: int, tag: date, was: str = "gemeldet") -> None:
    einstellungen.setzen(con, f"haushalt_{was}_{pid}", tag.isoformat())


def faelliges(con: sqlite3.Connection, pid: int, heute: date) -> list[str]:
    """Was für diese Person fällig ist; Vorwarnungen nur an ihrem ersten Tag. In einer Pause
    kommt zu Aufgaben nichts."""
    out, ruhe, warten = [], pause(con), kann_warten(con, pid, heute)
    for a in aufgaben(con):
        if a.faellig is None or not a.fuer(pid) or a.ruht(heute, ruhe) or a.id in warten:
            continue
        if a.faellig <= heute or a.faellig - timedelta(days=a.vorlauf) == heute:
            zusatz = [a.geraet, a.wer if a.zustaendig == "beide" else ""]
            zusatz.append(wann(a.faellig, heute) if a.faellig != heute else "")
            zusatz = ", ".join(filter(None, zusatz))
            out.append(f"{a.name} ({zusatz})" if zusatz else a.name)
    return out + [
        f"Garantie endet {wann(g.garantie, heute)}: {g.name}"
        for g in _garantien(con, heute)
        if g.garantie in (heute, heute + GARANTIE_VORLAUF)
    ]


# --- Startseite und Suche ----------------------------------------------------------------------


def _anstehend(con: sqlite3.Connection, heute: date) -> list[anstehend.Punkt]:
    out, ruhe, warten = [], pause(con), kann_warten(con, anstehend.PERSON.get(), heute)
    for z in zeilen(con, datetime.now(UTC)):
        a = z.a
        still = a.ruht(heute, ruhe) or a.id in warten
        if z.faellig - timedelta(days=a.vorlauf) > heute or (not z.eintrag and still):
            continue
        ziel = f"/haushalt/aufgaben/{a.id}"
        text = "übersprungen" if z.uebersprungen else "erledigt"
        p = anstehend.Punkt(z.faellig, a.name, text, ziel, a.symbol)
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
            wann(a.faellig, heute) if a.faellig else "ohne Termin" if a.offen else "erledigt",
            f"/haushalt/aufgaben/{a.id}",
            "Haushalt",
        )
        for a in aufgaben(con)
        if begriff in f"{a.name}\n{a.notiz}\n{a.punkte}".casefold()
    ]
    out += [
        suche.Treffer(b.name, "Bereich", f"/haushalt/bereiche/{b.id}", "Haushalt")
        for b in bereiche(con)
        if begriff in b.name.casefold()
    ]
    return out + [
        suche.Treffer(g.name, GERAETE[g.art][0], f"/haushalt/geraete/{g.id}", "Haushalt")
        for g in geraete(con)
        if begriff in f"{g.name}\n{g.notiz}".casefold()
    ]


anstehend.QUELLEN["haushalt"] = _anstehend
suche.QUELLEN["haushalt"] = _suche
