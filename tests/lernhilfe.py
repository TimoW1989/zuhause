"""Gemeinsames der Tests zum Lernen."""

import threading
from datetime import datetime

from app import lernen, lernkarten
from app.config import TZ
from tests.attrappen import MODELL, OPENROUTER, TOKEN

MONTAG = datetime(2026, 12, 28, 7, tzinfo=TZ)
ASTRO = "astrofotografie-stufen"


def modell_verbinden(c, adresse=MODELL, **anders):
    daten = {"adresse": adresse, "schluessel": TOKEN, "modell": "beispiel/klein"}
    if adresse == OPENROUTER:
        daten["modell"] = "anthropic/claude-haiku-5.5"
    return c.post("/einstellungen/verbindungen/sprachmodell", data=daten | anders)


def warten():
    """Bis alle Aufträge fertig sind; ein Auftrag kann den nächsten nach sich ziehen."""
    while faeden := [t for t in threading.enumerate() if t.name == "lernauftrag"]:
        for t in faeden:
            t.join(10)
            assert not t.is_alive()


def lesen(c, f, *args):
    with c.app.state.db.lesen() as con:
        return f(con, *args)


def ausfuehren(c, sql, *werte):
    with c.app.state.db.schreiben() as con:
        return con.execute(sql, werte).fetchall()


def fragen(attrappen):
    """Nur, was Geld kosten kann."""
    return [r for r in attrappen.aufrufe if r.url.path.endswith("/chat/completions")]


def heute(c, uhr, person=1):
    return lesen(c, lernen.heute, person, uhr["jetzt"].date())


def bewerten(c, uhr, note, person=1):
    """Beantwortet die Karte, die gerade oben liegt, über den Knopf der Seite."""
    z = heute(c, uhr, person).stapel.abfragen[0]
    r = c.post(f"/lernen/stapel/{z['id']}/note", data={"note": note, "gesehen": z["antworten"]})
    assert r.status_code == 303
    return z, r


def stapel(c, person=1):
    return lesen(c, lernkarten.abfragen, person)


def karten(c, n, tid=1):
    for i in range(n):
        r = c.post(f"/lernen/themen/{tid}/karte", data={"frage": f"Frage {i}", "antwort": "A"})
        assert r.status_code == 303


def thema(c, **anders):
    daten = {"name": "Brot", "ziel": "Gutes Brot backen", "vorwissen": "neu", **anders}
    r = c.post("/lernen/themen", data=daten)
    warten()
    return r
