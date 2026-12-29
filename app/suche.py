"""Suche über alle Bereiche.

Eine Quelle ist `(con, text) -> list[Treffer]`. `text` ist getrimmt und mindestens zwei Zeichen
lang.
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


# Kennung des Bereichs → Quelle
QUELLEN: dict[str, Callable[[sqlite3.Connection, str], list[Treffer]]] = {}
