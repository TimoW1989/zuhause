"""Kategorien der Rezeptsammlung: Suppe, Kuchen und Torten, eigene. Ein Rezept darf mehrere haben.

Vorgeschlagen wird aus dem, was eine Rezeptseite über sich sagt, und aus dem Namen. Ein Vorschlag
gilt erst, wenn ihn jemand übernimmt.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from app import zutaten as zt
from app.einstellungen import EingabeFehler

NAME_MAX = 40
ANZAHL_MAX = 40
VORSCHLAEGE_MAX = 3


@dataclass(frozen=True)
class Kategorie:
    id: int
    name: str
    stelle: int
    woche: bool  # im Wochenplan vorschlagen
    original: bool  # Mengen nicht von selbst umrechnen
    art: str = ""  # Kennung der mitgelieferten, übersteht das Umbenennen


def alle(con: sqlite3.Connection) -> list[Kategorie]:
    return [
        Kategorie(**{**z, "woche": bool(z["woche"]), "original": bool(z["original"])})
        for z in con.execute("SELECT * FROM essen_kategorie ORDER BY stelle, id")
    ]


def _name(con: sqlite3.Connection, roh: str, ausser: int = 0) -> str:
    name = " ".join(roh.split())
    if not 0 < len(name) <= NAME_MAX or not name.isprintable():
        raise EingabeFehler(f"Bitte einen Namen mit höchstens {NAME_MAX} Zeichen eingeben.")
    if any(k.name.casefold() == name.casefold() and k.id != ausser for k in alle(con)):
        raise EingabeFehler(f"„{name}“ gibt es schon.")
    return name


def anlegen(con: sqlite3.Connection, name: str, woche: bool, original: bool) -> int:
    name, da = _name(con, name), alle(con)
    if len(da) >= ANZAHL_MAX:
        raise EingabeFehler(f"Mehr als {ANZAHL_MAX} Kategorien gehen nicht.")
    stelle = max((k.stelle for k in da), default=0) + 1
    cur = con.execute(
        "INSERT INTO essen_kategorie (name, stelle, woche, original) VALUES (?, ?, ?, ?)",
        (name, stelle, int(woche), int(original)),
    )
    return cur.lastrowid


def aendern(con: sqlite3.Connection, kid: int, name: str, woche: bool, original: bool) -> None:
    con.execute(
        "UPDATE essen_kategorie SET name = ?, woche = ?, original = ? WHERE id = ?",
        (_name(con, name, kid), int(woche), int(original), kid),
    )


def schieben(con: sqlite3.Connection, kid: int, vor: bool) -> None:
    """Tauscht den Platz mit dem Nachbarn."""
    ids = [k.id for k in alle(con)]
    i = ids.index(kid)
    j = max(0, i - 1) if vor else min(len(ids) - 1, i + 1)
    ids[i], ids[j] = ids[j], ids[i]
    con.executemany("UPDATE essen_kategorie SET stelle = ? WHERE id = ?", enumerate(ids, 1))


def entfernen(con: sqlite3.Connection, kid: int) -> None:
    """Die Rezepte bleiben, nur ohne diese Kategorie."""
    con.execute("DELETE FROM essen_kategorie WHERE id = ?", (kid,))


def zuordnen(con: sqlite3.Connection, rid: int, kids: Iterable[int]) -> None:
    """Genau diese, Unbekanntes fällt weg."""
    con.execute("DELETE FROM essen_rezept_kategorie WHERE rezept_id = ?", (rid,))
    con.executemany(
        "INSERT INTO essen_rezept_kategorie SELECT ?, id FROM essen_kategorie WHERE id = ?",
        [(rid, kid) for kid in dict.fromkeys(kids)],
    )


def je_rezept(con: sqlite3.Connection) -> dict[int, tuple[Kategorie, ...]]:
    kategorien = {k.id: k for k in alle(con)}
    out: dict[int, list[Kategorie]] = {}
    for z in con.execute("SELECT rezept_id, kategorie_id FROM essen_rezept_kategorie"):
        out.setdefault(z["rezept_id"], []).append(kategorien[z["kategorie_id"]])
    return {rid: tuple(sorted(ks, key=lambda k: (k.stelle, k.id))) for rid, ks in out.items()}


def aus_formular(w: dict[str, str]) -> list[int]:
    """Kästchen heißen `k-<Nummer>`."""
    return [int(k[2:]) for k, wert in w.items() if wert == "1" and re.fullmatch(r"k-[0-9]{1,9}", k)]


# --- Vorschlagen -------------------------------------------------------------------------------

# Was für die mitgelieferten spricht, im Namen des Rezepts oder in der Angabe der Seite
_ZEICHEN = {
    "suppe": r"suppen?\b|eintopf|eintöpfe|\bsoups?\b|bouillon",
    "salat": r"salate?\b|\bsalads?\b",
    "beilage": r"beilagen?\b|side dish|püree\b",
    "fruehstueck": r"frühstück|breakfast|brunch|müsli|porridge|granola",
    "kuchen": r"(?<!pfann)(?<!reibe)(?<!zwiebel)(?<!flamm)(?<!eier)(?<!leb)(?<!kartoffel)(?<!fisch)"
    r"(?<!speck)kuchen\b|torten?\b|törtchen|(?<!pan)cakes?\b|gugelhupf|muffins?\b|brownies?\b",
    "kekse": r"keks|plätzchen|\bcookies?\b|gebäck|lebkuchen|makronen|kipferl",
    "brot": r"(?<!abend)brote?\b|brötchen|baguette|focaccia|ciabatta|\bbreads?\b",
    "dessert": r"dessert|nachtisch|nachspeise|süßspeise|pudding|mousse|tiramisu|panna cotta|\beis\b"
    r"|sorbet|kompott|grütze",
    "snack": r"\bsnacks?\b|finger ?food|häppchen|\bdips?\b",
    "getraenke": r"getränke?\b|\bdrinks?\b|beverage|smoothie|limonade|cocktail|punsch|eistee",
    "hauptgericht": r"haupt(?:gericht|speise|gang)|main (?:course|dish)|mittagessen|abendessen",
}
# Nur, wenn sonst nichts passt
_GERICHT = (
    r"auflauf|gratin|gulasch|lasagne|pasta\b|nudeln?\b|spaghetti|pfanne\b|braten\b|schnitzel|curry"
    r"|risotto|pizza|burger|geschnetzeltes|bolognese|frikadelle"
)


def _worte(text: str) -> set[str]:
    return {zt.stamm(w) for w in re.findall(r"[^\W\d_]+", text)}


def _passend(texte: Iterable[str], kategorien: list[Kategorie]) -> list[Kategorie]:
    text = "\n".join(texte).casefold()
    da = _worte(text)

    def trifft(k: Kategorie) -> bool:
        if (muster := _ZEICHEN.get(k.art)) and re.search(muster, text):
            return True
        eigene = _worte(k.name) - {"und", "oder", "für"}
        return bool(eigene) and eigene <= da

    return [k for k in kategorien if trifft(k)] if text.strip() else []


def vorschlagen(
    name: str,
    kategorien: list[Kategorie],
    gattung: Iterable[str] = (),
    stichworte: Iterable[str] = (),
) -> list[Kategorie]:
    """Angabe der Seite (oder des Sprachmodells) und Name zählen, Stichworte nur notfalls: Dort
    steht oft alles Mögliche."""
    gefunden = _passend([*gattung, name], kategorien) or _passend(stichworte, kategorien)
    if not gefunden and re.search(_GERICHT, name.casefold()):
        gefunden = [k for k in kategorien if k.art == "hauptgericht"]
    return gefunden[:VORSCHLAEGE_MAX]
