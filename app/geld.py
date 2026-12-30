"""Beträge in Cent, Monate und Prozent: lesen, rechnen, anzeigen."""

from __future__ import annotations

import calendar
import re
from datetime import date

from app.einstellungen import EingabeFehler

BETRAG_MAX = 100_000_000_00
_DEUTSCH = re.compile(r"([-+]?)(\d+|\d{1,3}(?:\.\d{3})+)(?:,(\d{1,2}))?")
_ENGLISCH = re.compile(r"([-+]?)(\d+|\d{1,3}(?:,\d{3})+)(?:\.(\d{1,2}))?")


def cent(roh: str) -> int | None:
    """„1.234,50 €“, „12.5“ oder „-8“ in Cent. `None`, wenn es kein Betrag ist.

    „1.234“ sind eintausend, so schreiben es Banken und Menschen hierzulande.
    """
    text = re.sub(r"\s|€|EUR", "", roh, flags=re.IGNORECASE)
    text = text.replace("−", "-").replace("'", "")
    if text.endswith(("-", "+")):  # manche Banken setzen das Vorzeichen ans Ende
        text = text[-1] + text[:-1]
    m = _DEUTSCH.fullmatch(text) or _ENGLISCH.fullmatch(text)
    if not m or len(text) > 30:
        return None
    ganze = int(re.sub(r"\D", "", m[2]))
    wert = ganze * 100 + int((m[3] or "0").ljust(2, "0"))
    return -wert if m[1] == "-" else wert


def betrag(
    roh: str, name: str = "Betrag", *, leer: int | None = None, null=False, minus=False
) -> int:
    """Wie `cent`, mit Meldung für das Formular. `leer` gilt, wenn nichts eingetragen ist."""
    if not roh.strip() and leer is not None:
        return leer
    wert = cent(roh)
    # „12,345“ ist im Formular ein Tippfehler und keine zwölftausend
    if wert is None or re.fullmatch(r"\D*\d{1,3}(,\d{3})+\D*", roh):
        raise EingabeFehler(f"{name}: Bitte einen Betrag wie 12,50 eingeben.")
    if abs(wert) > BETRAG_MAX:
        raise EingabeFehler(f"{name}: Der Betrag ist zu groß.")
    if wert < 0 and not minus:
        raise EingabeFehler(f"{name}: Bitte ohne Minuszeichen eingeben.")
    if wert == 0 and not null:
        raise EingabeFehler(f"{name}: Der Betrag muss größer als null sein.")
    return wert


def _tausender(zahl: int) -> str:
    return f"{zahl:,}".replace(",", ".")


def euro(wert: int) -> str:
    """1.234,50 € mit echtem Minus und ohne Umbruch vor dem Zeichen."""
    ganze, rest = divmod(abs(wert), 100)
    return f"{'−' if wert < 0 else ''}{_tausender(ganze)},{rest:02d}\u00a0€"


def euro_rund(wert: int) -> str:
    ganze = (abs(wert) + 50) // 100
    return f"{'−' if wert < 0 and ganze else ''}{_tausender(ganze)}\u00a0€"


def eingabe(wert: int | None) -> str:
    """Für ein Eingabefeld: 1234,50."""
    if wert is None:
        return ""
    ganze, rest = divmod(abs(wert), 100)
    return f"{'-' if wert < 0 else ''}{ganze},{rest:02d}"


def prozent(roh: str, name: str = "Zins", hoechstens: int = 30) -> int:
    """„3,45“ in Tausendstel Prozent (3450)."""
    text = roh.strip().removesuffix("%").strip().replace(",", ".")
    if not re.fullmatch(r"\d{1,2}(\.\d{1,3})?", text):
        raise EingabeFehler(f"{name}: Bitte eine Zahl wie 3,45 eingeben.")
    ganze, _, rest = text.partition(".")
    wert = int(ganze) * 1000 + int(rest.ljust(3, "0"))
    if wert > hoechstens * 1000:
        raise EingabeFehler(f"{name}: Höchstens {hoechstens} Prozent.")
    return wert


def prozent_text(wert: int) -> str:
    ganze, rest = divmod(wert, 1000)
    nach = f"{rest:03d}".rstrip("0")
    return f"{ganze},{nach}" if nach else str(ganze)


def geteilt_auf(wert: int, teiler: int) -> int:
    """Aufgerundet: Eine Rücklage soll reichen."""
    return -(-wert // teiler)


# --- Monate ------------------------------------------------------------------------------------


def plus_monate(tag: date, monate: int) -> date:
    """Derselbe Tag im anderen Monat, sonst dessen letzter Tag. Immer vom Anfang aus rechnen:
    So folgt auf den 31. Januar der 28. Februar und dann wieder der 31. März."""
    index = tag.year * 12 + tag.month - 1 + monate
    jahr, monat = divmod(index, 12)
    letzter = calendar.monthrange(jahr, monat + 1)[1]
    return date(jahr, monat + 1, min(tag.day, letzter))


def monatsanfang(tag: date, plus: int = 0) -> date:
    return plus_monate(tag.replace(day=1), plus)


def monatsende(tag: date) -> date:
    return tag.replace(day=calendar.monthrange(tag.year, tag.month)[1])


def monate_zwischen(von: date, bis: date) -> int:
    """Kalendermonate, ohne auf den Tag zu achten."""
    return (bis.year - von.year) * 12 + bis.month - von.month
