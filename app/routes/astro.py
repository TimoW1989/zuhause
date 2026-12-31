"""Astro: lohnt sich die Nacht, wann genau und wofür."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app import astro, aufnahmen, einstellungen
from app.config import TZ
from app.dienste import wetter
from app.dienste.abruf import DienstFehler
from app.einstellungen import EingabeFehler
from app.haushalt import datum
from app.objekte import ARTEN, OBJEKTE, Objekt
from app.routes.haushalt import eingaben
from app.web import angemeldet, heute, hinweis, render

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


def _mond(m: astro.Mond) -> str:
    if not m.scheint:
        return "Der Mond stört nicht."
    if m.aufgang and not (m.untergang and m.untergang < m.aufgang):
        return f"Der Mond geht um {_uhr(m.aufgang)} Uhr auf ({m.anteil}\u00a0%)."
    if m.untergang:
        return f"Der Mond geht um {_uhr(m.untergang)} Uhr unter ({m.anteil}\u00a0%)."
    return f"Der Mond scheint die ganze Nacht ({m.anteil}\u00a0%)."


def begruendung(n: astro.Nacht) -> str:
    """Zwei kurze Sätze: Himmel in der besten Zeit, sonst wann es dunkel ist, dann der Mond."""
    return f"{_wetter(n)} {_mond(n.mond)}"


def _verlauf(n: astro.Nacht) -> list[dict]:
    """Je dunkler Stunde: wie klar der Himmel ist und ob sie zur besten Zeit gehört."""
    return [
        {
            "uhr": s.beginn.astimezone(TZ).hour,
            "klar": round(100 - s.wetter.wolken),
            "gut": bool(n.fenster and n.fenster[0] <= s.beginn < n.fenster[1]),
            "vorbei": s.vorbei,
        }
        for s in n.stunden
    ]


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
    """Nur wenn sich die Nacht lohnen kann. Sonst leer, dann fällt die Kachel ganz weg."""
    state = request.app.state
    liste, _ = _laden(request)
    n = liste[0] if liste else None
    if n is None or n.urteil not in ("gut", "mittel"):
        return HTMLResponse("")
    with state.db.lesen() as con:
        a = einstellungen.astro(con)
    tipp = next(iter(astro.vorschlaege(n, a.ort, *a.bildfeld)), None)
    return render(
        request,
        "teile/astro.html",
        n=n,
        ueberschrift=ueberschrift(n),
        wetter=_wetter(n),
        mond=_mond(n.mond),
        stunden=_verlauf(n),
        tipp=tipp,
        tipp_zeit=f"{_uhr(tipp.von)} bis {_uhr(tipp.bis)} Uhr" if tipp else "",
        stand=_wetter_stand(state),
    )


@router.get("/astro")
def seite(request: Request):
    liste, fehler = _laden(request)
    ctx = {"fehler": fehler, "n": None, "ohne_ort": liste is None, "pfad": "/astro"}
    if liste:
        n = liste[0]
        with request.app.state.db.lesen() as con:
            a = einstellungen.astro(con)
            bisher = aufnahmen.alle(con)
        ctx |= {
            "n": n,
            "ueberschrift": ueberschrift(n),
            "text": begruendung(n),
            "stand": "" if fehler else _wetter_stand(request.app.state),
            "stunden": _verlauf(n),
            "dunkel": (_uhr(n.dunkel_ab), _uhr(n.dunkel_bis)),
            "objekte": [
                {
                    "v": v,
                    "art": ARTEN[v.objekt.art],
                    "zeit": f"{_uhr(v.von)} bis {_uhr(v.bis)} Uhr",
                    "zuletzt": next((x.tag for x in bisher if x.objekt == v.objekt), None),
                }
                for v in astro.vorschlaege(n, a.ort, *a.bildfeld)
            ],
            "teleskop": a.name,
            "aufnahmen": bisher[:3],
            "datum": lambda t: datum(t, heute()),
            "woche": [
                {"tag": TAGE[x.tag.weekday()], "punkte": x.punkte, "urteil": x.urteil}
                for x in liste
            ],
        }
    return render(request, "astro.html", **ctx)


# --- Objekte und Aufnahmen ---------------------------------------------------------------------


def _eingeschaltet(request: Request) -> None:
    state = request.app.state
    with state.db.lesen() as con:
        if "astro" not in einstellungen.aktive_bereiche(con, state.bereiche):
            raise HTTPException(404)


buch = APIRouter(dependencies=[Depends(_eingeschaltet)])
JE_ADRESSE = {o.adresse: o for o in OBJEKTE}


def _seite(request: Request, vorlage: str, fehler: str = "", **ctx):
    tag = heute()
    ctx |= {"fehler": fehler, "arten": ARTEN, "heute": tag, "datum": lambda t: datum(t, tag)}
    return render(request, f"astro/{vorlage}.html", 422 if fehler else 200, pfad="/astro", **ctx)


def _neu(o: Objekt | None = None) -> dict[str, str]:
    tag = aufnahmen.abend(datetime.now(UTC)).isoformat()
    return {"objekt": o.kennung if o else "", "tag": tag, "minuten": "", "notiz": ""}


def _heute_nacht(request: Request, o: Objekt) -> dict:
    """Wo das Objekt heute steht. Ohne Standort lässt sich das nicht sagen."""
    liste, _ = _laden(request)
    if not liste:
        return {"stand": None}
    with request.app.state.db.lesen() as con:
        a = einstellungen.astro(con)
    v = astro.heute_nacht(o, liste[0], a.ort, *a.bildfeld)
    zeit = f"{_uhr(v.von)} bis {_uhr(v.bis)} Uhr" if v else ""
    passt, _ = astro.passt(o, *a.bildfeld)
    return {"stand": True, "v": v, "zeit": zeit, "passt": passt, "teleskop": a.name}


def _objekt(request: Request, o: Objekt, w: dict | None = None, fehler: str = ""):
    with request.app.state.db.lesen() as con:
        bisher = aufnahmen.alle(con, o)
    summe = sum(a.minuten or 0 for a in bisher)
    return _seite(
        request,
        "objekt",
        fehler,
        o=o,
        aufnahmen=bisher,
        gesamt=aufnahmen.dauer(summe) if summe else "",
        w=w or _neu(o),
        **_heute_nacht(request, o),
    )


def _liste(request: Request, w: dict | None = None, fehler: str = ""):
    with request.app.state.db.lesen() as con:
        bisher = aufnahmen.alle(con)
    return _seite(request, "aufnahmen", fehler, aufnahmen=bisher, objekte=OBJEKTE, w=w or _neu())


def _bearbeiten(request: Request, a, w: dict | None = None, fehler: str = ""):
    w = w or {
        "objekt": a.objekt.kennung,
        "tag": a.tag.isoformat(),
        "minuten": a.minuten or "",
        "notiz": a.notiz,
    }
    return _seite(request, "aufnahme", fehler, a=a, objekte=OBJEKTE, w=w)


def _holen(con, nr: int):
    if (a := aufnahmen.holen(con, nr)) is None:
        raise HTTPException(404)
    return a


@buch.get("/astro/objekte/{adresse}")
def objekt(request: Request, adresse: str):
    if adresse not in JE_ADRESSE:
        raise HTTPException(404)
    return _objekt(request, JE_ADRESSE[adresse])


@buch.get("/astro/aufnahmen")
def liste(request: Request):
    return _liste(request)


@buch.post("/astro/objekte/{adresse}")
def am_objekt(request: Request, adresse: str, w: dict = Depends(eingaben)):
    if (o := JE_ADRESSE.get(adresse)) is None:
        raise HTTPException(404)
    w = _neu() | w | {"objekt": o.kennung}
    try:
        with request.app.state.db.schreiben() as con:
            aufnahmen.speichern(con, None, w, heute())
    except EingabeFehler as f:
        return _objekt(request, o, w, str(f))
    hinweis(request, "Aufnahme festgehalten.")
    return RedirectResponse(f"/astro/objekte/{adresse}", status_code=303)


@buch.post("/astro/aufnahmen")
def neu(request: Request, w: dict = Depends(eingaben)):
    w = {**_neu(), **w}
    try:
        with request.app.state.db.schreiben() as con:
            aufnahmen.speichern(con, None, w, heute())
    except EingabeFehler as f:
        return _liste(request, w, str(f))
    hinweis(request, "Aufnahme festgehalten.")
    return RedirectResponse("/astro/aufnahmen", status_code=303)


@buch.get("/astro/aufnahmen/{nr:int}")
def bearbeiten(request: Request, nr: int):
    with request.app.state.db.lesen() as con:
        a = _holen(con, nr)
    return _bearbeiten(request, a)


@buch.post("/astro/aufnahmen/{nr:int}")
def aendern(request: Request, nr: int, w: dict = Depends(eingaben)):
    with request.app.state.db.lesen() as con:
        a = _holen(con, nr)
    w = {**_neu(), **w}
    try:
        with request.app.state.db.schreiben() as con:
            _holen(con, nr)
            a = aufnahmen.speichern(con, nr, w, heute())
    except EingabeFehler as f:
        return _bearbeiten(request, a, w, str(f))
    hinweis(request, "Gespeichert.")
    return RedirectResponse(f"/astro/objekte/{a.objekt.adresse}", status_code=303)


@buch.post("/astro/aufnahmen/{nr:int}/entfernen")
def entfernen(request: Request, nr: int):
    with request.app.state.db.schreiben() as con:
        a = _holen(con, nr)
        aufnahmen.entfernen(con, nr)
    hinweis(request, "Aufnahme gelöscht.")
    return RedirectResponse(f"/astro/objekte/{a.objekt.adresse}", status_code=303)


router.include_router(buch)
