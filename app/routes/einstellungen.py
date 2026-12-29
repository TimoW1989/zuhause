"""Einstellungen. Bei der ersten Einrichtung führen dieselben Seiten der Reihe nach durch."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from app import einstellungen as e
from app import personen
from app.dienste import homeassistant, immich, nebenkosten
from app.dienste.abruf import DienstFehler
from app.personen import Person, PersonenFehler
from app.web import angemeldet, heute, hinweis, render, sitzung_beginnen, verwalter

router = APIRouter(prefix="/einstellungen")

# Kennung, Name, nur für Verwalter
SEITEN = (
    ("personen", "Personen", True),
    ("bereiche", "Bereiche", True),
    ("verbindungen", "Verbindungen", True),
    ("links", "Links", False),
    ("zugang", "Mein Zugang", False),
)
EINRICHTUNG = ("personen", "bereiche", "verbindungen", "links")
DIENSTE = {
    "nebenkosten": (
        "Nebenkosten-App",
        "Gemeinsamer Schlüssel",
        "Derselbe Wert wie ZUHAUSE_SCHLUESSEL in der Nebenkosten-App.",
    ),
    "homeassistant": (
        "Home Assistant",
        "Langlebiger Zugriffstoken",
        "In Home Assistant: Profil, Sicherheit, ganz unten „Token erstellen“.",
    ),
    "immich": (
        "Immich",
        "API-Schlüssel",
        "In Immich: Kontoeinstellungen, API-Schlüssel. Es reichen memory.read, asset.read "
        "und asset.view.",
    ),
}


def _zur(seite: str) -> RedirectResponse:
    return RedirectResponse(f"/einstellungen/{seite}", status_code=303)


def _seite(request: Request, seite: str, status: int = 200, **ctx):
    p: Person = request.state.person
    with request.app.state.db.lesen() as con:
        offen = p.verwalter and e.lesen(con, "einrichtung_offen", False)
    weiter = None
    if offen and seite in EINRICHTUNG:
        i = EINRICHTUNG.index(seite) + 1
        weiter = EINRICHTUNG[i] if i < len(EINRICHTUNG) else "fertig"
    return render(
        request,
        f"einstellungen/{seite}.html",
        status,
        seite=seite,
        seiten=[(k, n) for k, n, nur in SEITEN if p.verwalter or not nur],
        einrichtung=offen and seite in EINRICHTUNG,
        schritte=[(k, n) for k, n, _ in SEITEN if k in EINRICHTUNG],
        weiter=weiter,
        pfad="/einstellungen",
        **ctx,
    )


@router.get("")
def uebersicht(p: Person = Depends(angemeldet)):
    return _zur("personen" if p.verwalter else "links")


@router.post("/fertig", dependencies=[Depends(verwalter)])
def fertig(request: Request):
    with request.app.state.db.schreiben() as con:
        e.setzen(con, "einrichtung_offen", False)
    hinweis(request, "Alles eingerichtet. Ändern lässt es sich jederzeit in den Einstellungen.")
    return RedirectResponse("/", status_code=303)


# --- Personen ----------------------------------------------------------------------------------


def _drueben_sperren(request: Request, name: str, entfernen: bool) -> None:
    """Damit eine Änderung auch in der Nebenkosten-App sofort gilt."""
    state = request.app.state
    with state.db.lesen() as con:
        v = e.verbindung(con, "nebenkosten", state.settings.secret_key)
    if v is None:
        return
    try:
        nebenkosten.sperren(v, name, entfernen, state.transport)
    except DienstFehler as f:
        text = f"In der Nebenkosten-App ist {name} noch angemeldet: {f}"
        hinweis(request, text, "warnung")


def _personen(request: Request, status: int = 200, name: str = "", fehler: str | None = None):
    with request.app.state.db.lesen() as con:
        alle = personen.alle(con)
    return _seite(request, "personen", status, alle=alle, name=name, fehler=fehler)


@router.get("/personen", dependencies=[Depends(verwalter)])
def personen_seite(request: Request):
    return _personen(request)


@router.post("/personen", dependencies=[Depends(verwalter)])
def person_anlegen(
    request: Request,
    name: str = Form(""),
    passwort: str = Form(""),
    wiederholung: str = Form(""),
):
    try:
        with request.app.state.db.schreiben() as con:
            neu = personen.anlegen(con, name, passwort, wiederholung, verwalter=False)
    except PersonenFehler as f:
        return _personen(request, 422, name[:60], str(f))
    hinweis(request, f"Zugang für {neu.name} angelegt.")
    return _zur("personen")


@router.post("/personen/{pid}/entfernen")
def person_entfernen(request: Request, pid: int, ich: Person = Depends(verwalter)):
    try:
        with request.app.state.db.schreiben() as con:
            p = personen.holen(con, pid)
            if p is None:
                raise HTTPException(404)
            personen.entfernen(con, p, ich)
    except PersonenFehler as f:
        hinweis(request, str(f), "fehler")
    else:
        hinweis(request, f"Zugang von {p.name} entfernt.")
        _drueben_sperren(request, p.name, entfernen=True)
    return _zur("personen")


@router.get("/zugang", dependencies=[Depends(angemeldet)])
def zugang_seite(request: Request):
    return _seite(request, "zugang", fehler=None)


@router.post("/zugang/name")
def umbenennen(request: Request, name: str = Form(""), ich: Person = Depends(angemeldet)):
    try:
        with request.app.state.db.schreiben() as con:
            personen.umbenennen(con, ich, name)
    except PersonenFehler as f:
        hinweis(request, str(f), "fehler")
    else:
        hinweis(request, "Name gespeichert.")
    return _zur("zugang")


@router.post("/zugang")
def passwort_setzen(
    request: Request,
    bisher: str = Form(""),
    passwort: str = Form(""),
    wiederholung: str = Form(""),
    ich: Person = Depends(angemeldet),
):
    bremse: personen.Bremse = request.app.state.bremse
    try:
        # schützt, wenn jemand ein angemeldetes Gerät in die Hand bekommt
        if bremse.gesperrt(ich.name):
            raise PersonenFehler("Zu viele Fehlversuche. Bitte in einer Minute noch einmal.")
        with request.app.state.db.schreiben() as con:
            if personen.pruefen(con, ich.name, bisher) is None:
                bremse.fehlversuch(ich.name)
                raise PersonenFehler("Das bisherige Passwort ist falsch.")
            bremse.erfolg(ich.name)
            neu = personen.passwort_setzen(con, ich, passwort, wiederholung)
    except PersonenFehler as f:
        return _seite(request, "zugang", 422, fehler=str(f))
    sitzung_beginnen(request, neu)
    _drueben_sperren(request, neu.name, entfernen=False)
    hinweis(request, "Neues Passwort gespeichert. Andere Geräte sind abgemeldet.")
    return _zur("zugang")


# --- Bereiche ----------------------------------------------------------------------------------


@router.get("/bereiche", dependencies=[Depends(verwalter)])
def bereiche_seite(request: Request):
    with request.app.state.db.lesen() as con:
        aktive = e.aktive_bereiche(con)
    return _seite(request, "bereiche", bereiche=e.BEREICHE, aktive=aktive)


@router.post("/bereiche", dependencies=[Depends(verwalter)])
def bereiche_speichern(request: Request, bereich: list[str] = Form(default=[])):
    bekannt = [b.kennung for b in e.BEREICHE if b.kennung in bereich]
    with request.app.state.db.schreiben() as con:
        e.setzen(con, "bereiche", bekannt)
        offen = e.lesen(con, "einrichtung_offen", False)
    if not offen:
        hinweis(request, "Bereiche gespeichert.")
    return _zur("verbindungen" if offen else "bereiche")


# --- Verbindungen ------------------------------------------------------------------------------


def _pruefen(v: e.Verbindung, transport) -> None:
    if v.dienst == "homeassistant":
        homeassistant.kalender(v, transport)
    elif v.dienst == "immich":
        immich.bild(v, immich.foto_des_tages(v, heute(), transport).kennung, transport)
    else:
        nebenkosten.stand(v, transport)


def _verbindungen(request: Request, status: int = 200, dienst: str = "", adresse="", fehler=None):
    state = request.app.state
    with state.db.lesen() as con:
        aktive = e.aktive_bereiche(con)
        noetig = list(dict.fromkeys(b.dienst for b in e.BEREICHE if b.kennung in aktive))
        stand = {d: e.verbindung(con, d, state.settings.secret_key) for d in noetig}
        muell, weitere = e.lesen(con, "kalender_muell", ""), e.lesen(con, "kalender", [])
    kalender, kalender_fehler = {}, None
    if ha := stand.get("homeassistant"):
        try:
            kalender = homeassistant.kalender(ha, state.transport)
        except DienstFehler as f:
            kalender_fehler = str(f)
    return _seite(
        request,
        "verbindungen",
        status,
        dienste=[(d, *DIENSTE[d], stand[d].adresse if stand[d] else None) for d in noetig],
        kalender=kalender,
        kalender_fehler=kalender_fehler,
        muell=muell,
        weitere=weitere,
        betroffen=dienst,
        eingabe=adresse,
        fehler=fehler,
    )


@router.get("/verbindungen", dependencies=[Depends(verwalter)])
def verbindungen_seite(request: Request):
    return _verbindungen(request)


@router.post("/verbindungen/kalender", dependencies=[Depends(verwalter)])
def kalender_speichern(
    request: Request, muell: str = Form(""), kalender: list[str] = Form(default=[])
):
    state = request.app.state
    with state.db.lesen() as con:
        v = e.verbindung(con, "homeassistant", state.settings.secret_key)
    try:
        bekannt = homeassistant.kalender(v, state.transport) if v else {}
    except DienstFehler as f:
        hinweis(request, str(f), "fehler")
        return _zur("verbindungen")
    with state.db.schreiben() as con:
        e.setzen(con, "kalender_muell", muell if muell in bekannt else "")
        e.setzen(con, "kalender", [k for k in bekannt if k in kalender and k != muell])
    state.speicher.leeren()
    hinweis(request, "Kalender gespeichert.")
    return _zur("verbindungen")


@router.post("/verbindungen/{dienst}", dependencies=[Depends(verwalter)])
def verbindung_speichern(
    request: Request, dienst: str, adresse: str = Form(""), schluessel: str = Form("")
):
    if dienst not in DIENSTE:
        raise HTTPException(404)
    state = request.app.state
    with state.db.lesen() as con:
        alt = e.verbindung(con, dienst, state.settings.secret_key)
    try:
        v = e.verbindung_pruefen(alt, dienst, adresse, schluessel)
        _pruefen(v, state.transport)
    except (e.EingabeFehler, DienstFehler) as f:
        return _verbindungen(request, 422, dienst, adresse[:500], str(f))
    with state.db.schreiben() as con:
        e.verbindung_speichern(con, v, state.settings.secret_key)
        if dienst == "immich":
            e.setzen(con, "foto", None)
    state.speicher.leeren()
    hinweis(request, f"{DIENSTE[dienst][0]} ist verbunden.")
    return _zur("verbindungen")


@router.post("/verbindungen/{dienst}/trennen", dependencies=[Depends(verwalter)])
def verbindung_trennen(request: Request, dienst: str):
    if dienst not in DIENSTE:
        raise HTTPException(404)
    with request.app.state.db.schreiben() as con:
        e.verbindung_trennen(con, dienst)
        if dienst == "immich":
            e.setzen(con, "foto", None)
    request.app.state.speicher.leeren()
    hinweis(request, f"Verbindung zu {DIENSTE[dienst][0]} getrennt, der Schlüssel ist gelöscht.")
    return _zur("verbindungen")


# --- Links -------------------------------------------------------------------------------------


def _links(request: Request, status: int = 200, offen: int | None = None, werte=None, fehler=None):
    with request.app.state.db.lesen() as con:
        links = e.links(con)
    return _seite(
        request,
        "links",
        status,
        links=links,
        symbole=e.SYMBOLE,
        offen=offen,
        werte=werte or {},
        fehler=fehler,
    )


@router.get("/links", dependencies=[Depends(angemeldet)])
def links_seite(request: Request):
    return _links(request)


@router.post("/links", dependencies=[Depends(angemeldet)])
def link_speichern(
    request: Request,
    nr: int | None = Form(None),
    name: str = Form(""),
    adresse: str = Form(""),
    symbol: str = Form(""),
):
    try:
        with request.app.state.db.schreiben() as con:
            e.link_speichern(con, nr, name, adresse, symbol)
    except e.EingabeFehler as f:
        werte = {"name": name[:80], "adresse": adresse[:500], "symbol": symbol}
        return _links(request, 422, nr or 0, werte, str(f))
    hinweis(request, "Link gespeichert.")
    return _zur("links")


@router.post("/links/{nr}/{aktion}", dependencies=[Depends(angemeldet)])
def link_aendern(request: Request, nr: int, aktion: str):
    if aktion not in ("vor", "entfernen"):
        raise HTTPException(404)
    with request.app.state.db.schreiben() as con:
        (e.link_nach_vorn if aktion == "vor" else e.link_entfernen)(con, nr)
    return _zur("links")
