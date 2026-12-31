"""Astro: lohnt sich die Nacht, wann genau und wofür."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app import astro, aufnahmen, einstellungen, himmel
from app.config import TZ
from app.dienste import immich, wetter
from app.dienste.abruf import DienstFehler
from app.einstellungen import EingabeFehler
from app.haushalt import datum
from app.objekte import ARTEN, OBJEKTE, Objekt
from app.routes.haushalt import eingaben
from app.routes.start import MONATE, WOCHENTAGE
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
    zeit = [s for s in offen if n.in_bester_zeit(s)] or offen
    if not zeit:
        art = "Dunkel" if n.ganz_dunkel else "Dämmrig, nie ganz dunkel,"
        return f"{art} von {_uhr(n.dunkel_ab)} bis {_uhr(n.dunkel_bis)} Uhr."
    mittel = lambda f: sum(f(s.wetter) for s in zeit) / len(zeit)  # noqa: E731
    wind = mittel(lambda w: w.wind)
    schleier = sum(s.wetter.nur_schleier for s in zeit) * 2 > len(zeit)
    teile = ["Hohe Schleierwolken" if schleier else _himmel(mittel(lambda w: w.bedeckung))]
    if any(s.wetter.regen > 0 for s in zeit):
        teile.append("Regen möglich")
    teile.append("wenig Wind" if wind < 12 else "etwas Wind" if wind < 25 else "viel Wind")
    if (tau := mittel(lambda w: w.tau)) >= 0.45:
        teile.append("Tau wahrscheinlich" if tau >= 0.75 else "Tau möglich")
    return f"{', '.join(teile)}."


def _mond(m: astro.Mond) -> str:
    if not m.scheint or m.anteil < 10:  # eine schmale Sichel macht den Himmel nicht hell
        return "Der Mond stört nicht."
    if m.aufgang and not (m.untergang and m.untergang < m.aufgang):
        return f"Der Mond geht um {_uhr(m.aufgang)} Uhr auf ({m.anteil}\u00a0%)."
    if m.untergang:
        return f"Der Mond geht um {_uhr(m.untergang)} Uhr unter ({m.anteil}\u00a0%)."
    return f"Der Mond scheint die ganze Nacht ({m.anteil}\u00a0%)."


def begruendung(n: astro.Nacht) -> str:
    """Zwei kurze Sätze: Himmel in der besten Zeit, sonst wann es dunkel ist, dann der Mond."""
    return f"{_wetter(n)} {_mond(n.mond)}"


def _naechste_gute(n: astro.Nacht) -> str:
    von, bis = (_uhr(t, False) for t in n.fenster)
    return f"{WOCHENTAGE[n.tag.weekday()]}, {von} bis {bis} Uhr, {n.punkte} Punkte"


def _monate(o: Objekt, ort) -> str:
    if (m := astro.beste_monate(o, ort)) is None:
        return "Steht das ganze Jahr hoch genug."
    return f"Am besten von {MONATE[m[0] - 1]} bis {MONATE[m[1] - 1]}."


def _zeit(v) -> str:
    return f"{_uhr(v.von)} bis {_uhr(v.bis)} Uhr"


def _anlaesse(state, a: einstellungen.Astro) -> list[himmel.Anlass]:
    """Ein halber Tag im Speicher: Die Rechnung dauert einen Moment und ändert sich kaum."""
    jetzt = datetime.now(UTC)
    liste = state.speicher.holen(
        ("himmel", a.ort, a.bildfeld, jetzt.astimezone(TZ).date()),
        43200,
        lambda: himmel.anlaesse(a.ort, jetzt, a.bildfeld[0]),
    )
    return [x for x in liste if x.abend >= aufnahmen.abend(jetzt)]


def _mondziel(n: astro.Nacht, ort) -> dict | None:
    if (m := astro.mond_als_ziel(n, ort)) is None:
        return None
    if n.mond.anteil < 85:
        text = "An der Schattengrenze sind die Krater am schönsten."
    else:
        text = "Fast voll: wenig Schatten, dafür helle Strahlen um die jungen Krater."
    return {"m": m, "zeit": _zeit(m), "text": text, "form": n.mond.form, "anteil": n.mond.anteil}


def _verlauf(n: astro.Nacht) -> list[dict]:
    """Je dunkler Stunde: ihre Punkte und ob sie zur besten Zeit gehört."""
    return [
        {
            "uhr": s.beginn.astimezone(TZ).hour,
            "punkte": s.punkte,
            "gut": n.in_bester_zeit(s),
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
    """Nur ab der eingestellten Punktzahl. Sonst leer, dann fällt die Kachel ganz weg."""
    state = request.app.state
    liste, _ = _laden(request)
    n = liste[0] if liste else None
    with state.db.lesen() as con:
        a = einstellungen.astro(con)
        schon = frozenset(x.objekt.kennung for x in aufnahmen.alle(con))
    if n is None or n.punkte is None or n.punkte < a.kachel_ab:
        return HTMLResponse("")
    ziele = [] if n.urteil == "schlecht" else astro.vorschlaege(n, a.ort, *a.bildfeld, schon)
    tipp = ziele[0] if ziele else None
    return render(
        request,
        "teile/astro.html",
        n=n,
        ueberschrift=ueberschrift(n),
        wetter=_wetter(n),
        mond=_mond(n.mond),
        stunden=_verlauf(n),
        tipp=tipp,
        tipp_zeit=_zeit(tipp) if tipp else "",
        anlass=next((x.titel for x in _anlaesse(state, a) if x.abend == n.tag), ""),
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
        gute = next((x for x in liste[1:] if x.urteil == "gut"), None)
        # Heute wird es nichts: dann gleich zeigen, was in der nächsten guten Nacht passt
        ziel = gute if gute and n.urteil == "schlecht" else n
        minuten = {}
        for x in bisher:
            minuten[x.objekt.kennung] = minuten.get(x.objekt.kennung, 0) + (x.minuten or 0)
        schon = frozenset(minuten)
        plan = astro.plan(ziel, a.ort, *a.bildfeld, schon)
        im_plan = {v.objekt for v in plan}
        ctx |= {
            "n": n,
            "ueberschrift": ueberschrift(n),
            "text": begruendung(n),
            "stand": "" if fehler else _wetter_stand(request.app.state),
            "stunden": _verlauf(n),
            "dunkel": (_uhr(n.dunkel_ab), _uhr(n.dunkel_bis)),
            "naechste_gute": _naechste_gute(gute) if gute else "",
            "ziel_tag": "" if ziel is n else WOCHENTAGE[ziel.tag.weekday()],
            "plan": [{"v": v, "art": ARTEN[v.objekt.art], "zeit": _zeit(v)} for v in plan],
            "mondziel": _mondziel(ziel, a.ort),
            "anlaesse": _anlaesse(request.app.state, a),
            "objekte": [
                {
                    "v": v,
                    "art": ARTEN[v.objekt.art],
                    "zeit": _zeit(v),
                    "bisher": aufnahmen.dauer(m) if (m := minuten.get(v.objekt.kennung)) else "",
                    "zuletzt": next((x.tag for x in bisher if x.objekt == v.objekt), None),
                }
                for v in astro.vorschlaege(ziel, a.ort, *a.bildfeld, schon)
                if v.objekt not in im_plan
            ],
            "teleskop": a.name,
            "aufnahmen": bisher[:3],
            "datum": lambda t: datum(t, heute()),
            "woche": [
                {
                    "tag": TAGE[x.tag.weekday()],
                    "punkte": x.punkte,
                    "urteil": x.urteil,
                    "zeit": [_uhr(t, False) for t in x.fenster] if x.urteil == "gut" else [],
                }
                for x in liste[1:]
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
    zeit = _zeit(v) if v else ""
    passt, _ = astro.passt(o, *a.bildfeld)
    return {
        "stand": True,
        "v": v,
        "zeit": zeit,
        "passt": passt,
        "teleskop": a.name,
        "monate": _monate(o, a.ort),
    }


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
        album = einstellungen.astro(con).album
    return _seite(
        request,
        "aufnahmen",
        fehler,
        aufnahmen=bisher,
        objekte=OBJEKTE,
        w=w or _neu(),
        album=album,
    )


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


# --- Bilder aus Immich -------------------------------------------------------------------------

BILDER_JE_SEITE = 6


def _album(request: Request) -> tuple[einstellungen.Verbindung, str]:
    state = request.app.state
    with state.db.lesen() as con:
        v = einstellungen.verbindung(con, "immich", state.settings.secret_key)
        album = einstellungen.astro(con).album
    if v is None or not album:
        raise HTTPException(404)
    return v, album


def _albumbilder(request: Request) -> list[immich.AlbumBild]:
    v, album = _album(request)
    state = request.app.state
    return state.speicher.holen(
        ("astroalbum", v.adresse, album),
        120,
        lambda: immich.albumbilder(v, album, state.transport),
    )


@buch.get("/teile/astro/bilder")
def neue_bilder(request: Request):
    """Bilder aus dem Album, die noch zu keiner Aufnahme gehören."""
    offen, fehler = [], ""
    try:
        bilder = _albumbilder(request)
        with request.app.state.db.lesen() as con:
            fertig = aufnahmen.erledigte_bilder(con)
        offen = [b for b in bilder if b.kennung not in fertig]
    except DienstFehler as e:
        fehler = str(e)
    return render(
        request,
        "astro/bilder.html",
        bilder=[
            {
                "b": b,
                "objekt": o.kennung if (o := aufnahmen.erraten(b.datei)) else "",
                "tag": aufnahmen.abend(b.aufgenommen.replace(tzinfo=TZ)).isoformat(),
            }
            for b in offen[:BILDER_JE_SEITE]
        ],
        mehr=max(0, len(offen) - BILDER_JE_SEITE),
        fehler=fehler,
        arten=ARTEN,
        objekte=OBJEKTE,
        heute=heute(),
    )


def _aus_album(request: Request, kennung: str) -> None:
    """Nur Bilder aus dem gewählten Album, sonst käme man an alles in Immich."""
    try:
        if any(b.kennung == kennung for b in _albumbilder(request)):
            return
    except DienstFehler as e:
        raise HTTPException(502, str(e)) from None
    raise HTTPException(404)


@buch.post("/astro/bilder/{kennung}")
def bild_festhalten(request: Request, kennung: str, w: dict = Depends(eingaben)):
    _aus_album(request, kennung)
    try:
        with request.app.state.db.schreiben() as con:
            if kennung not in aufnahmen.erledigte_bilder(con):  # zweimal getippt
                aufnahmen.bild_uebernehmen(con, kennung, w, heute())
    except EingabeFehler as f:
        hinweis(request, str(f), "fehler")
    else:
        hinweis(request, "Aufnahme mit Bild festgehalten.")
    return RedirectResponse("/astro/aufnahmen", status_code=303)


@buch.post("/astro/bilder/{kennung}/weglegen")
def bild_weglegen(request: Request, kennung: str):
    _aus_album(request, kennung)
    with request.app.state.db.schreiben() as con:
        aufnahmen.bild_weglegen(con, kennung)
    hinweis(request, "Das Bild wird nicht mehr vorgeschlagen. In Immich bleibt es.")
    return RedirectResponse("/astro/aufnahmen", status_code=303)


@buch.get("/astro/bild/{groesse}/{kennung}")
def bild(request: Request, groesse: str, kennung: str):
    """Reicht das Bild durch, der Schlüssel für Immich bleibt auf dem Server."""
    state = request.app.state
    if groesse not in ("klein", "gross"):
        raise HTTPException(404)
    with state.db.lesen() as con:
        v = einstellungen.verbindung(con, "immich", state.settings.secret_key)
        bekannt = any(a.bild == kennung for a in aufnahmen.alle(con))
    if v is None:
        raise HTTPException(404)
    if not bekannt:
        _aus_album(request, kennung)
    art = "thumbnail" if groesse == "klein" else "preview"
    try:
        inhalt, typ = immich.bild(v, kennung, state.transport, art)
    except DienstFehler:
        raise HTTPException(502, "Das Bild lässt sich gerade nicht laden") from None
    return Response(
        inhalt, media_type=typ, headers={"Cache-Control": "private, max-age=604800, immutable"}
    )


router.include_router(buch)
