"""Lernen: die Einheit für heute, Themen, Lektionen und Karten der angemeldeten Person."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from app import einstellungen, lernauftrag, lernen
from app.config import TZ
from app.einstellungen import EingabeFehler
from app.personen import Person
from app.web import angemeldet, hinweis, render, sicheres_ziel


def aktiv(request: Request, person: Person = Depends(angemeldet)) -> int:
    """Nummer der angemeldeten Person. Fremde Themen gibt es für sie nicht."""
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
        modell = lernauftrag.zugang(con, request.app.state.settings.secret_key) is not None
    return render(request, f"lernen/{vorlage}.html", status, modell=modell, pfad="/lernen", **ctx)


# --- Heute -------------------------------------------------------------------------------------


@router.get("/teile/lernen")
def kachel(request: Request, ich: int = Ich):
    """Auf der Startseite statt unter „Steht an“: Dort sehen beide dasselbe."""
    with request.app.state.db.lesen() as con:
        if not lernen.wahl(con, ich).startseite:
            return Response("", media_type="text/html")
        h = lernen.heute(con, ich, _jetzt().date())
    return render(request, "teile/lernen.html", h=h)


@router.get("/lernen")
def heute(request: Request, ich: int = Ich):
    with request.app.state.db.lesen() as con:
        h = lernen.heute(con, ich, _jetzt().date())
        auftraege = {t["id"]: s for t in h.themen if (s := lernauftrag.stand(con, t["id"]))}
    return _seite(
        request,
        "heute",
        h=h,
        auftraege=auftraege,
        plaene=lernen.PLAENE,
        minuten=lernen.lesezeit,
        fertig=lernen.fertig,
    )


@router.post("/lernen/karte/{kid}/note")
def bewerten(request: Request, kid: int, note: str = Form(""), ich: int = Ich):
    with request.app.state.db.schreiben() as con:
        k = _oder_404(lernen.karte(con, ich, kid))
        try:
            lernen.bewerten(con, ich, k, note, _jetzt())
        except EingabeFehler as f:
            hinweis(request, str(f), "fehler")
    return _zu("/lernen")


# --- Themen ------------------------------------------------------------------------------------


def _themenform(request: Request, ich: int, status: int = 200, thema=None, werte=None, fehler=None):
    with request.app.state.db.lesen() as con:
        vorhanden = {t["vorlage"] for t in lernen.themen(con, ich)}
    return _seite(
        request,
        "themenform",
        status,
        thema=thema,
        werte=werte or {"vorwissen": "neu", "erzeugen": True},
        vorwissen=lernen.VORWISSEN,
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
    erzeugen: str = Form(""),
    ich: int = Ich,
):
    state = request.app.state
    try:
        with state.db.schreiben() as con:
            tid = lernen.thema_speichern(con, ich, None, name, ziel, vorwissen)
    except EingabeFehler as f:
        werte = {"name": name[:200], "ziel": ziel[:400], "vorwissen": vorwissen}
        return _themenform(
            request, ich, 422, werte=werte | {"erzeugen": bool(erzeugen)}, fehler=str(f)
        )
    if erzeugen:
        lernauftrag.beauftragen(state, tid, "plan")
    return _zu(f"/lernen/themen/{tid}")


@router.post("/lernen/plan")
def plan_uebernehmen(request: Request, plan: str = Form(""), ich: int = Ich):
    if plan not in lernen.PLAENE:
        raise HTTPException(404)
    with request.app.state.db.schreiben() as con:
        lernen.plan_uebernehmen(con, ich, plan)
    hinweis(request, f"„{lernen.PLAENE[plan]['name']}“ liegt bereit.")
    return _zu("/lernen")


def _thema(request: Request, ich: int, tid: int):
    with request.app.state.db.lesen() as con:
        return _oder_404(lernen.thema(con, ich, tid))


@router.get("/lernen/themen/{tid}")
def thema_seite(request: Request, tid: int, ich: int = Ich):
    with request.app.state.db.lesen() as con:
        t = _oder_404(lernen.thema(con, ich, tid))
        liste, karten = lernen.lektionen(con, tid), lernen.karten(con, tid)
        bestand, auftrag = lernen.bestand(con, ich, tid), lernauftrag.stand(con, tid)
    etappen: list[dict] = []
    for x in liste:
        if not etappen or etappen[-1]["name"] != x["etappe"]:
            etappen.append({"name": x["etappe"], "lektionen": []})
        etappen[-1]["lektionen"].append(x)
    offen = next((x for x in liste if not x["gelernt"]), None)
    for e in etappen:
        e["gelernt"] = sum(1 for x in e["lektionen"] if x["gelernt"])
        e["dran"] = offen in e["lektionen"]
    return _seite(
        request,
        "thema",
        t=t,
        etappen=etappen,
        naechste=offen,
        karten=karten,
        bestand=bestand,
        auftrag=auftrag,
        fertig=lernen.fertig,
    )


@router.get("/lernen/themen/{tid}/bearbeiten")
def thema_bearbeiten(request: Request, tid: int, ich: int = Ich):
    t = _thema(request, ich, tid)
    return _themenform(request, ich, thema=t, werte=dict(t))


@router.post("/lernen/themen/{tid}/bearbeiten")
def thema_aendern(
    request: Request,
    tid: int,
    name: str = Form(""),
    ziel: str = Form(""),
    vorwissen: str = Form(""),
    pause: str = Form(""),
    ich: int = Ich,
):
    t = _thema(request, ich, tid)
    try:
        with request.app.state.db.schreiben() as con:
            lernen.thema_speichern(con, ich, tid, name, ziel, vorwissen, bool(pause))
    except EingabeFehler as f:
        werte = {"name": name[:200], "ziel": ziel[:400], "vorwissen": vorwissen, "pause": pause}
        return _themenform(request, ich, 422, t, werte, str(f))
    hinweis(request, "Thema gespeichert.")
    return _zu(f"/lernen/themen/{tid}")


@router.post("/lernen/themen/{tid}/entfernen")
def thema_entfernen(request: Request, tid: int, ich: int = Ich):
    t = _thema(request, ich, tid)
    with request.app.state.db.schreiben() as con:
        lernen.thema_entfernen(con, tid)
    hinweis(request, f"„{t['name']}“ ist gelöscht.")
    return _zu("/lernen")


@router.post("/lernen/themen/{tid}/erzeugen")
def erzeugen(
    request: Request, tid: int, art: str = Form(""), zurueck: str = Form(""), ich: int = Ich
):
    _thema(request, ich, tid)
    if art not in ("plan", "lektion"):
        raise HTTPException(404)
    lernauftrag.beauftragen(request.app.state, tid, art)
    return _zu(sicheres_ziel(zurueck) if zurueck else f"/lernen/themen/{tid}")


@router.get("/teile/lernen/auftrag/{tid}")
def auftrag(request: Request, tid: int, ich: int = Ich):
    _thema(request, ich, tid)
    with request.app.state.db.lesen() as con:
        s = lernauftrag.stand(con, tid)
    if s is None or not s["laeuft"]:
        return Response("", media_type="text/html", headers={"HX-Refresh": "true"})
    return render(request, "teile/lernauftrag.html", auftrag=s)


# --- Lektionen ---------------------------------------------------------------------------------


@router.get("/lernen/lektion/{lid}")
def lektion_seite(request: Request, lid: int, ich: int = Ich):
    with request.app.state.db.lesen() as con:
        x = _oder_404(lernen.lektion(con, ich, lid))
        offen = lernen.naechste(con, x["thema"])
        s = lernauftrag.stand(con, x["thema"])
    return _seite(
        request,
        "lektion",
        x=x,
        text=lernen.formatiert(x["inhalt"]),
        minuten=lernen.lesezeit(x),
        fertig=lernen.fertig(x),
        dran=bool(offen and offen["id"] == lid),
        auftrag=s,
    )


@router.post("/lernen/lektion/{lid}/gelesen")
def lektion_gelesen(request: Request, lid: int, ich: int = Ich):
    state = request.app.state
    with state.db.schreiben() as con:
        x = _oder_404(lernen.lektion(con, ich, lid))
        neu = lernen.gelesen(con, lid, _jetzt().date())
    if neu:
        lernauftrag.beauftragen(state, x["thema"], "lektion")
    return _zu("/lernen")


def _lektionform(request: Request, t, x=None, status: int = 200, werte=None, fehler=None):
    werte = werte or (dict(x) if x else {})
    return _seite(request, "lektionform", status, t=t, x=x, werte=werte, fehler=fehler)


def _lektion_speichern(request: Request, t, x, titel: str, inhalt: str, link: str):
    try:
        with request.app.state.db.schreiben() as con:
            nr = x["id"] if x else None
            lid = lernen.lektion_speichern(con, t["id"], nr, titel, inhalt, link)
    except EingabeFehler as f:
        werte = {"titel": titel[:300], "inhalt": inhalt[:20000], "link": link[:500]}
        return _lektionform(request, t, x, 422, werte, str(f))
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
    ich: int = Ich,
):
    return _lektion_speichern(request, _thema(request, ich, tid), None, titel, inhalt, link)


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
    ich: int = Ich,
):
    return _lektion_speichern(request, *_lektion(request, ich, lid), titel, inhalt, link)


@router.post("/lernen/lektion/{lid}/entfernen")
def lektion_entfernen(request: Request, lid: int, ich: int = Ich):
    t, x = _lektion(request, ich, lid)
    with request.app.state.db.schreiben() as con:
        lernen.lektion_entfernen(con, lid)
    hinweis(request, f"„{x['titel']}“ ist gestrichen.")
    return _zu(f"/lernen/themen/{t['id']}")


# --- Karten ------------------------------------------------------------------------------------


def _karteform(request: Request, t, status: int = 200, k=None, x=None, werte=None, fehler=None):
    werte = werte or (dict(k) if k else {})
    return _seite(request, "karteform", status, t=t, k=k, x=x, werte=werte, fehler=fehler)


def _lektion_dazu(request: Request, ich: int, tid: int, lid: int | None):
    if lid is None:
        return None
    t, x = _lektion(request, ich, lid)
    return x if t["id"] == tid else _oder_404(None)


@router.get("/lernen/themen/{tid}/karte")
def karte_neu(request: Request, tid: int, lektion: int | None = None, ich: int = Ich):
    t = _thema(request, ich, tid)
    return _karteform(request, t, x=_lektion_dazu(request, ich, tid, lektion))


@router.post("/lernen/themen/{tid}/karte")
def karte_anlegen(
    request: Request,
    tid: int,
    frage: str = Form(""),
    antwort: str = Form(""),
    lektion: int | None = Form(None),
    ich: int = Ich,
):
    t, x = _thema(request, ich, tid), _lektion_dazu(request, ich, tid, lektion)
    # Vor dem Lesen ist es eine Frage zur Lektion, sonst gleich eine Karte für heute
    tag = None if x and not x["gelernt"] else _jetzt().date()
    try:
        with request.app.state.db.schreiben() as con:
            lernen.karte_anlegen(con, tid, frage, antwort, tag, lektion)
    except EingabeFehler as f:
        werte = {"frage": frage[:600], "antwort": antwort[:2000]}
        return _karteform(request, t, 422, x=x, werte=werte, fehler=str(f))
    hinweis(request, "Karte gespeichert. Hier ist Platz für die nächste.")
    return _zu(f"/lernen/themen/{tid}/karte" + (f"?lektion={lektion}" if x else ""))


def _karte(request: Request, ich: int, kid: int):
    with request.app.state.db.lesen() as con:
        k = _oder_404(lernen.karte(con, ich, kid))
        return lernen.thema(con, ich, k["thema"]), k


@router.get("/lernen/karte/{kid}")
def karte_bearbeiten(request: Request, kid: int, ich: int = Ich):
    t, k = _karte(request, ich, kid)
    return _karteform(request, t, k=k)


@router.post("/lernen/karte/{kid}")
def karte_aendern(
    request: Request, kid: int, frage: str = Form(""), antwort: str = Form(""), ich: int = Ich
):
    t, k = _karte(request, ich, kid)
    try:
        with request.app.state.db.schreiben() as con:
            lernen.karte_aendern(con, kid, frage, antwort)
    except EingabeFehler as f:
        werte = {"frage": frage[:600], "antwort": antwort[:2000]}
        return _karteform(request, t, 422, k=k, werte=werte, fehler=str(f))
    hinweis(request, "Karte gespeichert.")
    return _zu("/lernen")


@router.post("/lernen/karte/{kid}/entfernen")
def karte_entfernen(request: Request, kid: int, ich: int = Ich):
    _karte(request, ich, kid)
    with request.app.state.db.schreiben() as con:
        lernen.karte_entfernen(con, kid)
    hinweis(request, "Karte gelöscht.")
    return _zu("/lernen")


# --- Einstellungen -----------------------------------------------------------------------------


def _einstellungen(request: Request, ich: int, status: int = 200, werte=None, fehler=None):
    with request.app.state.db.lesen() as con:
        w = lernen.wahl(con, ich)
        anzahl, grenze = lernauftrag.verbrauch(con)
    werte = werte or {"karten": w.karten, "startseite": w.startseite, "grenze": grenze}
    return _seite(request, "einstellungen", status, werte=werte, anzahl=anzahl, fehler=fehler)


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
    startseite: str = Form(""),
    grenze: str = Form(""),
    ich: int = Ich,
):
    try:
        w = lernen.Wahl(_zahl(karten, "Karten am Tag", *lernen.KARTEN_GRENZEN), bool(startseite))
        hoechstens = _zahl(grenze, "Anfragen im Monat", 0, lernauftrag.GRENZE_MAX)
    except EingabeFehler as f:
        werte = {"karten": karten[:20], "startseite": bool(startseite), "grenze": grenze[:20]}
        return _einstellungen(request, ich, 422, werte, str(f))
    with request.app.state.db.schreiben() as con:
        lernen.wahl_setzen(con, ich, w)
        einstellungen.setzen(con, "sprachmodell_grenze", hoechstens)
    hinweis(request, "Einstellungen gespeichert.")
    return _zu("/lernen/einstellungen")
