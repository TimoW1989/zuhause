"""Was heute und in den nächsten Tagen ansteht, aus allen Bereichen an einer Stelle.

Eine Quelle ist `(con, heute) -> list[Punkt]` und liefert nur, was jetzt Aufmerksamkeit braucht.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, order=True)
class Punkt:
    faellig: date
    titel: str
    text: str  # kurz: wann, wer
    ziel: str  # Adresse in der App
    symbol: str = "haken"
    erledigen: str = ""  # Adresse für POST, dann lässt es sich auf der Startseite abhaken
    zuruecknehmen: str = ""  # gerade erledigt: Adresse für POST, die es rückgängig macht
    gleich: str = ""  # Kennt ein anderer Bereich dieselbe Sache, steht hier bei beiden dasselbe


# Wer gerade hinsieht, falls eine Quelle für jede Person anders auswählt
PERSON: ContextVar[int | None] = ContextVar("person", default=None)
# Kennung des Bereichs → Quelle
QUELLEN: dict[str, Callable[[sqlite3.Connection, date], list[Punkt]]] = {}


def alle(con: sqlite3.Connection, heute: date, aktive: list[str]) -> list[Punkt]:
    punkte = sorted(p for k, quelle in QUELLEN.items() if k in aktive for p in quelle(con, heute))
    # Von zweien bleibt das, was sich hier abhaken lässt
    abhakbar = {p.gleich for p in punkte if p.gleich and p.erledigen}
    return [p for p in punkte if p.erledigen or p.gleich not in abhakbar]
