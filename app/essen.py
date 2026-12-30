"""Essen: Rezepte, Wochenplan mit einem Gericht je Tag und der Einkauf daraus."""

from __future__ import annotations

import re
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, timedelta

from app import einstellungen, essen_kategorien, suche
from app import zutaten as zt
from app.dienste.abruf import DienstFehler
from app.einstellungen import EingabeFehler, adresse_pruefen
from app.essen_kategorien import Kategorie
from app.rezeptseite import (
    MINUTEN_MAX,
    NAME_MAX,
    PORTIONEN_MAX,
    SCHRITT_MAX,
    SCHRITTE_MAX,
    ZEILE_MAX,
    ZUTATEN_MAX,
    zeilen,
)
from app.zutaten import Zutat

NORMAL = 2  # so viele Portionen, wenn niemand etwas anderes sagt
KURZ_MINUTEN = 30
LANGE_TAGE = 60
TEXT_MAX = 80
EINHEIT_MAX = 40
STUECK_MAX = 200  # so viele Stücke darf ein Rezept ergeben
VIELFACHES_MAX = 10
DAZU_MAX = 5  # je Tag, neben dem Gericht
KEIN_KOCHEN = "Wir kochen nicht"
TAGE = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


@dataclass(frozen=True)
class Rezept:
    id: int
    name: str
    portionen: int
    minuten: int | None
    vegetarisch: bool
    zutaten: str
    anleitung: str
    link: str
    bild: str = ""  # Marke des Bildes
    zuletzt: date | None = None
    einheit: str = ""  # leer: Portionen
    kategorien: tuple[Kategorie, ...] = ()

    @property
    def schritte(self) -> list[str]:
        return self.anleitung.splitlines()

    def fuer(self, portionen: int) -> list[Zutat]:
        return [z.mal(portionen / self.portionen) for z in zt.liste(self.zutaten)]

    @property
    def original(self) -> bool:
        """Gebackenes wird nicht von selbst umgerechnet, eine halbe Springform gibt es nicht."""
        return bool(self.einheit) or any(k.original for k in self.kategorien)

    @property
    def normal(self) -> int:
        return self.portionen if self.original else NORMAL

    @property
    def hoechstens(self) -> int:
        return self.portionen * VIELFACHES_MAX if self.einheit else PORTIONEN_MAX

    @property
    def schritt(self) -> int:
        """Um so viel ändern Plus und Minus die Menge."""
        return self.portionen if self.einheit else 1

    @property
    def fuer_die_woche(self) -> bool:
        return not self.kategorien or any(k.woche for k in self.kategorien)

    def begrenzt(self, menge: int | None) -> int:
        return self.normal if menge is None else min(max(menge, 1), self.hoechstens)

    def menge(self, anzahl: int | None = None) -> str:
        anzahl = self.portionen if anzahl is None else anzahl
        return menge_text(anzahl, self.einheit, self.portionen > 1)


@dataclass(frozen=True)
class Gericht:
    tag: date
    portionen: int
    text: str = ""
    rezept: Rezept | None = None

    @property
    def name(self) -> str:
        return self.rezept.name if self.rezept else self.text

    @property
    def menge(self) -> str:
        return self.rezept.menge(self.portionen) if self.rezept else ""


# --- Mengen ------------------------------------------------------------------------------------

_FORMEN = {  # Einzahl → Mehrzahl
    "Stück": "Stücke",
    "Blech": "Bleche",
    "Brot": "Brote",
    "Brötchen": "Brötchen",
    "Glas": "Gläser",
    "Keks": "Kekse",
    "Muffin": "Muffins",
    "Kuchen": "Kuchen",
    "Torte": "Torten",
    "Springform": "Springformen",
    "Kastenform": "Kastenformen",
    "Liter": "Liter",
}
_EINZAHL = {v: k for k, v in _FORMEN.items()}
_PORTION = re.compile(r"(?:portion|person|servings?$)", re.IGNORECASE)


def menge_text(anzahl: int, einheit: str = "", mehrzahl: bool = False) -> str:
    """„4 Portionen“, „12 Stücke“, „2 Springformen 26 cm“. Unbekanntes bleibt, wie es dasteht
    (`mehrzahl`: „40 Taler“), oder wird zu „2 × Backrahmen“."""
    if not einheit:
        return f"{anzahl} {'Portion' if anzahl == 1 else 'Portionen'}"
    erstes, _, rest = einheit.partition(" ")
    wort = _EINZAHL.get(erstes, erstes)
    if wort in _FORMEN:
        text = f"{anzahl} {wort if anzahl == 1 else _FORMEN[wort]}"
        return f"{text} {rest}" if rest else text
    return f"{anzahl} {einheit}" if anzahl == 1 or mehrzahl else f"{anzahl} × {einheit}"


def einheit_pruefen(roh: str) -> str:
    text = " ".join(roh.split())
    if len(text) > EINHEIT_MAX or not text.isprintable() or text[:1].isdigit():
        raise EingabeFehler(
            f"Einheit: bitte höchstens {EINHEIT_MAX} Zeichen, zum Beispiel „Stücke“."
        )
    return "" if _PORTION.match(text) else text


def menge_lesen(text: str) -> tuple[int, str] | None:
    """„1 Springform (26 cm)“, „ca. 12 Stück“, „ein Blech“ als Zahl und Einheit."""
    t = " ".join(re.sub(r"[()]", " ", text).split())
    t = re.sub(r"^(?:für|ergibt|reicht für|ca\.?|etwa|circa)\s+", "", t, flags=re.IGNORECASE)
    t = re.sub(r"^(?:ca\.?|etwa)\s+", "", t, flags=re.IGNORECASE)
    t = re.sub(r"^eine?n?\s+", "1 ", t, flags=re.IGNORECASE)
    m = re.match(r"(\d{1,3})(?:\s*[-–]\s*\d+)?\s*([^\W\d].*)$", t)
    if m is None or not 1 <= int(m[1]) <= STUECK_MAX or len(m[2]) > EINHEIT_MAX:
        return None
    erstes, _, rest = m[2].partition(" ")
    einheit = _FORMEN.get(erstes, erstes) if int(m[1]) > 1 else erstes
    return int(m[1]), f"{einheit} {rest}".strip(" .,")


# --- Rezepte -----------------------------------------------------------------------------------

_LESEN = """
    SELECT r.*, COALESCE(b.marke, '') AS bild,
        (SELECT MAX(tag) FROM (
            SELECT tag FROM essen_plan p WHERE p.rezept_id = r.id
            UNION ALL SELECT tag FROM essen_dazu d WHERE d.rezept_id = r.id
        ) WHERE tag <= ?) AS zuletzt
    FROM essen_rezept r LEFT JOIN essen_bild b ON b.rezept_id = r.id
"""


def _rezept(z: sqlite3.Row, kategorien: dict[int, tuple[Kategorie, ...]]) -> Rezept:
    zuletzt = date.fromisoformat(z["zuletzt"]) if z["zuletzt"] else None
    mehr = {"zuletzt": zuletzt, "kategorien": kategorien.get(z["id"], ())}
    return Rezept(**{**z, "vegetarisch": bool(z["vegetarisch"]), **mehr})


def rezepte(con: sqlite3.Connection, heute: date) -> list[Rezept]:
    kategorien = essen_kategorien.je_rezept(con)
    alle = [_rezept(z, kategorien) for z in con.execute(_LESEN, (heute.isoformat(),))]
    return sorted(alle, key=lambda r: (r.name.casefold(), r.id))


def rezept(con: sqlite3.Connection, rid: int, heute: date) -> Rezept | None:
    z = con.execute(f"{_LESEN} WHERE r.id = ?", (heute.isoformat(), rid)).fetchone()
    return _rezept(z, essen_kategorien.je_rezept(con)) if z else None


def zuletzt_text(tag: date | None, heute: date) -> str:
    if tag is None:
        return "noch nie"
    tage = (heute - tag).days
    if tage < 2:
        return "gestern" if tage == 1 else "heute"
    if tage < 7:
        return f"vor {tage} Tagen"
    if tage < 14:
        return "letzte Woche"
    return f"vor {tage // 7} Wochen" if tage < LANGE_TAGE else f"vor {tage // 30} Monaten"


def lange_nicht(r: Rezept, heute: date) -> bool:
    return r.zuletzt is None or (heute - r.zuletzt).days >= LANGE_TAGE


def _suchtext(r: Rezept) -> str:
    return "\n".join([r.name, r.zutaten, *(k.name for k in r.kategorien)]).casefold()


def filtern(alle: list[Rezept], heute: date, wahl: str, text: str) -> list[Rezept]:
    worte = text.casefold().split()
    return [
        r
        for r in alle
        if (wahl != "kurz" or (r.minuten and r.minuten <= KURZ_MINUTEN))
        and (wahl != "lange" or lange_nicht(r, heute))
        and (wahl != "vegetarisch" or r.vegetarisch)
        and all(w in _suchtext(r) for w in worte)
    ]


def zahl(roh: str, name: str, hoechstens: int) -> int:
    roh = roh.strip()
    if not (roh.isascii() and roh.isdigit() and len(roh) < 6 and 1 <= int(roh) <= hoechstens):
        raise EingabeFehler(f"{name}: Bitte eine ganze Zahl von 1 bis {hoechstens} eingeben.")
    return int(roh)


def _mehrzeilig(roh: str, name: str, laenge: int, anzahl: int) -> str:
    text = zeilen(roh)
    alle = text.splitlines()
    if len(alle) > anzahl:
        raise EingabeFehler(f"{name}: höchstens {anzahl} Zeilen.")
    if any(len(z) > laenge for z in alle):
        raise EingabeFehler(f"{name}: Eine Zeile darf höchstens {laenge} Zeichen haben.")
    return text


def pruefen(w: dict[str, str]) -> dict:
    """Felder eines Rezepts aus einem Formular."""
    name = " ".join(zeilen(w.get("name", "")).split())
    if not 0 < len(name) <= NAME_MAX:
        raise EingabeFehler(f"Bitte einen Namen mit höchstens {NAME_MAX} Zeichen eingeben.")
    zutaten = _mehrzeilig(w.get("zutaten", ""), "Zutaten", ZEILE_MAX, ZUTATEN_MAX)
    if not any(not z.titel for z in zt.liste(zutaten)):
        raise EingabeFehler("Bitte mindestens eine Zutat eingeben, je Zeile eine.")
    link = w.get("link", "").strip()
    einheit = einheit_pruefen(w.get("einheit", ""))
    return {
        "name": name,
        "portionen": zahl(
            w.get("portionen", ""), "Menge", STUECK_MAX if einheit else PORTIONEN_MAX
        ),
        "einheit": einheit,
        "minuten": zahl(m, "Dauer in Minuten", MINUTEN_MAX)
        if (m := w.get("minuten", ""))
        else None,
        "vegetarisch": int(w.get("vegetarisch") == "1"),
        "zutaten": zutaten,
        "anleitung": _mehrzeilig(w.get("anleitung", ""), "Zubereitung", SCHRITT_MAX, SCHRITTE_MAX),
        "link": adresse_pruefen(link) if link else "",
    }


def speichern(con: sqlite3.Connection, rid: int | None, werte: dict) -> int:
    if rid is None:
        cur = con.execute(
            "INSERT INTO essen_rezept"
            " (name, portionen, einheit, minuten, vegetarisch, zutaten, anleitung, link) VALUES"
            " (:name, :portionen, :einheit, :minuten, :vegetarisch, :zutaten, :anleitung, :link)",
            werte,
        )
        return cur.lastrowid
    vorher = con.execute("SELECT einheit FROM essen_rezept WHERE id = ?", (rid,)).fetchone()
    if vorher and vorher["einheit"] != werte["einheit"]:
        # Zwei Portionen sind keine zwei Springformen: Geplantes gilt wieder für ein Rezept
        for tabelle in ("essen_plan", "essen_dazu"):
            con.execute(
                f"UPDATE {tabelle} SET portionen = ? WHERE rezept_id = ?",  # noqa: S608
                (werte["portionen"], rid),
            )
    con.execute(
        "UPDATE essen_rezept SET name = :name, portionen = :portionen, einheit = :einheit,"
        " minuten = :minuten,"
        " vegetarisch = :vegetarisch, zutaten = :zutaten, anleitung = :anleitung, link = :link"
        " WHERE id = :id",
        {**werte, "id": rid},
    )
    return rid


def gibt_es(con: sqlite3.Connection, name: str, link: str = "") -> sqlite3.Row | None:
    """Ein Rezept mit diesem Namen oder von derselben Seite."""
    name, link = " ".join(name.split()).casefold(), link.strip().rstrip("/")
    for z in con.execute("SELECT id, name, link FROM essen_rezept ORDER BY id"):
        if z["name"].casefold() == name or (link and z["link"].rstrip("/") == link):
            return z
    return None


def loeschen(con: sqlite3.Connection, rid: int) -> None:
    con.execute("DELETE FROM essen_rezept WHERE id = ?", (rid,))


def bild_setzen(con: sqlite3.Connection, rid: int, marke: str, art: str, inhalt: bytes) -> None:
    con.execute("INSERT OR REPLACE INTO essen_bild VALUES (?, ?, ?, ?)", (rid, marke, art, inhalt))


def bild_entfernen(con: sqlite3.Connection, rid: int) -> None:
    con.execute("DELETE FROM essen_bild WHERE rezept_id = ?", (rid,))


def bild(con: sqlite3.Connection, rid: int) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM essen_bild WHERE rezept_id = ?", (rid,)).fetchone()


# --- Kochen ------------------------------------------------------------------------------------


def _worte(text: str) -> set[str]:
    return {zt.stamm(w) for w in re.findall(r"[^\W\d_]+", text)}


def gebraucht(schritt: str, zutaten: list[Zutat]) -> list[Zutat]:
    """Die Zutaten, die in diesem Schritt vorkommen, auch „Lachs“ für „Lachsfilet“."""
    im_schritt = _worte(schritt)

    def dabei(z: Zutat) -> bool:
        for teil in re.split(r" (?:und|oder) ", zt.artikel(z.name)):
            worte = re.findall(r"[^\W\d_]+", teil)
            if not worte:
                continue
            k = zt.stamm(worte[-1])
            if k in im_schritt:
                return True
            if len(k) > 3 and any(
                len(w) > 3 and (k.startswith(w) or k.endswith(w) or w.startswith(k))
                for w in im_schritt
            ):
                return True
        return False

    return [z for z in zutaten if not z.titel and dabei(z)]


# --- Wochenplan --------------------------------------------------------------------------------


def montag(tag: date) -> date:
    return tag - timedelta(days=tag.weekday())


def plan(con: sqlite3.Connection, von: date, bis: date, heute: date) -> dict[date, Gericht]:
    zeilen_ = con.execute(
        "SELECT * FROM essen_plan WHERE tag BETWEEN ? AND ? ORDER BY tag",
        (von.isoformat(), bis.isoformat()),
    ).fetchall()
    alle = {r.id: r for r in rezepte(con, heute)} if zeilen_ else {}
    out = {}
    for z in zeilen_:
        tag = date.fromisoformat(z["tag"])
        out[tag] = Gericht(tag, z["portionen"], z["text"], alle.get(z["rezept_id"]))
    return out


def gericht(con: sqlite3.Connection, tag: date, heute: date) -> Gericht | None:
    return plan(con, tag, tag, heute).get(tag)


def planen(
    con: sqlite3.Connection,
    tag: date,
    rezept_id: int | None = None,
    portionen: int = NORMAL,
    text: str = "",
) -> None:
    text = "" if rezept_id else " ".join(zeilen(text).split())
    if len(text) > TEXT_MAX:
        raise EingabeFehler(f"Bitte höchstens {TEXT_MAX} Zeichen.")
    if not (rezept_id or text):
        raise EingabeFehler("Bitte ein Gericht auswählen oder etwas eintragen.")
    con.execute(
        "INSERT OR REPLACE INTO essen_plan (tag, rezept_id, portionen, text) VALUES (?, ?, ?, ?)",
        (tag.isoformat(), rezept_id, portionen, text),
    )


def leeren(con: sqlite3.Connection, tag: date) -> None:
    con.execute("DELETE FROM essen_plan WHERE tag = ?", (tag.isoformat(),))


def dazu(con: sqlite3.Connection, von: date, bis: date, heute: date) -> dict[date, list[Gericht]]:
    """Was es neben dem Gericht noch gibt, etwa einen Kuchen am Sonntag."""
    zeilen_ = con.execute(
        "SELECT * FROM essen_dazu WHERE tag BETWEEN ? AND ? ORDER BY tag, rowid",
        (von.isoformat(), bis.isoformat()),
    ).fetchall()
    alle = {r.id: r for r in rezepte(con, heute)} if zeilen_ else {}
    out: dict[date, list[Gericht]] = {}
    for z in zeilen_:
        tag = date.fromisoformat(z["tag"])
        out.setdefault(tag, []).append(Gericht(tag, z["portionen"], "", alle[z["rezept_id"]]))
    return out


def dazu_planen(con: sqlite3.Connection, tag: date, rezept_id: int, portionen: int) -> None:
    da = {
        z["rezept_id"]
        for z in con.execute("SELECT rezept_id FROM essen_dazu WHERE tag = ?", (tag.isoformat(),))
    }
    if rezept_id not in da and len(da) >= DAZU_MAX:
        raise EingabeFehler(f"Mehr als {DAZU_MAX} Rezepte neben dem Gericht gehen nicht.")
    con.execute(
        "INSERT INTO essen_dazu VALUES (?, ?, ?)"
        " ON CONFLICT (tag, rezept_id) DO UPDATE SET portionen = excluded.portionen",
        (tag.isoformat(), rezept_id, portionen),
    )


def dazu_leeren(con: sqlite3.Connection, tag: date, rezept_id: int) -> None:
    con.execute(
        "DELETE FROM essen_dazu WHERE tag = ? AND rezept_id = ?", (tag.isoformat(), rezept_id)
    )


def tage_im_plan(con: sqlite3.Connection, tag: date, heute: date) -> dict[int, list[date]]:
    """Rezept → an welchen Tagen dieser Woche es schon Gericht ist."""
    von, out = montag(tag), {}
    for t, g in plan(con, von, von + timedelta(days=6), heute).items():
        if g.rezept:
            out.setdefault(g.rezept.id, []).append(t)
    return out


def vorschlaege(con: sqlite3.Connection, tag: date, heute: date) -> list[Rezept]:
    """Was in dieser Woche noch nicht vorkommt, lange nicht Gekochtes zuerst. Was seine Kategorie
    nicht für den Wochenplan vorsieht (`fuer_die_woche`), ist dabei, die Seite zeigt es getrennt."""
    geplant = tage_im_plan(con, tag, heute)
    frei = [r for r in rezepte(con, heute) if r.id not in geplant]
    return sorted(frei, key=lambda r: r.zuletzt or date.min)


# --- Einkauf -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Zeile:
    schluessel: str
    name: str
    menge: str  # was noch fehlt, als Text
    tage: str
    abteilung: str
    an: bool
    fertig: bool  # schon auf der Einkaufsliste
    bedarf: float  # der ganzen Woche, gilt nach dem Schicken als gedeckt
    versuch: str
    einheit: str = zt.OHNE
    rest: float = 0.0  # `menge` als Zahl in `einheit`

    @property
    def kennung(self) -> str:
        return f"{self.name}|{self.menge}"


def aufzaehlen(worte: list[str]) -> str:
    return " und ".join([", ".join(worte[:-1]), worte[-1]] if len(worte) > 1 else worte)


def _rest(einheit: str, ab_heute: float, woche: float, gedeckt: float) -> float:
    """Was noch zu kaufen ist. Gerechnet wird mit der ganzen Woche, sonst gälte ein Einkauf vom
    Montag am Donnerstag als Vorrat für ein neues Gericht am Samstag."""
    if einheit in zt.GANZE:
        ab_heute, woche, gedeckt = (zt.ganz(x, einheit) for x in (ab_heute, woche, gedeckt))
    return max(0.0, min(ab_heute, woche - gedeckt))


def _ohne_doppelte_vorraete(offen: dict[str, zt.Posten], merker: dict) -> dict[str, zt.Posten]:
    """„Salz“ und „1 Prise Salz“ sind ein Artikel. Nur bei dem, was meist im Haus ist: Bei anderem
    stünde sonst zu wenig auf der Liste. Wer „Salz“ eigens angekreuzt hat, behält es."""
    out = dict(offen)
    for k, p in offen.items():
        gewollt = k in merker and merker[k]["an"]
        if p.einheit != zt.OHNE or gewollt or zt.abteilung(p.name) != zt.VORRAT:
            continue
        name = k.rpartition("|")[0]
        mit = next((x for x in out if x != k and x.rpartition("|")[0] == name), None)
        if mit:
            out[mit] = replace(out[mit], tage=sorted({*out[mit].tage, *p.tage}))
            del out[k]
    return out


def einkauf(con: sqlite3.Connection, woche: date, heute: date) -> list[Zeile]:
    """Alles ab heute Geplante dieser Woche, gleiche Zutaten zusammengezählt."""
    ende = woche + timedelta(days=6)
    geplant = [
        *plan(con, woche, ende, heute).values(),
        *(g for liste in dazu(con, woche, ende, heute).values() for g in liste),
    ]
    geplant.sort(key=lambda g: g.tag)
    gerichte = [(g.tag, g.rezept.fuer(g.portionen)) for g in geplant if g.rezept]
    ganze = zt.zusammenzaehlen(gerichte)
    offen = zt.zusammenzaehlen([(t, z) for t, z in gerichte if t >= heute])
    merker = {
        z["zutat"]: z
        for z in con.execute("SELECT * FROM essen_einkauf WHERE woche = ?", (woche.isoformat(),))
    }
    out = []
    for k, p in _ohne_doppelte_vorraete(offen, merker).items():
        m = merker.get(k)
        bedarf, abteilung = ganze[k].menge, zt.abteilung(p.name)
        rest = _rest(p.einheit, p.menge, bedarf, m["gedeckt"] if m else 0.0)
        fertig = rest < 1e-6
        an = m["an"] if m and m["an"] is not None else abteilung != zt.VORRAT
        out.append(
            Zeile(
                schluessel=k,
                name=p.name,
                menge=zt.kauf_text(p.menge if fertig else rest, p.einheit),
                tage=aufzaehlen([TAGE[t.weekday()] for t in p.tage]),
                abteilung=abteilung,
                an=bool(an),
                fertig=fertig,
                bedarf=bedarf,
                versuch=m["versuch"] if m else "",
                einheit=p.einheit,
                rest=rest,
            )
        )
    return sorted(out, key=lambda z: z.name.casefold())


def _merken(con: sqlite3.Connection, woche: date, zutat: str, spalte: str, wert) -> None:
    con.execute(
        f"INSERT INTO essen_einkauf (woche, zutat, {spalte}) VALUES (?, ?, ?)"  # noqa: S608
        f" ON CONFLICT (woche, zutat) DO UPDATE SET {spalte} = excluded.{spalte}",
        (woche.isoformat(), zutat, wert),
    )


def auswaehlen(con: sqlite3.Connection, woche: date, zutat: str, an: bool) -> None:
    _merken(con, woche, zutat, "an", int(an))


def wieder_anbieten(con: sqlite3.Connection, woche: date, zutat: str) -> None:
    """Jemand hat den Artikel von der Liste genommen und braucht ihn doch."""
    _merken(con, woche, zutat, "gedeckt", 0.0)
    geschickt_merken(con, woche, zutat, None)


def geschickt(con: sqlite3.Connection, woche: date) -> dict[str, dict]:
    """Zutat → der Eintrag, den das Dashboard dafür angelegt hat, siehe `app/nachkauf.py`."""
    return einstellungen.lesen(con, "essen_geschickt", {}).get(woche.isoformat(), {})


def geschickt_merken(
    con: sqlite3.Connection, woche: date, zutat: str, eintrag: dict | None
) -> None:
    ab = (woche - timedelta(days=14)).isoformat()
    alle = einstellungen.lesen(con, "essen_geschickt", {})
    alle = {w: e for w, e in alle.items() if w >= ab}  # Älteres kauft niemand mehr nach
    diese = alle.setdefault(woche.isoformat(), {})
    if eintrag:
        diese[zutat] = eintrag
    else:
        diese.pop(zutat, None)
    einstellungen.setzen(con, "essen_geschickt", alle)


class Abgebrochen(DienstFehler):
    """Ein Teil ist angekommen, der Rest geht beim nächsten Versuch hinaus."""

    def __init__(self, text: str, geschafft: int, alle: int):
        super().__init__(text)
        self.geschafft, self.alle = geschafft, alle


# Zwei Tipps kurz nacheinander, auch von zwei Handys: Der zweite wartet und findet nichts mehr
_schickt = threading.Lock()


def verschicken(
    db,
    woche: date,
    heute: date,
    schicken: Callable[[Zeile], None],
    steht_schon: Callable[[list[Zeile]], set[str]],
) -> int:
    """Schickt, was angekreuzt ist und noch fehlt, und merkt sich jeden Artikel einzeln.

    Blieb beim letzten Mal eine Antwort aus, kann der Artikel trotzdem angekommen sein. Dann fragt
    `steht_schon` vorher nach und nennt die Kennungen, die auf der Liste stehen.
    """
    with _schickt:
        with db.lesen() as con:
            offen = [z for z in einkauf(con, woche, heute) if z.an and not z.fertig]
        geschafft = 0
        try:
            unklar = [z for z in offen if z.versuch == z.kennung]
            da = steht_schon(unklar) if unklar else set()
            for z in offen:
                if z.kennung not in da:
                    with db.schreiben() as con:
                        _merken(con, woche, z.schluessel, "versuch", z.kennung)
                    schicken(z)
                with db.schreiben() as con:
                    _merken(con, woche, z.schluessel, "gedeckt", z.bedarf)
                    _merken(con, woche, z.schluessel, "versuch", "")
                geschafft += 1
        except DienstFehler as e:
            raise Abgebrochen(str(e), geschafft, len(offen)) from None
        return geschafft


# --- Suche -------------------------------------------------------------------------------------


def _suche(con: sqlite3.Connection, text: str) -> list[suche.Treffer]:
    muster = suche.muster(text)
    out = []
    for z in con.execute(
        "SELECT id, name, minuten, zutaten FROM essen_rezept WHERE name LIKE ? ESCAPE '!'"
        " OR zutaten LIKE ? ESCAPE '!' ORDER BY name LIKE ? ESCAPE '!' DESC, name LIMIT ?",
        (muster, muster, muster, suche.JE_BEREICH),
    ):
        klein = text.casefold()
        zutat = next((x for x in z["zutaten"].splitlines() if klein in x.casefold()), "")
        info = f"mit {zutat}" if zutat and klein not in z["name"].casefold() else "Rezept"
        out.append(suche.Treffer(z["name"], info, f"/essen/rezepte/{z['id']}", "Essen"))
    return out


suche.QUELLEN["essen"] = _suche
