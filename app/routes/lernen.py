"""Lernen: die Einheit für heute, Themen mit Lernkarte, Lektionen, Projekte und Prüfungen.

Karteikarten stehen in `app/routes/lernkarten.py`. Fremde Themen gibt es für niemanden: Was die
Person nicht lernt, ist nicht gefunden.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from app import (
    einstellungen,
    ki,
    lernauftrag,
    lernen,
    lernkarten,
    lernplan,
    modellwahl,
    recherche,
)
from app.config import TZ
from app.einstellungen import EingabeFehler
from app.personen import Person
from app.web import angemeldet, hinweis, render, sicheres_ziel


def aktiv(request: Request, person: Person = Depends(angemeldet)) -> int:
    """Nummer der angemeldeten Person."""
    state = request.app.state
    with state.db.lesen() as con:
        if "lernen" not in einstellungen.aktive_bereiche(con, state.bereiche):
            raise HTTPException(404)
    return person.id


router = APIRouter(dependencies=[Depends(aktiv)])
Ich = Depends(aktiv)


def _jetzt() -> datetime:
    return datetime.now(TZ)


def _zu(ziel: str) -> RedirectResponse:
    return RedirectResponse(ziel, status_code=303)


def _oder_404(zeile):
    if zeile is None:
        raise HTTPException(404)
    return zeile


def _seite(request: Request, vorlage: str, status: int = 200, **ctx):
    with request.app.state.db.lesen() as con:
        modell = ki.zugang(con, request.app.state.settings.secret_key) is not None
        ctx["ki_stand"] = ki.stand(con)
    ctx = {"dollar": ki.dollar, "arten": lernplan.ARTEN, "sprachen": lernplan.SPRACHEN} | ctx
    return render(request, f"lernen/{vorlage}.html", status, modell=modell, pfad="/lernen", **ctx)


def _modellnamen(state):
    """Kennung → Name, wie er auch in den Einstellungen steht."""
    with state.db.lesen() as con:
        z = ki.zugang(con, state.settings.secret_key)
    liste = ki.liste(state, z[0]) if z else {}
    return lambda kennung: modellwahl.name(liste, kennung)


def _naechste(request: Request) -> dict:
    """Für Seiten, nach denen von selbst eine Lektion entsteht: was sie ungefähr kostet."""
    return {"naechste": lernauftrag.lektion_ungefaehr(request.app.state)}


def _fertig_neu_laden() -> Response:
    return Response("", media_type="text/html", headers={"HX-Refresh": "true"})


# --- Heute -------------------------------------------------------------------------------------


@router.get("/teile/lernen")
def kachel(request: Request, ich: int = Ich):
    """Auf der Startseite statt unter „Steht an“: Dort sehen beide dasselbe."""
    with request.app.state.db.lesen() as con:
        if not lernkarten.wahl(con, ich).startseite:
            return Response("", media_type="text/html")
        h = lernen.heute(con, ich, _jetzt().date())
    return render(request, "teile/lernen.html", h=h)


@router.get("/lernen")
def heute(request: Request, ich: int = Ich):
    with request.app.state.db.lesen() as con:
        h = lernen.heute(con, ich, _jetzt().date())
        auftraege = {t: s for w in h.wege if (s := lernauftrag.stand(con, t := w.thema["id"]))}
        kerne = {
            s.nr: lernen.lektion(con, ich, s.nr)["kern"]
            for _, s in [*h.wackelt, *h.vorschlaege]
            if s.art == "lektion"
        }
        suchen = recherche.alle(con, ich)
        angebote = lernen.angebote(con, ich)
    return _seite(
        request,
        "heute",
        h=h,
        auftraege=auftraege,
        kerne=kerne,
        plaene=lernen.PLAENE,
        recherchen=suchen,
        angebote=angebote,
        reiter="heute",
    )


# --- Themen ------------------------------------------------------------------------------------


@router.get("/lernen/themen")
def themen(request: Request, ich: int = Ich):
    with request.app.state.db.lesen() as con:
        wege = [lernen.weg(con, ich, t) for t in lernen.themen(con, ich)]
        mit = {w.thema["id"]: lernen.mitlernende(con, ich, w.thema["id"]) for w in wege}
        angebote, suchen = lernen.angebote(con, ich), recherche.alle(con, ich)
        auftraege = {t: s for w in wege if (s := lernauftrag.stand(con, t := w.thema["id"]))}
    return _seite(
        request,
        "themen",
        wege=wege,
        mit=mit,
        angebote=angebote,
        recherchen=suchen,
        auftraege=auftraege,
        reiter="themen",
    )


def _themenform(request: Request, ich: int, status: int = 200, thema=None, werte=None, fehler=None):
    state = request.app.state
    with state.db.lesen() as con:
        vorhanden = {t["vorlage"] for t in lernen.themen(con, ich)}
        kann_suchen = ki.kann_suchen(con, state.settings.secret_key)
        andere = con.execute("SELECT COUNT(*) FROM person WHERE id != ?", (ich,)).fetchone()[0]
        mit = lernen.mitlernende(con, ich, thema["id"]) if thema else []
    return _seite(
        request,
        "themenform",
        status,
        thema=thema,
        werte=werte or {"vorwissen": "neu", "stunden": "2", "tiefe": "guenstig"},
        vorwissen=lernen.VORWISSEN,
        stunden=lernen.STUNDEN,
        tiefen=recherche.TIEFEN,
        kann_suchen=kann_suchen,
        andere=andere,
        mit=mit,
        ich=ich,
        plaene={} if thema else {k: p for k, p in lernen.PLAENE.items() if k not in vorhanden},
        fehler=fehler,
    )


@router.get("/lernen/themen/neu")
def thema_neu(request: Request, ich: int = Ich):
    return _themenform(request, ich)


@router.post("/lernen/themen")
def thema_anlegen(
    request: Request,
    name: str = Form(""),
    ziel: str = Form(""),
    vorwissen: str = Form(""),
    stunden: str = Form("2"),
    gemeinsam: str = Form(""),
    tiefe: str = Form("guenstig"),
    wie: str = Form(""),
    ich: int = Ich,
):
    """`wie`: leer ohne Modell anlegen, „ansehen“ zeigt den Auftrag, „starten“ gibt ihn auf."""
    state = request.app.state
    werte = {"name": name[:200], "ziel": ziel[:400], "vorwissen": vorwissen, "stunden": stunden}
    werte |= {"gemeinsam": bool(gemeinsam), "tiefe": tiefe}
    try:
        a = lernen.angaben_pruefen(name, ziel, vorwissen, stunden)
        if wie not in ("ansehen", "starten"):
            with state.db.schreiben() as con:
                return _zu(f"/lernen/themen/{lernen.thema_anlegen(con, ich, a, bool(gemeinsam))}")
        if tiefe not in recherche.TIEFEN:
            raise EingabeFehler("Bitte auswählen, wie gründlich gesucht wird.")
        a |= {"gemeinsam": bool(gemeinsam), "tiefe": tiefe}
        if wie == "starten":
            return _zu(f"/lernen/recherche/{recherche.beginnen(state, ich, a)}")
        with state.db.lesen() as con:
            if ki.zugang(con, state.settings.secret_key) is None:
                raise EingabeFehler("Es ist kein Sprachmodell verbunden.")
            suche, namen = ki.kann_suchen(con, state.settings.secret_key), ki.namen(con)
    except EingabeFehler as f:
        return _themenform(request, ich, 422, werte=werte, fehler=str(f))
    posten = recherche.schaetzung(state, a, suche)
    auftraege = [("Lernplan schreiben", recherche.planauftrag(a, namen, None if suche else []))]
    if suche:
        auftraege.insert(0, ("Quellen suchen", recherche.sammelauftrag(a, namen)))
    with state.db.lesen() as con:
        grund = ki.stand(con).reicht(recherche.summe(posten))
    return _seite(
        request,
        "rechercheform",
        werte=werte,
        posten=posten,
        summe=recherche.summe_gezeigt(posten),
        modelle=_modellnamen(state),
        auftraege=auftraege,
        tiefe=recherche.TIEFEN[tiefe],
        kann_suchen=suche,
        grund=grund,
    )


@router.post("/lernen/plan")
def plan_uebernehmen(request: Request, plan: str = Form(""), ich: int = Ich):
    if plan not in lernen.PLAENE:
        raise HTTPException(404)
    with request.app.state.db.schreiben() as con:
        tid = lernen.plan_uebernehmen(con, ich, plan)
    hinweis(request, f"„{lernen.PLAENE[plan]['name']}“ liegt bereit.")
    return _zu(f"/lernen/themen/{tid}")


def _thema(request: Request, ich: int, tid: int):
    with request.app.state.db.lesen() as con:
        return _oder_404(lernen.thema(con, ich, tid))


@router.get("/lernen/themen/{tid}")
def thema_seite(request: Request, tid: int, station: str = "", ich: int = Ich):
    with request.app.state.db.lesen() as con:
        t = _oder_404(lernen.thema(con, ich, tid))
        w = lernen.weg(con, ich, t)
        auftrag = lernauftrag.stand(con, tid)
        dort: dict[str, list[str]] = {}
        for p in lernen.mitlernende(con, ich, tid):
            s = lernen.weg(con, p["id"], lernen.thema(con, p["id"], tid)).dran
            if s:
                dort.setdefault(f"{s.art}-{s.nr}", []).append(p["name"])
        gewaehlt = next((s for s in w.stationen if f"{s.art}-{s.nr}" == station), None)
        offen = gewaehlt or w.dran
        x, projekt, quellen = None, None, []
        if offen and offen.art == "lektion":
            x = lernen.lektion(con, ich, offen.nr)
            quellen = lernen.quellen(con, tid, offen.nr)
        elif offen:
            projekt = lernen.stufe(con, ich, offen.nr)
    return _seite(
        request,
        "thema",
        t=t,
        w=w,
        auftrag=auftrag,
        dort=dort,
        gewaehlt=gewaehlt,
        offen=offen,
        x=x,
        projekt=projekt,
        quellen=quellen,
        test=lernen.test(t),
        blatt="karte",
    )


@router.post("/lernen/themen/{tid}/mitlernen")
def mitlernen(request: Request, tid: int, ich: int = Ich):
    with request.app.state.db.schreiben() as con:
        if not lernen.mitlernen(con, ich, tid):
            _oder_404(lernen.thema(con, ich, tid))
    return _zu(f"/lernen/themen/{tid}")


@router.get("/lernen/themen/{tid}/bearbeiten")
def thema_bearbeiten(request: Request, tid: int, ich: int = Ich):
    t = _thema(request, ich, tid)
    return _themenform(request, ich, thema=t, werte=dict(t) | {"stunden": str(t["stunden"])})


@router.post("/lernen/themen/{tid}/bearbeiten")
def thema_aendern(
    request: Request,
    tid: int,
    name: str = Form(""),
    ziel: str = Form(""),
    vorwissen: str = Form(""),
    stunden: str = Form("2"),
    gemeinsam: str = Form(""),
    pause: str = Form(""),
    ich: int = Ich,
):
    t = _thema(request, ich, tid)
    if t["person"] != ich:  # Name, Ziel und Zeit gelten für alle, die Pause nur für mich
        with request.app.state.db.schreiben() as con:
            lernen.pausieren(con, ich, tid, bool(pause))
        hinweis(request, "Gespeichert.")
        return _zu(f"/lernen/themen/{tid}")
    try:
        a = lernen.angaben_pruefen(name, ziel, vorwissen, stunden)
        with request.app.state.db.schreiben() as con:
            lernen.thema_aendern(con, ich, t, a, bool(pause), bool(gemeinsam))
    except EingabeFehler as f:
        werte = {"name": name[:200], "ziel": ziel[:400], "vorwissen": vorwissen, "pause": pause}
        werte |= {"stunden": stunden, "gemeinsam": gemeinsam}
        return _themenform(request, ich, 422, t, werte, str(f))
    hinweis(request, "Thema gespeichert.")
    return _zu(f"/lernen/themen/{tid}")


@router.post("/lernen/themen/{tid}/entfernen")
def thema_entfernen(request: Request, tid: int, ich: int = Ich):
    t = _thema(request, ich, tid)
    with request.app.state.db.schreiben() as con:
        lernen.thema_entfernen(con, ich, t)
    hinweis(request, f"„{t['name']}“ ist gelöscht.")
    return _zu("/lernen/themen")


@router.post("/lernen/themen/{tid}/erzeugen")
def erzeugen(
    request: Request,
    tid: int,
    art: str = Form(""),
    lektion: int | None = Form(None),
    zurueck: str = Form(""),
    ich: int = Ich,
):
    _thema(request, ich, tid)
    if art not in ("plan", "lektion"):
        raise HTTPException(404)
    lernauftrag.beauftragen(request.app.state, tid, art, lektion)
    return _zu(sicheres_ziel(zurueck) if zurueck else f"/lernen/themen/{tid}")


@router.post("/lernen/themen/{tid}/abbrechen")
def abbrechen(request: Request, tid: int, zurueck: str = Form(""), ich: int = Ich):
    _thema(request, ich, tid)
    with request.app.state.db.schreiben() as con:
        lernauftrag.abbrechen(con, tid)
    return _zu(sicheres_ziel(zurueck) if zurueck else f"/lernen/themen/{tid}")


@router.get("/teile/lernen/auftrag/{tid}")
def auftrag(request: Request, tid: int, ich: int = Ich):
    _thema(request, ich, tid)
    with request.app.state.db.lesen() as con:
        s = lernauftrag.stand(con, tid)
    if s is None or not s["laeuft"]:
        return _fertig_neu_laden()
    return render(request, "teile/lernauftrag.html", auftrag=s)


# --- Einstufung --------------------------------------------------------------------------------


@router.get("/lernen/themen/{tid}/einstufung")
def einstufung(request: Request, tid: int, a: str = "", ich: int = Ich):
    """`a` sind die Antworten bisher, eine Ziffer je Frage, x für „Weiß ich nicht“."""
    with request.app.state.db.lesen() as con:
        t = _oder_404(lernen.thema(con, ich, tid))
        w = lernen.weg(con, ich, t)
    fragen = lernen.test(t)
    stufen = [s for s in w.stufen if s.id is not None]
    if not fragen or not stufen:
        raise HTTPException(404)
    antworten = [int(z) if z.isascii() and z.isdigit() else None for z in a[: len(fragen)]]
    return _seite(
        request,
        "einstufung",
        t=t,
        fragen=fragen,
        antworten=antworten,
        bisher=a[: len(antworten)],
        stufen=stufen,
        vorschlag=lernen.vorschlag(fragen, antworten),
        **_naechste(request),
    )


@router.post("/lernen/themen/{tid}/einstufung")
def einstufen(request: Request, tid: int, ab: int = Form(1), ich: int = Ich):
    state = request.app.state
    with state.db.schreiben() as con:
        t = _oder_404(lernen.thema(con, ich, tid))
        if ab not in [s.nr for s in lernen.weg(con, ich, t).stufen if s.id is not None]:
            raise HTTPException(404)
        lernen.einstufen(con, ich, tid, ab)
    lernauftrag.voraus(state, ich, tid)
    hinweis(request, f"Du steigst bei Stufe {ab} ein. Frühere Stufen bleiben offen für dich.")
    return _zu(f"/lernen/themen/{tid}")


# --- Quellen -----------------------------------------------------------------------------------


@router.get("/lernen/themen/{tid}/quellen")
def quellen(request: Request, tid: int, art: str = "", sprache: str = "", ich: int = Ich):
    with request.app.state.db.lesen() as con:
        t = _oder_404(lernen.thema(con, ich, tid))
        alle = lernen.quellen(con, tid)
    da = [q for q in alle if not q["raus"]]
    return _seite(
        request,
        "quellen",
        t=t,
        gezeigt=lernen.quellen_filtern(da, art, sprache),
        gesamt=len(da),
        raus=[q for q in alle if q["raus"]],
        art=art if art in lernplan.ARTEN else "",
        sprache=sprache if sprache in lernplan.SPRACHEN else "",
        blatt="quellen",
    )


@router.post("/lernen/themen/{tid}/quellen/{qid}")
def quelle_setzen(
    request: Request, tid: int, qid: int, raus: str = Form(""), zurueck: str = Form(""), ich=Ich
):
    _thema(request, ich, tid)
    with request.app.state.db.schreiben() as con:
        if not lernen.quelle_setzen(con, tid, qid, bool(raus)):
            raise HTTPException(404)
    return _zu(sicheres_ziel(zurueck) if zurueck else f"/lernen/themen/{tid}/quellen")


# --- Recherche und Freigabe --------------------------------------------------------------------


def _recherche(request: Request, ich: int, rid: int) -> recherche.Auftrag:
    with request.app.state.db.lesen() as con:
        return _oder_404(recherche.holen(con, ich, rid))


def _recherche_seite(request: Request, ich: int, rid: int, status: int = 200, fehler=None):
    state = request.app.state
    r = _recherche(request, ich, rid)
    if r.fertig:
        return _seite(request, "freigabe", status, r=r, fehler=fehler, **_naechste(request))
    kosten = None
    if not r.laeuft:
        with state.db.lesen() as con:
            verbunden = ki.zugang(con, state.settings.secret_key) is not None
            suche = ki.kann_suchen(con, state.settings.secret_key)
        if verbunden:
            kosten = recherche.summe(
                recherche.schaetzung(state, r.angaben, suche and r.quellen != [], r.phase)
            )
    return _seite(request, "recherche", status, r=r, fehler=fehler, kosten=kosten)


@router.get("/lernen/recherche/{rid}")
def recherche_seite(request: Request, rid: int, ich: int = Ich):
    return _recherche_seite(request, ich, rid)


@router.get("/teile/lernen/recherche/{rid}")
def recherche_teil(request: Request, rid: int, ich: int = Ich):
    r = _recherche(request, ich, rid)
    return render(request, "teile/lernrecherche.html", r=r) if r.laeuft else _fertig_neu_laden()


@router.post("/lernen/recherche/{rid}/weiter")
def recherche_weiter(request: Request, rid: int, wie: str = Form(""), ich: int = Ich):
    _recherche(request, ich, rid)
    try:
        recherche.weiter(request.app.state, ich, rid, wie)
    except EingabeFehler as f:
        return _recherche_seite(request, ich, rid, 422, str(f))
    return _zu(f"/lernen/recherche/{rid}")


@router.post("/lernen/recherche/{rid}/abbrechen")
def recherche_abbrechen(request: Request, rid: int, ich: int = Ich):
    _recherche(request, ich, rid)
    with request.app.state.db.schreiben() as con:
        recherche.abbrechen(con, ich, rid)
    return _zu(f"/lernen/recherche/{rid}")


@router.post("/lernen/recherche/{rid}/verwerfen")
def recherche_verwerfen(request: Request, rid: int, ich: int = Ich):
    r = _recherche(request, ich, rid)
    with request.app.state.db.schreiben() as con:
        recherche.verwerfen(con, ich, rid)
    hinweis(request, f"Der Lernplan „{r.angaben['name']}“ ist verworfen.")
    return _zu("/lernen/themen")


@router.post("/lernen/recherche/{rid}/freigeben")
def recherche_freigeben(
    request: Request,
    rid: int,
    lektion: list[str] = Form(default=[]),
    quelle: list[str] = Form(default=[]),
    ich: int = Ich,
):
    state = request.app.state
    try:
        with state.db.schreiben() as con:
            r = _oder_404(recherche.holen(con, ich, rid))
            if not r.fertig:
                raise HTTPException(404)
            tid = recherche.freigeben(con, ich, r, lektion, quelle)
    except EingabeFehler as f:
        return _recherche_seite(request, ich, rid, 422, str(f))
    lernauftrag.voraus(state, ich, tid)
    return _zu(f"/lernen/themen/{tid}")


# --- Lektionen ---------------------------------------------------------------------------------

SCHRITTE = {"lesen": "Lesen", "ueben": "Üben", "karten": "Karten", "fertig": "Fertig"}


@router.get("/lernen/lektion/{lid}")
def lektion_seite(request: Request, lid: int, schritt: str = "", ich: int = Ich):
    state = request.app.state
    with state.db.lesen() as con:
        x = _oder_404(lernen.lektion(con, ich, lid))
        karten = lernkarten.zur_lektion(con, ich, lid)
        schritte = [k for k in SCHRITTE if k != "ueben" or x["uebung"]]
        auftrag = lernauftrag.stand(con, x["thema"])
        quellen = lernen.quellen(con, x["thema"], lid)
        antworten = lernauftrag.antworten(con, ich, lid)
        verbunden = ki.zugang(con, state.settings.secret_key) is not None
        schreiben = lernauftrag.lektion_nachrichten(con, x) if verbunden else []
        tutor = lernauftrag.tutor_nachrichten(con, x, "frage", "") if verbunden else []
    schritt = schritt if schritt in schritte else "lesen"
    kosten = {}
    if verbunden and not lernen.geschrieben(x):
        dazu = 2000 * min(lernauftrag.AUSZUEGE, sum(q["art"] == "web" for q in quellen))
        kosten["lektion"] = ki.schaetzen(
            state, "lektion", schreiben, lernauftrag.LEKTION_ERWARTET, dazu=dazu
        )
    elif verbunden:
        kosten["tutor"] = ki.schaetzen(state, "lektion", tutor, lernauftrag.TUTOR_ERWARTET)
    return _seite(
        request,
        "lektion",
        x=x,
        text=lernen.formatiert(x["inhalt"]),
        uebung=lernen.formatiert(x["uebung"]),
        minuten=lernen.lesezeit(x),
        lesbar=lernen.lesbar(x),
        geschrieben=lernen.geschrieben(x),
        karten=[(k, lernkarten.ohne_luecken(k["frage"])) for k in karten],
        schritte=[(k, SCHRITTE[k]) for k in schritte],
        schritt=schritt,
        danach=(*schritte, "")[schritte.index(schritt) + 1],
        auftrag=auftrag,
        quellen=quellen,
        antworten=[a | {"text": lernen.formatiert(a["antwort"])} for a in antworten],
        schreiben=schreiben,
        tutor=tutor,
        kosten=kosten,
        urteile=lernen.URTEILE,
        frage_max=lernauftrag.FRAGE_MAX,
        **_naechste(request),
    )


@router.post("/lernen/lektion/{lid}/uebung")
def uebung_speichern(request: Request, lid: int, notiz: str = Form(""), ich: int = Ich):
    try:
        with request.app.state.db.schreiben() as con:
            _oder_404(lernen.lektion(con, ich, lid))
            lernen.notiz_speichern(con, ich, lid, notiz)
    except EingabeFehler as f:
        hinweis(request, str(f), "fehler")
        return _zu(f"/lernen/lektion/{lid}?schritt=ueben")
    return _zu(f"/lernen/lektion/{lid}?schritt=karten")


@router.post("/lernen/lektion/{lid}/fertig")
def lektion_fertig(request: Request, lid: int, urteil: str = Form(""), ich: int = Ich):
    state = request.app.state
    try:
        with state.db.schreiben() as con:
            x = _oder_404(lernen.lektion(con, ich, lid))
            lernen.lektion_fertig(con, ich, x, urteil, _jetzt().date())
            neu = len(lernkarten.zur_lektion(con, ich, lid))
    except EingabeFehler as f:
        hinweis(request, str(f), "fehler")
        return _zu(f"/lernen/lektion/{lid}?schritt=fertig")
    if not x["gelernt"]:
        lernauftrag.voraus(state, ich, x["thema"])
        karten = f" {neu} {'Karte ist' if neu == 1 else 'Karten sind'} im Stapel." if neu else ""
        hinweis(request, f"„{x['titel']}“ ist gelernt.{karten}")
    return _zu("/lernen")


@router.post("/lernen/lektion/{lid}/tutor")
def tutor_fragen(
    request: Request,
    lid: int,
    art: str = Form(""),
    text: str = Form(""),
    schritt: str = Form(""),
    ich: int = Ich,
):
    state = request.app.state
    with state.db.lesen() as con:
        x = _oder_404(lernen.lektion(con, ich, lid))
    try:
        lernauftrag.fragen(state, ich, x, None, art, text)
    except EingabeFehler as f:
        hinweis(request, str(f), "fehler")
    wo = f"?schritt={schritt}" if schritt in SCHRITTE else ""
    return _zu(f"/lernen/lektion/{lid}{wo}#tutor")


@router.get("/teile/lernen/tutor/{lid}")
def tutor_teil(request: Request, lid: int, ich: int = Ich):
    with request.app.state.db.lesen() as con:
        _oder_404(lernen.lektion(con, ich, lid))
        laeuft = any(a["laeuft"] for a in lernauftrag.antworten(con, ich, lid))
    if not laeuft:
        return _fertig_neu_laden()
    return render(request, "teile/lerntutor.html", ziel=f"/teile/lernen/tutor/{lid}")


def _lektionform(request: Request, t, x=None, status: int = 200, werte=None, fehler=None):
    werte = werte or (dict(x) if x else {})
    return _seite(request, "lektionform", status, t=t, x=x, werte=werte, fehler=fehler)


def _lektion_speichern(request: Request, ich: int, t, x, *felder: str):
    try:
        with request.app.state.db.schreiben() as con:
            lid = lernen.lektion_speichern(con, ich, t["id"], x, *felder)
    except EingabeFehler as f:
        titel, inhalt, link, uebung = felder
        werte = {"titel": titel[:300], "inhalt": inhalt[:20000], "link": link[:500]}
        return _lektionform(request, t, x, 422, werte | {"uebung": uebung[:5000]}, str(f))
    hinweis(request, "Lektion gespeichert.")
    return _zu(f"/lernen/lektion/{lid}")


@router.get("/lernen/themen/{tid}/lektion")
def lektion_neu(request: Request, tid: int, ich: int = Ich):
    return _lektionform(request, _thema(request, ich, tid))


@router.post("/lernen/themen/{tid}/lektion")
def lektion_anlegen(
    request: Request,
    tid: int,
    titel: str = Form(""),
    inhalt: str = Form(""),
    link: str = Form(""),
    uebung: str = Form(""),
    ich: int = Ich,
):
    t = _thema(request, ich, tid)
    return _lektion_speichern(request, ich, t, None, titel, inhalt, link, uebung)


def _lektion(request: Request, ich: int, lid: int):
    with request.app.state.db.lesen() as con:
        x = _oder_404(lernen.lektion(con, ich, lid))
        return lernen.thema(con, ich, x["thema"]), x


@router.get("/lernen/lektion/{lid}/bearbeiten")
def lektion_bearbeiten(request: Request, lid: int, ich: int = Ich):
    return _lektionform(request, *_lektion(request, ich, lid))


@router.post("/lernen/lektion/{lid}/bearbeiten")
def lektion_aendern(
    request: Request,
    lid: int,
    titel: str = Form(""),
    inhalt: str = Form(""),
    link: str = Form(""),
    uebung: str = Form(""),
    ich: int = Ich,
):
    t, x = _lektion(request, ich, lid)
    return _lektion_speichern(request, ich, t, x, titel, inhalt, link, uebung)


@router.post("/lernen/lektion/{lid}/entfernen")
def lektion_entfernen(request: Request, lid: int, ich: int = Ich):
    t, x = _lektion(request, ich, lid)
    with request.app.state.db.schreiben() as con:
        lernen.lektion_entfernen(con, lid)
    hinweis(request, f"„{x['titel']}“ ist gestrichen.")
    return _zu(f"/lernen/themen/{t['id']}")


# --- Projekt und Prüfung -----------------------------------------------------------------------


def _stufe(con, ich: int, sid: int, teil: str) -> dict:
    s = _oder_404(lernen.stufe(con, ich, sid))
    if not s[teil]:
        raise HTTPException(404)
    return s


@router.get("/lernen/projekt/{sid}")
def projekt(request: Request, sid: int, ich: int = Ich):
    with request.app.state.db.lesen() as con:
        s = _stufe(con, ich, sid, "projekt")
    return _seite(request, "projekt", s=s)


@router.post("/lernen/projekt/{sid}")
def projekt_speichern(
    request: Request,
    sid: int,
    haken: list[str] = Form(default=[]),
    notiz: str = Form(""),
    was: str = Form(""),
    ich: int = Ich,
):
    fehler = ""
    with request.app.state.db.schreiben() as con:
        s = _stufe(con, ich, sid, "projekt")
        try:
            text = lernen.projekt_speichern(con, ich, s, haken, notiz, was, _jetzt().date())
        except EingabeFehler as f:  # die Haken bleiben trotzdem
            fehler = str(f)
    hinweis(request, fehler or text, "warnung" if fehler else "ok")
    fertig = was == "fertig" and not fehler
    return _zu(f"/lernen/themen/{s['thema']}" if fertig else f"/lernen/projekt/{sid}")


@router.get("/lernen/pruefung/{sid}")
def pruefung(request: Request, sid: int, ich: int = Ich):
    with request.app.state.db.lesen() as con:
        s = _stufe(con, ich, sid, "pruefung")
    return _seite(request, "pruefung", s=s)


@router.post("/lernen/pruefung/{sid}")
def pruefung_werten(
    request: Request,
    sid: int,
    f0: str = Form(""),
    f1: str = Form(""),
    f2: str = Form(""),
    f3: str = Form(""),
    f4: str = Form(""),
    ich: int = Ich,
):
    with request.app.state.db.schreiben() as con:
        s = _stufe(con, ich, sid, "pruefung")
        konnte = [f == "ja" for f in (f0, f1, f2, f3, f4)[: len(s["pruefung"])]]
        bestanden = lernen.pruefung_werten(con, ich, s, konnte, _jetzt().date())
    if bestanden:
        hinweis(request, f"Stufe {s['nr']} ist abgeschlossen. {s['koennen']}")
        return _zu(f"/lernen/themen/{s['thema']}")
    hinweis(
        request,
        "Noch nicht ganz. Lies die Lektionen zu den offenen Fragen nach und komm wieder.",
        "warnung",
    )
    return _zu(f"/lernen/themen/{s['thema']}")


# --- Einstellungen -----------------------------------------------------------------------------


def _einstellungen(request: Request, ich: int, status: int = 200, werte=None, fehler=None):
    with request.app.state.db.lesen() as con:
        w, s = lernkarten.wahl(con, ich), ki.stand(con)
    werte = werte or {
        "karten": w.karten,
        "neu": w.neu,
        "behalten": w.behalten,
        "startseite": w.startseite,
        "grenze": s.grenze,
        "geld": f"{s.geld:.2f}".replace(".", ","),
    }
    return _seite(request, "einstellungen", status, werte=werte, fehler=fehler)


@router.get("/lernen/einstellungen")
def einstellungen_seite(request: Request, ich: int = Ich):
    return _einstellungen(request, ich)


def _zahl(roh: str, name: str, von: int, bis: int) -> int:
    roh = roh.strip()[:9]
    if not (roh.isascii() and roh.isdigit() and von <= int(roh) <= bis):
        raise EingabeFehler(f"{name}: Bitte eine ganze Zahl zwischen {von} und {bis} eingeben.")
    return int(roh)


@router.post("/lernen/einstellungen")
def einstellungen_speichern(
    request: Request,
    karten: str = Form(""),
    neu: str = Form(""),
    behalten: str = Form(""),
    startseite: str = Form(""),
    grenze: str = Form(""),
    geld: str = Form(""),
    ich: int = Ich,
):
    verwalter = request.state.person.verwalter
    try:
        w = lernkarten.Wahl(
            _zahl(karten, "Wiederholungen am Tag", *lernkarten.KARTEN_GRENZEN),
            bool(startseite),
            _zahl(neu, "Neue Karten am Tag", *lernkarten.NEU_GRENZEN),
            _zahl(behalten, "Behalten", *lernkarten.BEHALTEN_GRENZEN),
        )
        if verwalter:  # das Geld gehört allen, siehe Verbindungen
            hoechstens = _zahl(grenze, "Anfragen im Monat", 0, ki.GRENZE_MAX)
            cent = ki.geld_lesen(geld)
    except EingabeFehler as f:
        werte = {"karten": karten[:20], "startseite": bool(startseite), "grenze": grenze[:20]}
        werte |= {"neu": neu[:20], "behalten": behalten[:20], "geld": geld[:20]}
        return _einstellungen(request, ich, 422, werte, str(f))
    with request.app.state.db.schreiben() as con:
        lernkarten.wahl_setzen(con, ich, w)
        if verwalter:
            einstellungen.setzen(con, "sprachmodell_grenze", hoechstens)
            einstellungen.setzen(con, "sprachmodell_geld", cent)
    hinweis(request, "Einstellungen gespeichert.")
    return _zu("/lernen/einstellungen")
