"""Liest Zahlungsbedingungen, wie sie in Angeboten stehen: Abschläge und Skonto.

Das Ergebnis ist immer nur ein Vorschlag. Was sich nicht sicher lesen lässt, gibt es nicht.
"""

from __future__ import annotations

import re

HUNDERT = 100_000  # Tausendstel Prozent
UEBLICH = [(30_000, "Anzahlung"), (40_000, "Abschlag"), (30_000, "Schlussrechnung")]
_ZAHL = r"\d{1,3}(?:[.,]\d{1,3})?"
_REIHE = re.compile(rf"(?<![\d.,/]){_ZAHL}(?:\s*%?\s*/\s*{_ZAHL})+(?![\d/])")
_SATZ = re.compile(rf"(?<![\d.,])({_ZAHL})\s*(?:%|Prozent\b)", re.IGNORECASE)
_SKONTO = re.compile(
    rf"(?<![\d.,])({_ZAHL})\s*(?:%|Prozent)\s*Skonto\b[^;\n\d]{{0,60}}(\d{{1,3}})\s*(?:Kalender|Werk)?"
    r"-?tage",
    re.IGNORECASE,
)


def _tausendstel(text: str) -> int:
    ganze, _, rest = text.replace(",", ".").partition(".")
    return int(ganze) * 1000 + int(rest.ljust(3, "0"))


def _namen(anzahl: int) -> list[str]:
    if anzahl == 1:
        return ["Gesamtrechnung"]
    mitte = ["Abschlag"] if anzahl == 3 else [f"{i}. Abschlag" for i in range(1, anzahl - 1)]
    return ["Anzahlung", *mitte, "Schlussrechnung"]


def _name(vorgabe: str, zusatz: str) -> str:
    """„40 % bei Lieferung“ wird „Abschlag bei Lieferung“, „30 % Anzahlung“ bleibt so."""
    zusatz = re.sub(r"\s+und$", "", " ".join(zusatz.split()).strip(" .:,-–")).strip()
    if not zusatz:
        return vorgabe
    return (zusatz if zusatz[0].isupper() else f"{vorgabe} {zusatz}")[:60].strip()


def raten(text: str) -> list[tuple[int, str]]:
    """Anteile in Tausendstel Prozent mit Namen, zusammen genau 100 Prozent, sonst nichts."""
    for m in _REIHE.finditer(text):
        werte = [_tausendstel(z) for z in re.findall(_ZAHL, m[0])]
        if sum(werte) == HUNDERT and all(werte) and len(werte) <= 8:
            return list(zip(werte, _namen(len(werte)), strict=True))
    funde = []
    for m in _SATZ.finditer(text):
        zusatz = re.split(r"[;\n]|,(?!\d)|\d+(?:[.,]\d+)?\s*(?:%|Prozent)", text[m.end() :])[0]
        if not re.match(r"\s*Skonto\b", zusatz, re.IGNORECASE):
            funde.append((_tausendstel(m[1]), zusatz))
    if sum(w for w, _ in funde) != HUNDERT or not all(w for w, _ in funde) or len(funde) > 8:
        return []
    namen = _namen(len(funde))
    return [(w, _name(n, z)) for (w, z), n in zip(funde, namen, strict=True)]


def skonto(text: str) -> tuple[int, int] | None:
    """Satz in Tausendstel Prozent und Tage ab der Rechnung."""
    if not (m := _SKONTO.search(text)):
        return None
    satz, tage = _tausendstel(m[1]), int(m[2])
    return (satz, tage) if 0 < satz <= 20_000 and tage else None
