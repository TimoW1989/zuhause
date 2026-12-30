"""Was im Hintergrund läuft: Nachrichten aufs Handy über Home Assistant, tägliche Sicherung."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta

from app import einstellungen, haushalt, morgen, personen
from app.config import TZ
from app.db import TAEGLICH
from app.dienste import homeassistant
from app.dienste.abruf import DienstFehler, KeineAntwort
from app.routes.astro import begruendung, naechte, ueberschrift

log = logging.getLogger("zuhause")
TAKT_S = 300
VON, BIS = 17, 22  # Uhr
MORGEN = timedelta(hours=3)  # so lange wird die Sammelnachricht nachgeholt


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
    try:
        titel = f"Astro: {ueberschrift(n)}"
        homeassistant.benachrichtigen(v, a.handy, titel, text, state.transport)
    except KeineAntwort:  # sonst käme sie den ganzen Abend alle fünf Minuten
        log.warning("Astro-Nachricht ohne Bestätigung, sie wird nicht wiederholt")
    with state.db.schreiben() as con:
        einstellungen.setzen(con, "astro_gemeldet", heute.date().isoformat())
    return True


def haushalt_melden(state, jetzt: datetime) -> int:
    """Morgens eine Nachricht je Person, höchstens eine am Tag und nur, wenn etwas fällig ist."""
    lokal = jetzt.astimezone(TZ)
    tag, offen = lokal.date(), []
    with state.db.lesen() as con:
        v = einstellungen.verbindung(con, "homeassistant", state.settings.secret_key)
        if not v or "haushalt" not in einstellungen.aktive_bereiche(con, state.bereiche):
            return 0
        for p in personen.alle(con):
            w = haushalt.nachricht_einstellung(con, p.id)
            ab = datetime.combine(tag, time.fromisoformat(w["uhr"]), TZ)
            schon = haushalt.gemeldet(con, p.id) == tag.isoformat()
            if w["handy"] and not schon and ab <= lokal < ab + MORGEN:
                offen.append((p.id, w["handy"], w.get("adresse", "")))
    verschickt = 0
    for pid, handy, ziel in offen:
        try:
            if text := morgen.text(state, pid, tag):
                homeassistant.benachrichtigen(
                    v, handy, "Heute zu Hause", text, state.transport, ziel
                )
                verschickt += 1
        except KeineAntwort:
            log.warning("Haushalt-Nachricht ohne Bestätigung, sie wird nicht wiederholt")
        except DienstFehler as e:
            log.warning("Haushalt-Nachricht nicht verschickt: %s", e)
            continue
        # auch ohne Text: Was später dazukommt, meldet sich erst morgen
        with state.db.schreiben() as con:
            haushalt.gemeldet_setzen(con, pid, tag)
    return verschickt


def runde(state, jetzt: datetime) -> None:
    """Ein Fehler bei der einen Nachricht hält die andere nicht auf."""
    for name, melden in (("Astro", astro_melden), ("Haushalt", haushalt_melden)):
        try:
            melden(state, jetzt)
        except DienstFehler as e:
            log.warning("%s-Nachricht nicht verschickt: %s", name, e)
        except Exception:
            log.exception("%s-Nachricht nicht verschickt", name)


def sichern(state, jetzt: datetime) -> None:
    try:
        state.db.sichern(f"tag-{jetzt.astimezone(TZ).date()}", TAEGLICH)
    except Exception:
        log.exception("Die tägliche Sicherung der Datenbank ist fehlgeschlagen")


async def schleife(state) -> None:
    while True:
        await asyncio.to_thread(sichern, state, datetime.now(TZ))
        await asyncio.sleep(TAKT_S)
        await asyncio.to_thread(runde, state, datetime.now(TZ))
