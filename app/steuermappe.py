"""Steuermappe als ZIP: je Thema ein Ordner, dazu eine Übersicht als CSV."""

from __future__ import annotations

import csv
import io
import re
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import BinaryIO

from app.dienste.abruf import DienstFehler
from app.dokumente import Thema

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


def packen(
    themen: list[Thema], laden: Callable[[int], tuple[bytes, str]], ordner: Path
) -> tuple[BinaryIO, int]:
    """Datei ohne Namen und ihre Größe. Sie verschwindet beim Schließen von selbst."""
    if sum(len(t.liste) for t in themen) > DOKUMENTE_MAX:
        raise MappeFehler(f"Die Mappe hat mehr als {DOKUMENTE_MAX} Dokumente, das ist zu viel.")
    if not _laeuft.acquire(blocking=False):
        raise MappeFehler("Es entsteht gerade schon eine Mappe. Bitte gleich noch einmal.")
    datei = tempfile.TemporaryFile(dir=ordner)  # noqa: SIM115
    try:
        _schreiben(datei, themen, laden)
        groesse = datei.tell()
        datei.seek(0)
        return datei, groesse
    except BaseException:
        datei.close()
        raise
    finally:
        _laeuft.release()


def _schreiben(datei: BinaryIO, themen: list[Thema], laden) -> None:
    ende, bisher = time.monotonic() + DAUER_MAX_S, 0
    tabelle = io.StringIO()
    csv_ = csv.writer(tabelle, delimiter=";", lineterminator="\r\n")
    csv_.writerow(("Thema", "Datum", "Absender", "Titel", "Betrag in Euro", "Datei"))
    with zipfile.ZipFile(datei, "w", zipfile.ZIP_STORED) as z:
        for nr, t in enumerate(themen, 1):
            for e in t.liste:
                if time.monotonic() > ende:
                    raise MappeFehler("Paperless braucht zu lange für die Mappe.")
                try:
                    inhalt, art = laden(e.id)
                except DienstFehler as f:
                    if f.status != 404:
                        raise
                    ziel = "fehlt in Paperless"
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
                betrag = "" if e.betrag is None else f"{e.betrag // 100},{e.betrag % 100:02d}"
                wer, was = _zelle(e.absender), _zelle(e.titel)
                csv_.writerow((t.name, f"{e.datum:%d.%m.%Y}", wer, was, betrag, ziel))
        # Mit BOM, sonst zeigt Excel die Umlaute falsch
        z.writestr("Übersicht.csv", tabelle.getvalue().encode("utf-8-sig"))


def stueckweise(datei: BinaryIO) -> Iterator[bytes]:
    try:
        while stueck := datei.read(256 * 1024):
            yield stueck
    finally:
        datei.close()
