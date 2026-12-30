"""Aufträge an das Sprachmodell in eigenen Fäden: Darauf wartet keine Seite.

Die Kennung eines Auftrags steht in der Datenbank und, solange er läuft, hier im Arbeitsspeicher.
Nach einem Neustart fehlt sie hier: So zeigt die Oberfläche „unterbrochen“ statt ewig zu warten.
"""

from __future__ import annotations

import logging
import secrets
import threading
from collections.abc import Callable

log = logging.getLogger("zuhause")
UNTERBROCHEN = "Das wurde unterbrochen, vermutlich durch einen Neustart."
_laufend: set[str] = set()


def kennung() -> str:
    """Gilt ab sofort als laufend. Danach muss `starten` oder `vergessen` folgen."""
    neu = secrets.token_hex(8)
    _laufend.add(neu)
    return neu


def vergessen(k: str) -> None:
    _laufend.discard(k)


def laeuft(k: str) -> bool:
    return k in _laufend


def starten(k: str, arbeit: Callable[..., None], *argumente) -> None:
    def faden() -> None:
        try:
            arbeit(*argumente)
        except Exception:
            log.exception("Auftrag gescheitert")
        finally:
            _laufend.discard(k)

    threading.Thread(target=faden, name="lernauftrag", daemon=True).start()
