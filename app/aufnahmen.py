"""Aufnahmesitzungen: welches Objekt an welchem Abend, wie lange und was dabei auffiel.

Sie gehören dem ganzen Haushalt. `tag` ist der Abend, an dem die Nacht begann.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app import suche
from app.config import TZ
from app.einstellungen import EingabeFehler
from app.haushalt import datum, tag_pruefen
from app.haushalt import text as text_pruefen
from app.objekte import ARTEN, OBJEKTE, Objekt

NOTIZ_MAX = 2000
MINUTEN_MAX = 24 * 60

JE_KENNUNG = {o.kennung: o for o in OBJEKTE}


@dataclass(frozen=True)
class Aufnahme:
    id: int
    objekt: Objekt
    tag: date
    minuten: int | None
    notiz: str
    bild: str = ""  # Kennung in Immich

    @property
    def dauer(self) -> str:
        return dauer(self.minuten) if self.minuten else ""


def dauer(minuten: int) -> str:
    h, m = divmod(minuten, 60)
    return " ".join(t for t in (f"{h} Std." if h else "", f"{m} Min." if m else "") if t)


def abend(jetzt: datetime) -> date:
    """Bis mittags gehört eine Aufnahme noch zum Vorabend."""
    lokal = jetzt.astimezone(TZ)
    return lokal.date() - timedelta(days=lokal.hour < 12)


def _aus(z: sqlite3.Row) -> Aufnahme:
    tag = date.fromisoformat(z["tag"])
    return Aufnahme(z["id"], JE_KENNUNG[z["objekt"]], tag, z["minuten"], z["notiz"], z["bild"])


def alle(con: sqlite3.Connection, objekt: Objekt | None = None) -> list[Aufnahme]:
    """Die neueste zuerst. Was nicht mehr in der Liste der Objekte steht, fehlt."""
    zeilen = con.execute("SELECT * FROM astro_aufnahme ORDER BY tag DESC, id DESC")
    out = [_aus(z) for z in zeilen if z["objekt"] in JE_KENNUNG]
    return [a for a in out if objekt in (None, a.objekt)]


def holen(con: sqlite3.Connection, nr: int) -> Aufnahme | None:
    return next((a for a in alle(con) if a.id == nr), None)


def speichern(con: sqlite3.Connection, nr: int | None, w: dict[str, str], heute: date) -> Aufnahme:
    objekt = JE_KENNUNG.get(w.get("objekt", ""))
    if objekt is None:
        raise EingabeFehler("Objekt: Bitte eines auswählen.")
    tag = tag_pruefen(w.get("tag", ""), "Abend")
    if tag > heute:
        raise EingabeFehler("Abend: Das Datum liegt in der Zukunft.")
    roh = w.get("minuten", "").strip()
    minuten = int(roh) if roh.isascii() and roh.isdigit() and len(roh) < 6 else 0
    if roh and not 1 <= minuten <= MINUTEN_MAX:
        raise EingabeFehler(f"Belichtet: Bitte ganze Minuten von 1 bis {MINUTEN_MAX} angeben.")
    notiz = text_pruefen(w.get("notiz", "").replace("\r\n", "\n"), "Notiz", NOTIZ_MAX)
    werte = (objekt.kennung, tag.isoformat(), minuten or None, notiz)
    if nr is None:
        nr = con.execute(
            "INSERT INTO astro_aufnahme (objekt, tag, minuten, notiz) VALUES (?, ?, ?, ?)", werte
        ).lastrowid
    else:
        con.execute(
            "UPDATE astro_aufnahme SET objekt = ?, tag = ?, minuten = ?, notiz = ? WHERE id = ?",
            (*werte, nr),
        )
    return Aufnahme(nr, objekt, tag, minuten or None, notiz)


def erraten(dateiname: str) -> Objekt | None:
    """Das Objekt, das der Dateiname nennt. Nur, wenn es genau eines ist."""
    text = dateiname.casefold()
    treffer = {
        o
        for o in OBJEKTE
        if o.name.casefold() in text
        or re.search(
            r"(?<![a-z0-9])"
            + r"[ _-]?".join(re.findall(r"[a-z]+|\d+", o.kennung.casefold()))
            + r"(?!\d)",
            text,
        )
    }
    return treffer.pop() if len(treffer) == 1 else None


def erledigte_bilder(con: sqlite3.Connection) -> set[str]:
    """Schon übernommen oder weggelegt."""
    return {
        z[0]
        for z in con.execute(
            "SELECT bild FROM astro_aufnahme WHERE bild <> '' "
            "UNION SELECT kennung FROM astro_bild_weg"
        )
    }


def bild_uebernehmen(con: sqlite3.Connection, kennung: str, w: dict[str, str], heute: date):
    """Hängt das Bild an die Aufnahme dieses Abends oder legt sie an."""
    objekt, tag = w.get("objekt", ""), w.get("tag", "")
    da = con.execute(
        "SELECT id FROM astro_aufnahme WHERE objekt = ? AND tag = ? AND bild = '' ORDER BY id",
        (objekt, tag),
    ).fetchone()
    a = holen(con, da["id"]) if da else None
    if a is None:
        a = speichern(con, None, {"objekt": objekt, "tag": tag}, heute)
    con.execute("UPDATE astro_aufnahme SET bild = ? WHERE id = ?", (kennung, a.id))
    return a


def bild_weglegen(con: sqlite3.Connection, kennung: str) -> None:
    con.execute("INSERT OR IGNORE INTO astro_bild_weg (kennung) VALUES (?)", (kennung,))


def entfernen(con: sqlite3.Connection, nr: int) -> None:
    con.execute("DELETE FROM astro_aufnahme WHERE id = ?", (nr,))


def _suche(con: sqlite3.Connection, text: str) -> list[suche.Treffer]:
    begriff = text.casefold()
    eng = begriff.replace(" ", "")  # „M 31“ findet M31
    out = [
        suche.Treffer(
            f"{o.name} ({o.kennung})", ARTEN[o.art], f"/astro/objekte/{o.adresse}", "Astro"
        )
        for o in OBJEKTE
        if begriff in o.name.casefold() or eng in o.kennung.casefold().replace(" ", "")
    ]
    heute = datetime.now(TZ).date()
    return out + [
        suche.Treffer(
            f"Aufnahme: {a.objekt.name}", datum(a.tag, heute), f"/astro/aufnahmen/{a.id}", "Astro"
        )
        for a in alle(con)
        if begriff in a.notiz.casefold()
    ]


suche.QUELLEN["astro"] = _suche
