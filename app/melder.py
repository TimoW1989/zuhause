"""Nachrichten aufs Handy über Home Assistant, zurzeit nur für gute Astro-Nächte."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from app import einstellungen
from app.config import TZ
from app.dienste import homeassistant
from app.dienste.abruf import DienstFehler
from app.routes.astro import begruendung, naechte, ueberschrift

log = logging.getLogger("zuhause")
TAKT_S = 300
VON, BIS = 17, 22  # Uhr


def astro_melden(state, jetzt: datetime) -> bool:
    """Höchstens eine Nachricht je Abend, und nur, wenn die Nacht gut genug wird."""
    heute = jetzt.astimezone(TZ)
    if not VON <= heute.hour < BIS:
        return False
    with state.db.lesen() as con:
        a = einstellungen.astro(con)
        aktiv = "astro" in einstellungen.aktive_bereiche(con, state.bereiche)
        gemeldet = einstellungen.lesen(con, "astro_gemeldet")
        v = einstellungen.verbindung(con, "homeassistant", state.settings.secret_key)
    if not (aktiv and a.handy and v) or gemeldet == heute.date().isoformat():
        return False
    n = (naechte(state) or [None])[0]
    if n is None or n.punkte is None or n.punkte < a.ab or not n.fenster:
        return False
    text = f"{n.punkte} von 100. {begruendung(n)}"
    homeassistant.benachrichtigen(v, a.handy, f"Astro: {ueberschrift(n)}", text, state.transport)
    with state.db.schreiben() as con:
        einstellungen.setzen(con, "astro_gemeldet", heute.date().isoformat())
    return True


async def schleife(state) -> None:
    while True:
        await asyncio.sleep(TAKT_S)
        try:
            await asyncio.to_thread(astro_melden, state, datetime.now(TZ))
        except DienstFehler as e:
            log.warning("Astro-Nachricht nicht verschickt: %s", e)
        except Exception:
            log.exception("Astro-Nachricht nicht verschickt")
