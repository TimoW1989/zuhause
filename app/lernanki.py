"""Karten als Textdatei mit Tabulator, wie Anki sie liest und schreibt.

Kopfzeilen beginnen mit #, siehe https://docs.ankiweb.net/importing/text-files.html. Anki legt mit
einer Datei nur eine Sorte Notizen an, deshalb gibt es je Sorte eine eigene Datei.
"""

from __future__ import annotations

import csv
import io
import re
import sqlite3
from dataclasses import dataclass

from app import lernkarten, rezeptseite
from app.einstellungen import EingabeFehler

DATEI_MAX = 1_000_000
ZEILEN_MAX = 2000
TRENNER = {
    "tab": "\t",
    "comma": ",",
    "semicolon": ";",
    "pipe": "|",
    "colon": ":",
    "space": " ",
}
SORTEN = {
    "einfach": "Einfache Karten",
    "umkehr": "Karten mit Umkehrung",
    "luecke": "Lückentexte",
}
_TON = re.compile(r"\[sound:[^\]]*\]", re.IGNORECASE)
_BILD = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
# So heißt die Sorte in Anki. Kennt es den Namen nicht, fragt es beim Import danach
_NOTIZ_UMKEHR = "Basic (and reversed card)"
_HTML = re.compile(
    r"</?(?:br|div|p|b|i|u|em|strong|span|ul|ol|li|a|img|font|sub|sup)\b[^>]*>", re.I
)


def sorte(k: sqlite3.Row) -> str:
    if lernkarten.ist_luecke(k["frage"]):
        return "luecke"
    return "umkehr" if k["umkehr"] else "einfach"


def karten(con: sqlite3.Connection, person: int, tid: int) -> list[sqlite3.Row]:
    """Nur, was die Person schon im Stapel hat: Der Rest nähme Lektionen vorweg."""
    return con.execute(
        "SELECT k.* FROM lernen_karte k WHERE k.thema = ? AND EXISTS (SELECT 1 FROM lernen_stapel s"
        " WHERE s.karte = k.id AND s.person = ? AND NOT s.weg) ORDER BY k.id",
        (tid, person),
    ).fetchall()


def schreiben(zeilen: list[sqlite3.Row], art: str, thema: str) -> str:
    aus = io.StringIO()
    spalten = ("Text", "Zusatz") if art == "luecke" else ("Vorderseite", "Rückseite")
    aus.write("#separator:tab\n#html:false\n")
    if art == "umkehr":
        aus.write(f"#notetype:{_NOTIZ_UMKEHR}\n")
    aus.write("#columns:" + "\t".join((*spalten, "Schlagwörter")) + "\n#tags column:3\n")
    schlagwort = re.sub(r"[\s:]+", "_", thema.strip())
    w = csv.writer(aus, delimiter="\t", lineterminator="\n")
    for k in zeilen:
        if sorte(k) == art:
            # Mit # am Anfang hielte Anki die Zeile für eine Kopfzeile, in Anführungszeichen nicht
            if k["frage"].startswith("#"):
                aus.write('"' + k["frage"].replace('"', '""') + '"\t')
                w.writerow((k["antwort"], schlagwort))
            else:
                w.writerow((k["frage"], k["antwort"], schlagwort))
    return aus.getvalue()


@dataclass(frozen=True)
class Fund:
    karten: list[tuple[str, str, bool]]  # Frage, Antwort, Umkehr
    ausgelassen: int


def lesen(inhalt: bytes) -> Fund:
    if len(inhalt) > DATEI_MAX:
        raise EingabeFehler("Die Datei ist zu groß, höchstens 1 MB.")
    try:
        text = inhalt.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError:
        raise EingabeFehler("Die Datei ist kein Text in UTF-8. Anki exportiert so.") from None
    if "\x00" in text:
        raise EingabeFehler("Das ist keine Textdatei.")
    kopf = {}
    while text.startswith("#"):
        zeile, _, text = text.partition("\n")
        name, _, wert = zeile[1:].partition(":")
        kopf[name.strip().lower()] = wert.strip() if name.lower() != "separator" else wert
    roh = kopf.get("separator", "tab")
    trenner = TRENNER.get(roh.strip().lower(), roh)
    if len(trenner) != 1 or trenner in '"\n':
        raise EingabeFehler("Dieses Trennzeichen kennt „Zuhause“ nicht.")
    besondere = {}
    for name in ("guid", "notetype", "deck", "tags"):
        nummer = kopf.get(f"{name} column", "")
        if nummer.isascii() and nummer.isdigit():
            besondere[int(nummer) - 1] = name
    feste_sorte = kopf.get("notetype", "")
    aus, ausgelassen = [], 0
    leser = csv.reader(io.StringIO(text), delimiter=trenner)
    try:
        for zeile in leser:
            if not any(z.strip() for z in zeile):
                continue
            if len(aus) + ausgelassen >= ZEILEN_MAX:
                raise EingabeFehler(f"Höchstens {ZEILEN_MAX} Karten auf einmal.")
            felder = [_klar(z, kopf) for i, z in enumerate(zeile) if i not in besondere]
            art = next(
                (z for i, z in enumerate(zeile) if besondere.get(i) == "notetype"), feste_sorte
            )
            frage, antwort = [*felder, "", ""][:2]
            try:
                lernkarten.pruefen(frage, antwort)
            except EingabeFehler:
                ausgelassen += 1
                continue
            umkehr = re.search(r"reversed|umgekehrt|beidseitig|beide richt|umkehr", art, re.I)
            aus.append((frage, antwort, bool(umkehr)))
    except csv.Error:
        raise EingabeFehler("Die Datei ist nicht lesbar. Bitte als Text exportieren.") from None
    if not aus:
        raise EingabeFehler("In der Datei steht keine Karte mit Vorder- und Rückseite.")
    return Fund(aus, ausgelassen)


def _klar(feld: str, kopf: dict[str, str]) -> str:
    """HTML wird zu Text, Bilder und Töne fallen weg. Bei `#html:false` ist < nur ein Zeichen."""
    feld = _TON.sub("", feld)
    html = kopf.get("html", "").lower()
    if html == "true" or (html != "false" and _HTML.search(feld)):
        return rezeptseite.klartext(_BILD.sub("", feld))
    return feld.strip()


def uebernehmen(con: sqlite3.Connection, person: int, tid: int, f: Fund) -> tuple[int, int]:
    """Legt eigene Karten an, Doppeltes nicht noch einmal. Liefert neu und doppelt."""
    da = {
        z[0]
        for z in con.execute(
            "SELECT frage FROM lernen_karte WHERE thema = ? AND (person IS NULL OR person = ?)",
            (tid, person),
        )
    }
    neu = 0
    for frage, antwort, umkehr in f.karten:
        frage = lernkarten.pruefen(frage, antwort)[0]
        if frage in da:
            continue
        da.add(frage)
        lernkarten.anlegen(con, tid, frage, antwort, None, person, umkehr)
        neu += 1
    lernkarten.verteilen(con, tid)
    return neu, len(f.karten) - neu
