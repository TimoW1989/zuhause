"""Suche über alle Bereiche.

Eine Quelle ist `(con, text) -> list[Treffer]`. `text` ist getrimmt und mindestens zwei Zeichen
lang. Was nur einer Person gehört, steht in `PERSOENLICH` und bekommt deren Nummer dazu. Quellen
fragen nur die eigene Datenbank. Wer darüber hinaus eine eigene, langsamere Suche hat, steht in
`WEITER` mit Aufschrift und Adresse (`?q=…`).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Treffer:
    titel: str
    text: str
    ziel: str
    bereich: str  # Name zum Gruppieren


JE_BEREICH = 20

# Kennung des Bereichs → Quelle
QUELLEN: dict[str, Callable[[sqlite3.Connection, str], list[Treffer]]] = {}
PERSOENLICH: dict[str, Callable[[sqlite3.Connection, str, int], list[Treffer]]] = {}
WEITER: dict[str, tuple[str, str]] = {}


def muster(text: str) -> str:
    """Für `LIKE … ESCAPE '!'`: `%` und `_` zählen als normale Zeichen."""
    return "%" + text.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


def alle(
    con: sqlite3.Connection, text: str, person: int, aktive: list[str]
) -> dict[str, list[Treffer]]:
    out: dict[str, list[Treffer]] = {}
    for k in aktive:
        treffer = QUELLEN[k](con, text) if k in QUELLEN else []
        treffer += PERSOENLICH[k](con, text, person) if k in PERSOENLICH else []
        for t in treffer[:JE_BEREICH]:
            out.setdefault(t.bereich, []).append(t)
    return out
