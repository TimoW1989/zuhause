"""Tagebuch eines Projekts: kurze Einträge mit Fotos, dazu Mängel mit Frist.

Fotos kommen verkleinert und ohne Aufnahmeort aus `app/foto.py` und liegen in der Datenbank, damit
die Sicherung sie enthält. Deshalb gibt es Grenzen je Eintrag und je Projekt.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta

from app import anstehend, projekte
from app.einstellungen import EingabeFehler
from app.haushalt import RUECKGAENGIG, tag_pruefen, wann
from app.haushalt import text as text_pruefen
from app.projekte import Projekt

TEXT_MAX = 2000
FOTOS_JE_EINTRAG, FOTOS_JE_PROJEKT = 6, 120
MANGEL_VORLAUF = timedelta(days=7)


@dataclass(frozen=True)
class Eintrag:
    id: int
    projekt_id: int
    datum: date
    text: str
    mangel: bool
    frist: date | None
    erledigt: date | None
    zeit: str  # wann abgehakt, UTC

    @property
    def kurz(self) -> str:
        """Die erste Zeile, für Listen."""
        zeile = self.text.split("\n", 1)[0]
        return zeile if len(zeile) <= 80 else f"{zeile[:79].rstrip()}…"

    @property
    def offen(self) -> bool:
        return self.mangel and not self.erledigt


projekte._TABELLEN[Eintrag] = ("projekte_eintrag", "datum DESC, id DESC")


def speichern(
    con: sqlite3.Connection,
    pid: int,
    e: Eintrag | None,
    w: dict[str, str],
    heute: date,
    mit_foto: bool = False,
) -> int:
    tag = tag_pruefen(w.get("datum", ""), "Tag")
    if tag > heute:
        raise EingabeFehler("Tag: Das Datum liegt in der Zukunft.")
    text = text_pruefen(w.get("text", "").replace("\r\n", "\n"), "Text", TEXT_MAX)
    mangel = w.get("mangel") == "1"
    if not text and (mangel or not mit_foto):
        raise EingabeFehler("Text: Bitte kurz schreiben, was war.")
    werte = {
        "datum": tag,
        "text": text,
        "mangel": mangel,
        "frist": tag_pruefen(w.get("frist", ""), "Frist", pflicht=False) if mangel else None,
    }
    if not mangel:
        werte |= {"erledigt": None, "zeit": ""}
    return projekte.speichern(con, Eintrag, e.id if e else None, projekt_id=pid, **werte)


def abhaken(con: sqlite3.Connection, e: Eintrag, fertig: bool, heute: date) -> None:
    if e.mangel and fertig != bool(e.erledigt):
        zeit = datetime.now(UTC).isoformat(timespec="seconds") if fertig else ""
        projekte.speichern(con, Eintrag, e.id, erledigt=heute if fertig else None, zeit=zeit)


# --- Fotos -------------------------------------------------------------------------------------


def fotos(con: sqlite3.Connection, pid: int) -> dict[int, list[int]]:
    """Eintrag → Nummern seiner Fotos, ohne die Bilder selbst."""
    out: dict[int, list[int]] = {}
    for z in con.execute(
        "SELECT f.id, f.eintrag_id FROM projekte_foto f"
        " JOIN projekte_eintrag e ON e.id = f.eintrag_id WHERE e.projekt_id = ? ORDER BY f.id",
        (pid,),
    ):
        out.setdefault(z["eintrag_id"], []).append(z["id"])
    return out


def foto_platz(con: sqlite3.Connection, pid: int, eid: int | None, anzahl: int) -> None:
    alle = fotos(con, pid)
    if len(alle.get(eid, ())) + anzahl > FOTOS_JE_EINTRAG:
        raise EingabeFehler(f"Höchstens {FOTOS_JE_EINTRAG} Fotos je Eintrag.")
    if sum(map(len, alle.values())) + anzahl > FOTOS_JE_PROJEKT:
        raise EingabeFehler(
            f"Mehr als {FOTOS_JE_PROJEKT} Fotos je Projekt machen die Sicherung zu groß. Leg"
            " weitere unter „Unterlagen“ in Paperless ab."
        )


def foto_dazu(con: sqlite3.Connection, eid: int, art: str, inhalt: bytes) -> None:
    con.execute(
        "INSERT INTO projekte_foto (eintrag_id, art, inhalt) VALUES (?, ?, ?)", (eid, art, inhalt)
    )


def foto(con: sqlite3.Connection, fid: int) -> sqlite3.Row | None:
    return con.execute(
        "SELECT f.art, f.inhalt, f.eintrag_id, e.projekt_id FROM projekte_foto f"
        " JOIN projekte_eintrag e ON e.id = f.eintrag_id WHERE f.id = ?",
        (fid,),
    ).fetchone()


def foto_entfernen(con: sqlite3.Connection, fid: int) -> None:
    con.execute("DELETE FROM projekte_foto WHERE id = ?", (fid,))


# --- Startseite und Suche ----------------------------------------------------------------------


def _punkte(con: sqlite3.Connection, heute: date, alle: dict[int, Projekt]):
    seit = (datetime.now(UTC) - RUECKGAENGIG).isoformat(timespec="seconds")
    out = []
    for e in projekte.alle(con, Eintrag):
        p = alle[e.projekt_id]
        # Auch nach dem Abschluss: Mängel zeigen sich oft erst dann
        if not (e.mangel and e.frist and p.lage != "verworfen"):
            continue
        ziel = f"/projekte/{p.id}/tagebuch#e-{e.id}"
        punkt = anstehend.Punkt(e.frist, f"Mangel: {e.kurz}", "erledigt", ziel, "werkzeug")
        pfad = f"/projekte/eintraege/{e.id}"
        if e.offen and e.frist <= heute + MANGEL_VORLAUF:
            text = f"{wann(e.frist, heute)}, {p.name}"
            out.append(replace(punkt, text=text, erledigen=f"{pfad}/erledigt"))
        elif e.erledigt and e.zeit >= seit:
            out.append(replace(punkt, zuruecknehmen=f"{pfad}/offen"))
    return out


def _stellen(con: sqlite3.Connection) -> list[tuple[int, str, str]]:
    return [
        (e.projekt_id, e.text, f"{'Mangel' if e.mangel else 'Tagebuch'}: {e.kurz}")
        for e in projekte.alle(con, Eintrag)
        if e.text
    ]


projekte.WEITERE_PUNKTE.append(_punkte)
projekte.WEITERE_STELLEN.append(_stellen)
