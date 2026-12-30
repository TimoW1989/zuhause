"""Steuermappe als ZIP: je Thema ein Ordner, dazu eine Übersicht als CSV."""

from __future__ import annotations

import csv
import io
import re
import sqlite3
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable, Iterable, Iterator
from datetime import date
from pathlib import Path
from typing import BinaryIO

from app import projekte
from app.dienste.abruf import DienstFehler
from app.dienste.paperless import KeineDatei
from app.dokumente import Thema
from app.projekte import Projekt

DOKUMENTE_MAX = 300
BYTES_MAX = 300 * 1024 * 1024
DAUER_MAX_S = 240
ENDUNGEN = {
    "application/pdf": "pdf",
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/tiff": "tif",
    "text/plain": "txt",
}
_laeuft = threading.Lock()


class MappeFehler(RuntimeError):
    """Meldung für die Oberfläche."""


def _name(text: str) -> str:
    """Brauchbar als Dateiname, auch unter Windows."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", text)
    return " ".join(text.split())[:90].strip(" .")


def _zelle(text: str) -> str:
    """Eine Tabelle soll Titel nie als Formel ausführen."""
    return f"'{text}" if text[:1] in ("=", "+", "-", "@") else text


def _euro(cent: int) -> str:
    return f"{cent // 100},{cent % 100:02d}"


def lohntabelle(con: sqlite3.Connection, jahr: int, heute: date) -> list[tuple]:
    """Handwerkerlohn aus den Projekten, die Zeilen einer Tabelle mit Kopf und Summe. Es zählt
    dieselbe Rechnung wie unter Projekte, Steuer."""
    s = projekte.steuer(con, jahr, heute)
    zeilen = [(r, "ja") for r in s.zaehlt] + [(r, f"nein, {grund}") for r, grund in s.nicht]
    if not zeilen:
        return []
    namen = {p.id: p.name for p in projekte.alle(con, Projekt)}
    kopf = ("Projekt", "Firma", "Rechnung vom", "Bezahlt am", "Betrag in Euro")
    kopf += ("Davon Lohn in Euro", "Zählt")
    tabelle = [
        (
            _zelle(namen[r.projekt_id]),
            _zelle(r.firma),
            f"{r.datum:%d.%m.%Y}",
            f"{r.bezahlt:%d.%m.%Y}",
            _euro(r.betrag),
            _euro(r.lohn),
            zaehlt,
        )
        for r, zaehlt in zeilen
    ]
    summe = ("Lohn, der zählt", "", "", "", "", _euro(s.lohn), "")
    weniger = (f"{s.satz} % davon, höchstens {_euro(s.hoechstens)}", "", "", "", "")
    return [kopf, *tabelle, summe, (*weniger, _euro(s.ermaessigung), "")]


def _tabelle(zeilen: Iterable[tuple]) -> bytes:
    text = io.StringIO()
    csv.writer(text, delimiter=";", lineterminator="\r\n").writerows(zeilen)
    # Mit BOM, sonst zeigt Excel die Umlaute falsch
    return text.getvalue().encode("utf-8-sig")


def packen(
    themen: list[Thema],
    laden: Callable[[int], tuple[bytes, str]],
    ordner: Path,
    lohn: Iterable[tuple] = (),
) -> tuple[BinaryIO, int]:
    """Datei ohne Namen und ihre Größe. Sie verschwindet beim Schließen von selbst."""
    if sum(len(t.liste) for t in themen) > DOKUMENTE_MAX:
        raise MappeFehler(f"Die Mappe hat mehr als {DOKUMENTE_MAX} Dokumente, das ist zu viel.")
    if not _laeuft.acquire(blocking=False):
        raise MappeFehler("Es entsteht gerade schon eine Mappe. Bitte gleich noch einmal.")
    datei = tempfile.TemporaryFile(dir=ordner)  # noqa: SIM115
    try:
        _schreiben(datei, themen, laden, lohn)
        groesse = datei.tell()
        datei.seek(0)
        return datei, groesse
    except BaseException:
        datei.close()
        raise
    finally:
        _laeuft.release()


def _schreiben(datei: BinaryIO, themen: list[Thema], laden, lohn: Iterable[tuple]) -> None:
    ende, bisher, fehlt = time.monotonic() + DAUER_MAX_S, 0, []
    tabelle = [("Thema", "Datum", "Absender", "Titel", "Betrag in Euro", "Datei")]
    with zipfile.ZipFile(datei, "w", zipfile.ZIP_STORED) as z:
        for nr, t in enumerate(themen, 1):
            for e in t.liste:
                if time.monotonic() > ende:
                    raise MappeFehler("Paperless braucht zu lange für die Mappe.")
                try:
                    inhalt, art = laden(e.id)
                except DienstFehler as f:
                    if f.status != 404 and not isinstance(f, KeineDatei):
                        raise
                    ziel = "fehlt in Paperless" if f.status == 404 else f"fehlt: {f}"
                    fehlt.append(f"{t.name}: {e.titel}, {e.absender or 'ohne Absender'}, {ziel}")
                else:
                    bisher += len(inhalt)
                    if bisher > BYTES_MAX:
                        raise MappeFehler(
                            f"Die Mappe ist größer als {BYTES_MAX // 1024**2} MB, das ist zu viel."
                        )
                    # Die Nummer aus Paperless hält gleiche Titel auseinander
                    name = _name(f"{e.datum} {e.absender} {e.titel}")
                    ziel = f"{nr} {_name(t.name)}/{name} ({e.id}).{ENDUNGEN.get(art, 'bin')}"
                    z.writestr(ziel, inhalt)
                betrag = "" if e.betrag is None else _euro(e.betrag)
                wer, was = _zelle(e.absender), _zelle(e.titel)
                tabelle.append((t.name, f"{e.datum:%d.%m.%Y}", wer, was, betrag, ziel))
        z.writestr("Übersicht.csv", _tabelle(tabelle))
        if lohn:
            z.writestr("Handwerkerlohn aus Projekten.csv", _tabelle(lohn))
        if fehlt:
            text = "Diese Belege fehlen in der Mappe:\r\n\r\n" + "\r\n".join(fehlt) + "\r\n"
            z.writestr("Es fehlt etwas.txt", text.encode("utf-8-sig"))


def stueckweise(datei: BinaryIO) -> Iterator[bytes]:
    try:
        while stueck := datei.read(256 * 1024):
            yield stueck
    finally:
        datei.close()
