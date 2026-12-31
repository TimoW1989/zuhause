"""Was im Hintergrund läuft: Nachrichten aufs Handy über Home Assistant, tägliche Sicherung."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta
from urllib.parse import urljoin

from app import astro, aufnahmen, einstellungen, haushalt, morgen, personen, woche
from app.config import TZ
from app.db import TAEGLICH
from app.dienste import homeassistant
from app.dienste.abruf import DienstFehler, KeineAntwort
from app.routes.astro import begruendung, naechte, ueberschrift

log = logging.getLogger("zuhause")
TAKT_S = 300
VON, BIS = 17, 22  # Uhr
NACHHOLEN = timedelta(hours=3)  # so lange wird eine Nachricht nachgeholt


def astro_melden(state, jetzt: datetime) -> bool:
    """Höchstens eine Nachricht je Abend, und nur, wenn die Nacht gut genug wird."""
    heute = jetzt.astimezone(TZ)
    if not VON <= heute.hour < BIS:
        return False
    with state.db.lesen() as con:
        a = einstellungen.astro(con)
        schon = frozenset(x.objekt.kennung for x in aufnahmen.alle(con))
        aktiv = "astro" in einstellungen.aktive_bereiche(con, state.bereiche)
        gemeldet = einstellungen.lesen(con, "astro_gemeldet")
        ziel = einstellungen.lesen(con, "astro_adresse", "")  # öffnet sich beim Antippen
        v = einstellungen.verbindung(con, "homeassistant", state.settings.secret_key)
    if not (aktiv and a.handy and v) or gemeldet == heute.date().isoformat():
        return False
    n = (naechte(state) or [None])[0]
    if n is None or n.punkte is None or n.punkte < a.ab or not n.fenster:
        return False
    text = f"{n.punkte} von 100. {begruendung(n)}"
    if ziele := [v.objekt.name for v in astro.plan(n, a.ort, *a.bildfeld, schon)]:
        text += f" Plan: {', dann '.join(ziele)}."
    try:
        titel = f"Astro: {ueberschrift(n)}"
        homeassistant.benachrichtigen(v, a.handy, titel, text, state.transport, ziel)
    except KeineAntwort:  # sonst käme sie den ganzen Abend alle fünf Minuten
        log.warning("Astro-Nachricht ohne Bestätigung, sie wird nicht wiederholt")
    with state.db.schreiben() as con:
        einstellungen.setzen(con, "astro_gemeldet", heute.date().isoformat())
    return True


def _je_person(state, jetzt: datetime, was: str, uhr, titel: str, text, pfad: str = "") -> int:
    """Eine Nachricht je Person, höchstens eine am Tag und nur mit Inhalt.

    `uhr` nennt zur Einstellung die Uhrzeit oder nichts, `text` macht aus der Person den Inhalt.
    """
    lokal = jetzt.astimezone(TZ)
    tag, offen = lokal.date(), []
    with state.db.lesen() as con:
        v = einstellungen.verbindung(con, "homeassistant", state.settings.secret_key)
        if not v or "haushalt" not in einstellungen.aktive_bereiche(con, state.bereiche):
            return 0
        for p in personen.alle(con):
            w = haushalt.nachricht_einstellung(con, p.id)
            if not (w["handy"] and uhr(w)):
                continue
            ab = datetime.combine(tag, time.fromisoformat(uhr(w)), TZ)
            schon = haushalt.gemeldet(con, p.id, was) == tag.isoformat()
            if not schon and ab <= lokal < ab + NACHHOLEN:
                adresse = w.get("adresse", "")
                offen.append((p.id, w["handy"], adresse and urljoin(adresse, pfad)))
    verschickt = 0
    for pid, handy, ziel in offen:
        try:
            if inhalt := text(pid):
                homeassistant.benachrichtigen(v, handy, titel, inhalt, state.transport, ziel)
                verschickt += 1
        except KeineAntwort:
            log.warning("%s: Nachricht ohne Bestätigung, sie wird nicht wiederholt", titel)
        except DienstFehler as e:
            log.warning("%s: Nachricht nicht verschickt: %s", titel, e)
            continue
        # auch ohne Text: Was später dazukommt, meldet sich erst beim nächsten Mal
        with state.db.schreiben() as con:
            haushalt.gemeldet_setzen(con, pid, tag, was)
    return verschickt


def haushalt_melden(state, jetzt: datetime) -> int:
    """Morgens, was heute ansteht."""
    tag = jetzt.astimezone(TZ).date()
    return _je_person(
        state,
        jetzt,
        "gemeldet",
        lambda w: w.get("morgens", True) and w["uhr"],
        "Heute zu Hause",
        lambda pid: morgen.text(state, pid, tag),
    )


def woche_melden(state, jetzt: datetime) -> int:
    """Sonntags der Rückblick auf die Woche, für alle, die ihn eingeschaltet haben."""
    if jetzt.astimezone(TZ).weekday() != woche.SONNTAG:
        return 0
    return _je_person(
        state,
        jetzt,
        "rueckblick",
        lambda w: w.get("rueckblick") and w.get("rueckblick_uhr", haushalt.RUECKBLICK_UHR),
        "Eure Woche",
        lambda pid: woche.text(state, pid, jetzt),
        "/haushalt/woche",
    )


def runde(state, jetzt: datetime) -> None:
    """Ein Fehler bei der einen Nachricht hält die anderen nicht auf."""
    for name, melden in (
        ("Astro", astro_melden),
        ("Haushalt", haushalt_melden),
        ("Rückblick", woche_melden),
    ):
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
