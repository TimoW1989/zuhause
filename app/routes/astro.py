"""Astro: lohnt sich die Nacht, wann genau und wofür."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request

from app import astro, einstellungen
from app.config import TZ
from app.dienste import wetter
from app.dienste.abruf import DienstFehler
from app.objekte import ARTEN
from app.web import angemeldet, render

router = APIRouter(dependencies=[Depends(angemeldet)])

log = logging.getLogger("zuhause")
OHNE_WETTER = "Der Wetterdienst antwortet gerade nicht. Dunkelheit, Mond und Objekte stimmen."
TAGE = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
URTEILE = {
    "gut": "Lohnt sich",
    "mittel": "Vielleicht",
    "schlecht": "Lohnt sich nicht",
    "unbekannt": "Keine Vorhersage",
}


def _uhr(t: datetime, minuten: bool = True) -> str:
    t = t.astimezone(TZ)
    return f"{t:%H:%M}" if minuten else str(t.hour)


def ueberschrift(n: astro.Nacht) -> str:
    text = URTEILE[n.urteil]
    if n.urteil in ("gut", "mittel") and n.fenster:
        text += f", {_uhr(n.fenster[0], False)} bis {_uhr(n.fenster[1], False)} Uhr"
    return text


def _himmel(wolken: float) -> str:
    for grenze, text in ((15, "Klar"), (35, "Meist klar"), (65, "Wolkig")):
        if wolken <= grenze:
            return text
    return "Bedeckt"


def _wetter(n: astro.Nacht) -> str:
    offen = [s for s in n.stunden if not s.vorbei]
    zeit = [s for s in offen if n.fenster and n.fenster[0] <= s.beginn < n.fenster[1]] or offen
    if not zeit:
        art = "Dunkel" if n.ganz_dunkel else "Dämmrig, nie ganz dunkel,"
        return f"{art} von {_uhr(n.dunkel_ab)} bis {_uhr(n.dunkel_bis)} Uhr."
    mittel = lambda f: sum(f(s.wetter) for s in zeit) / len(zeit)  # noqa: E731
    wind = mittel(lambda w: w.wind)
    teile = [_himmel(mittel(lambda w: w.wolken))]
    if any(s.wetter.regen > 0 for s in zeit):
        teile.append("Regen möglich")
    teile.append("wenig Wind" if wind < 12 else "etwas Wind" if wind < 25 else "viel Wind")
    if mittel(lambda w: w.feuchte) >= 92:
        teile.append("Tau möglich")
    return f"{', '.join(teile)}."


def begruendung(n: astro.Nacht) -> str:
    """Zwei kurze Sätze: Himmel in der besten Zeit, sonst wann es dunkel ist, dann der Mond."""
    m = n.mond
    if not m.scheint:
        mond = "Der Mond stört nicht."
    elif m.aufgang and not (m.untergang and m.untergang < m.aufgang):
        mond = f"Der Mond geht um {_uhr(m.aufgang)} Uhr auf ({m.anteil}\u00a0%)."
    elif m.untergang:
        mond = f"Der Mond geht um {_uhr(m.untergang)} Uhr unter ({m.anteil}\u00a0%)."
    else:
        mond = f"Der Mond scheint die ganze Nacht ({m.anteil}\u00a0%)."
    return f"{_wetter(n)} {mond}"


def _vorhersage(state, ort):
    """Die Vorhersage und wann sie geholt wurde."""
    return state.speicher.holen(
        ("wetter", ort),
        1800,
        lambda: (wetter.vorhersage(ort, state.transport), datetime.now(UTC)),
    )


def _wetter_stand(state) -> str:
    with state.db.lesen() as con:
        ort = einstellungen.astro(con).ort
    return _uhr(_vorhersage(state, ort)[1])


def naechte(state) -> list[astro.Nacht] | None:
    """`None`, solange kein Standort eingetragen ist."""
    with state.db.lesen() as con:
        ort = einstellungen.astro(con).ort
    if ort is None:
        return None
    vorhersage, _ = _vorhersage(state, ort)
    return astro.naechste(ort, vorhersage, datetime.now(UTC))


def _laden(request: Request):
    """Ohne Wetterdienst bleiben Dunkelheit, Mond und Objekte, sie sind gerechnet."""
    state = request.app.state
    with state.db.lesen() as con:
        if "astro" not in einstellungen.aktive_bereiche(con, state.bereiche):
            raise HTTPException(404)
        ort = einstellungen.astro(con).ort
    try:
        return naechte(state), None
    except DienstFehler as e:
        log.warning("Astro ohne Wetter: %s", e)
        return astro.naechste(ort, {}, datetime.now(UTC)), OHNE_WETTER


@router.get("/teile/astro")
def kachel(request: Request):
    liste, fehler = _laden(request)
    n = liste[0] if liste else None
    return render(
        request,
        "teile/astro.html",
        n=n,
        fehler=fehler,
        ueberschrift=ueberschrift(n) if n else "",
        text=begruendung(n) if n else "",
        stand=_wetter_stand(request.app.state) if n and not fehler else "",
    )


@router.get("/astro")
def seite(request: Request):
    liste, fehler = _laden(request)
    ctx = {"fehler": fehler, "n": None, "ohne_ort": liste is None, "pfad": "/astro"}
    if liste:
        n = liste[0]
        with request.app.state.db.lesen() as con:
            a = einstellungen.astro(con)
        ctx |= {
            "n": n,
            "ueberschrift": ueberschrift(n),
            "text": begruendung(n),
            "stand": "" if fehler else _wetter_stand(request.app.state),
            "stunden": [
                {
                    "uhr": s.beginn.astimezone(TZ).hour,
                    "klar": round(100 - s.wetter.wolken),
                    "gut": bool(n.fenster and n.fenster[0] <= s.beginn < n.fenster[1]),
                    "vorbei": s.vorbei,
                }
                for s in n.stunden
            ],
            "dunkel": (_uhr(n.dunkel_ab), _uhr(n.dunkel_bis)),
            "objekte": [
                {
                    "v": v,
                    "art": ARTEN[v.objekt.art],
                    "zeit": f"{_uhr(v.von)} bis {_uhr(v.bis)} Uhr",
                }
                for v in astro.vorschlaege(n, a.ort, *a.bildfeld)
            ],
            "teleskop": a.name,
            "woche": [
                {"tag": TAGE[x.tag.weekday()], "punkte": x.punkte, "urteil": x.urteil}
                for x in liste
            ],
        }
    return render(request, "astro.html", **ctx)
