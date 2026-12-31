"""Einstellungen. Bei der ersten Einrichtung führen dieselben Seiten der Reihe nach durch."""

from __future__ import annotations

import re
from contextlib import suppress
from dataclasses import replace

from fastapi import APIRouter, Body, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.background import BackgroundTasks
from starlette.concurrency import run_in_threadpool

from app import dokumente, haushalt, ki, lernkarten, modellwahl, passkey, personen, schutz
from app import einstellungen as e
from app.astro import TELESKOPE, Ort
from app.bausteine import Baustein
from app.dienste import homeassistant, immich, paperless, sprachmodell
from app.dienste.abruf import DienstFehler
from app.personen import Person, PersonenFehler
from app.web import angemeldet, heute, hinweis, menue, render, sitzung_beginnen, verwalter

router = APIRouter(prefix="/einstellungen")

# Kennung, Name, nur für Verwalter
SEITEN = (
    ("start", "Startseite und Leiste", False),
    ("personen", "Personen", True),
    ("bereiche", "Bereiche", True),
    ("verbindungen", "Verbindungen", True),
    ("astro", "Astro", True),
    ("links", "Links", False),
    ("zugang", "Mein Zugang", False),
)
EINRICHTUNG = ("personen", "bereiche", "verbindungen", "links")
STAND_S = 3.0  # so lange darf ein Dienst brauchen, wenn nur sein Stand gefragt ist
DIENSTE = {
    "homeassistant": (
        "Home Assistant",
        "Langlebiger Zugriffstoken",
        "In Home Assistant: Profil, Sicherheit, ganz unten „Token erstellen“.",
    ),
    "immich": (
        "Immich",
        "API-Schlüssel",
        "In Immich: Kontoeinstellungen, API-Schlüssel. Es reichen memory.read, asset.read "
        "und asset.view, für Astrobilder dazu album.read.",
    ),
    "paperless": (
        "Paperless",
        "API-Token",
        "In Paperless oben rechts: Mein Profil, API-Authentifizierungstoken.",
    ),
    "sprachmodell": (
        "Sprachmodell",
        "API-Schlüssel",
        "Beim Anbieter anlegen, am besten mit einem Ausgabenlimit. Bei OpenRouter unter „Keys“.",
    ),
}


def _zur(seite: str) -> RedirectResponse:
    return RedirectResponse(f"/einstellungen/{seite}", status_code=303)


def unterseiten(p: Person, aktive: list[str]) -> list[tuple[str, str]]:
    return [
        (k, n) for k, n, nur in SEITEN if (p.verwalter or not nur) and (k != "astro" or k in aktive)
    ]


def _seite(request: Request, seite: str, status: int = 200, vorlage: str = "", **ctx):
    p: Person = request.state.person
    with request.app.state.db.lesen() as con:
        offen = p.verwalter and e.lesen(con, "einrichtung_offen", False)
        aktive = e.aktive_bereiche(con, request.app.state.bereiche)
    weiter = None
    if offen and seite in EINRICHTUNG:
        i = EINRICHTUNG.index(seite) + 1
        weiter = EINRICHTUNG[i] if i < len(EINRICHTUNG) else "fertig"
    return render(
        request,
        f"einstellungen/{vorlage or seite}.html",
        status,
        seite=seite,
        titel=ctx.pop("titel", "") or dict(unterseiten(p, aktive)).get(seite, "Einstellungen"),
        seiten=unterseiten(p, aktive),
        einrichtung=offen and seite in EINRICHTUNG,
        schritte=[(k, n) for k, n, _ in SEITEN if k in EINRICHTUNG],
        weiter=weiter,
        pfad="/einstellungen",
        **ctx,
    )


def _zahl(n: int, eins: str, viele: str) -> str:
    return f"{n} {eins if n == 1 else viele}"


# Wofür eine Verbindung da ist
WOFUER = {
    "homeassistant": "Kalender, Einkauf, Energie, Nachrichten",
    "paperless": "Dokumente und neue Post",
    "immich": "Foto des Tages, Astrobilder",
    "sprachmodell": "Lernpläne und Rezepte, freiwillig",
}
DIENSTSYMBOL = {
    "homeassistant": "netz",
    "paperless": "dokument",
    "immich": "foto",
    "sprachmodell": "buch",
}


def _noetig(request: Request, aktive: list[str]) -> list[str]:
    """Mehrere Bereiche können denselben Dienst brauchen."""
    da = [b for b in request.app.state.bereiche if b.kennung in aktive]
    return list(dict.fromkeys(d for b in da for d in (b.dienst, b.auch) if d))


def _dienstzeilen(con, noetig: list[str]) -> list[dict]:
    verbunden = e.verbundene(con)
    return [
        {
            "name": DIENSTE[d][0],
            "symbol": DIENSTSYMBOL[d],
            "text": WOFUER[d],
            "ziel": f"/einstellungen/verbindungen/{d}",
            "dienst": d,
            "verbunden": d in verbunden,
        }
        for d in noetig
    ]


@router.get("")
def uebersicht(request: Request, p: Person = Depends(angemeldet)):
    """Alles, was sich einstellen lässt, in einer Liste mit seinem Stand."""
    state, darf = request.app.state, p.verwalter
    with state.db.lesen() as con:
        if darf and e.lesen(con, "einrichtung_offen", False):
            return _zur("personen")
        aktive = e.aktive_bereiche(con, state.bereiche)
        mein = haushalt.nachricht_einstellung(con, p.id)
        budget = haushalt.budget(con, p.id)
        listen = e.lesen(con, "haushalt_einkauf") or {}
        regeln = len(dokumente.regeln(con))
        karten = lernkarten.wahl(con, p.id).karten
        astro, links, alle = e.astro(con), len(e.links(con)), personen.alle(con)
        dienste = _dienstzeilen(con, _noetig(request, aktive)) if darf else []
        geraete = len(passkey.alle(con, p.id))
    morgens = mein.get("handy") and mein.get("morgens", True)

    def z(name: str, symbol: str, text: str, ziel: str, da: bool = True) -> list[dict]:
        return [{"name": name, "symbol": symbol, "text": text, "ziel": ziel}] if da else []

    im_haushalt, namen = "haushalt" in aktive, [x.name for x in alle]
    gruppen = [
        (
            "Für dich",
            z("Startseite und Leiste", "haus", "Kacheln und die Bereiche unten", "/start")
            + z(
                "Nachrichten aufs Handy",
                "glocke",
                f"Morgens um {mein['uhr']} Uhr" if morgens else "Morgens kommt keine",
                "!/haushalt/nachricht",
                im_haushalt,
            )
            + z(
                "Passwort und Geräte",
                "tuer",
                "Anmelden ohne Passwort ist eingerichtet" if geraete else "Mein Zugang",
                "/zugang",
            ),
        ),
        ("Verbindungen", dienste),
        (
            "Bereiche",
            z(
                "Haushalt",
                "besen",
                f"Am Tag {haushalt.BUDGETS[budget]}" if budget else "Wie viel am Tag, Pause",
                "!/haushalt#einstellen",
                im_haushalt,
            )
            + z(
                "Einkaufslisten",
                "korb",
                _zahl(len(listen["listen"]), "Liste ausgewählt", "Listen ausgewählt")
                if listen.get("listen")
                else "Aus Home Assistant auswählen",
                "!/haushalt/einkauf?auswahl=1",
                im_haushalt,
            )
            + z(
                "Hinweise fürs Haus",
                "schirm",
                "Müll, Unwetter und Wartung",
                "/verbindungen/hausmeldungen",
                darf and any(d["dienst"] == "homeassistant" and d["verbunden"] for d in dienste),
            )
            + z(
                "Dokumente",
                "dokument",
                _zahl(regeln, "Regel fürs Einordnen", "Regeln fürs Einordnen"),
                "!/dokumente/regeln",
                "dokumente" in aktive,
            )
            + z(
                "Lernen",
                "buch",
                f"Höchstens {karten} Karten am Tag",
                "!/lernen/einstellungen",
                "lernen" in aktive,
            )
            + z(
                "Astro",
                "stern",
                f"Nachricht ab {astro.ab} Punkten" if astro.handy else "Standort und Teleskop",
                "/astro",
                darf and "astro" in aktive,
            )
            + z(
                "Bereiche ein- und ausblenden",
                "tabelle",
                f"{len(aktive)} sind an",
                "/bereiche",
                darf,
            ),
        ),
        (
            "Zugang und Links",
            z("Personen", "haus", " und ".join(namen[:2]) + " …" * (len(namen) > 2), "/personen")
            * darf
            + z("Unsere Links", "plus", _zahl(links, "Link", "Links"), "/links"),
        ),
    ]
    for _, zeilen in gruppen:
        for x in zeilen:
            if not x["ziel"].startswith("/einstellungen"):
                x["ziel"] = x["ziel"][1:] if x["ziel"][0] == "!" else "/einstellungen" + x["ziel"]
    return _seite(request, "uebersicht", gruppen=[g for g in gruppen if g[1]])


# --- Startseite und Leiste -----------------------------------------------------------------------


@router.get("/start")
def start_seite(request: Request, p: Person = Depends(angemeldet)):
    state = request.app.state
    with state.db.lesen() as con:
        aktive = e.aktive_bereiche(con, state.bereiche)
        wahl = e.startwahl(con, p.id)
    punkte = menue(aktive, state.bausteine, wahl["unten"])
    fest = ("/", "/eintragen", "/mehr", "/einstellungen")
    leiste = [(x["ziel"].strip("/"), x["name"]) for x in punkte if x["ziel"] not in fest]
    unten = [x["ziel"].strip("/") for x in punkte if not x["klasse"] and x["ziel"] != "/"]
    return _seite(
        request,
        "start",
        leiste=leiste,
        unten=[*unten, "", ""][:2],
        kacheln=_kacheln(state, aktive),
        aus=wahl["aus"],
    )


def _kacheln(state, aktive: list[str]) -> list[tuple[str, str]]:
    out = [(b.kennung, b.name) for b in e.BEREICHE if b.kachel or b.kennung == "foto"]
    out += [(b.kennung, b.name) for b in state.bausteine]
    return [(k, n) for k, n in out if k in aktive]


@router.post("/start")
def start_speichern(
    request: Request,
    links: str = Form(""),
    rechts: str = Form(""),
    kachel: list[str] = Form(default=[]),
    p: Person = Depends(angemeldet),
):
    state = request.app.state
    with state.db.schreiben() as con:
        aktive = e.aktive_bereiche(con, state.bereiche)
        wahl = e.startwahl(con, p.id)
        # Die Adresse eines Bausteins kann anders heißen als er selbst
        namen = {b.basis.strip("/"): b.kennung for b in state.bausteine}
        unten = [namen.get(k, k) for k in dict.fromkeys((links, rechts)) if k]
        hier = [k for k, _ in _kacheln(state, aktive)]
        # Kacheln gerade ausgeschalteter Bereiche behalten ihre Einstellung
        aus = [k for k in wahl["aus"] if k not in hier] + [k for k in hier if k not in kachel]
        e.setzen(con, f"start_{p.id}", {"unten": [k for k in unten if k in aktive], "aus": aus})
    hinweis(request, "Gespeichert. Das gilt nur für dich.")
    return _zur("start")


@router.post("/fertig", dependencies=[Depends(verwalter)])
def fertig(request: Request):
    with request.app.state.db.schreiben() as con:
        e.setzen(con, "einrichtung_offen", False)
    hinweis(request, "Alles eingerichtet. Ändern lässt es sich jederzeit in den Einstellungen.")
    return RedirectResponse("/", status_code=303)


# --- Personen ----------------------------------------------------------------------------------


def _personen(
    request: Request,
    status: int = 200,
    name: str = "",
    fehler: str | None = None,
    betroffen: str = "",
):
    state = request.app.state
    with state.db.lesen() as con:
        alle = personen.alle(con)
    return _seite(
        request,
        "personen",
        status,
        alle=alle,
        name=name,
        fehler=fehler,
        betroffen=betroffen,
        bausteine=_mit_lesern(request),
    )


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
    return _zur("personen")


# --- Nur ansehen: Leser der Bausteine -----------------------------------------------------------


def _mit_lesern(request: Request) -> list[Baustein]:
    state = request.app.state
    with state.db.lesen() as con:
        aktive = e.aktive_bereiche(con, state.bereiche)
    return [b for b in state.bausteine if b.leser and b.kennung in aktive]


def _baustein(request: Request, kennung: str) -> Baustein:
    b = next((b for b in _mit_lesern(request) if b.kennung == kennung), None)
    if b is None:
        raise HTTPException(404)
    return b


def _leser(b: Baustein, nr: int) -> dict:
    leser = b.leser.einer(nr)
    if leser is None:
        raise HTTPException(404)
    return leser


@router.post("/ansehen", dependencies=[Depends(verwalter)])
def leser_anlegen(request: Request, bereich: str = Form(""), name: str = Form("")):
    b = _baustein(request, bereich)
    try:
        nr = b.leser.anlegen(name)
    except ValueError as f:
        return _personen(request, 422, name[:60], str(f), b.kennung)
    return _zur(f"ansehen/{b.kennung}/{nr}")


@router.get("/ansehen/{bereich}/{nr}", dependencies=[Depends(verwalter)])
def leser_seite(request: Request, bereich: str, nr: int):
    b = _baustein(request, bereich)
    leser = _leser(b, nr)
    adresse, qr, kante = None, None, 0
    if leser["link"]:
        wurzel = request.base_url
        if request.app.state.settings.https:
            wurzel = wurzel.replace(scheme="https")  # der Vorschalter spricht unverschlüsselt
        adresse = f"{str(wurzel).rstrip('/')}{b.basis}{leser['link']}"
        qr, kante = b.leser.qr(adresse)
    return _seite(
        request,
        "personen",
        vorlage="leser",
        baustein=b,
        leser=leser,
        adresse=adresse,
        qr=qr,
        kante=kante,
    )


@router.post("/ansehen/{bereich}/{nr}/erneuern", dependencies=[Depends(verwalter)])
def leser_erneuern(request: Request, bereich: str, nr: int):
    b = _baustein(request, bereich)
    leser = _leser(b, nr)
    b.leser.erneuern(nr)
    hinweis(request, f"Neuer Link für {leser['name']}. Der alte gilt nicht mehr.")
    return _zur(f"ansehen/{b.kennung}/{nr}")


@router.post("/ansehen/{bereich}/{nr}/entfernen", dependencies=[Depends(verwalter)])
def leser_entfernen(request: Request, bereich: str, nr: int):
    b = _baustein(request, bereich)
    leser = _leser(b, nr)
    b.leser.entfernen(nr)
    hinweis(request, f"Zugang von {leser['name']} entfernt.")
    return _zur("personen")


# --- Mein Zugang --------------------------------------------------------------------------------


@router.get("/zugang")
def zugang_seite(request: Request, ich: Person = Depends(angemeldet)):
    return _zugang(request, ich)


def _zugang(request: Request, ich: Person, status: int = 200, fehler: str | None = None):
    with request.app.state.db.lesen() as con:
        geraete = passkey.alle(con, ich.id)
    name = passkey.geraetename(request.headers.get("user-agent", ""))
    return _seite(request, "zugang", status, fehler=fehler, geraete=geraete, geraetename=name)


def _passwort_nochmal(request: Request, con, ich: Person, passwort: str) -> None:
    """Schützt, wenn jemand ein angemeldetes Gerät in die Hand bekommt."""
    bremse: personen.Bremse = request.app.state.bremse
    if bremse.gesperrt(ich.name):
        raise PersonenFehler("Zu viele Fehlversuche. Bitte in einer Minute noch einmal.")
    if personen.pruefen(con, ich.name, passwort) is None:
        bremse.fehlversuch(ich.name)
        raise PersonenFehler("Das Passwort ist falsch.")
    bremse.erfolg(ich.name)


@router.post("/zugang/passkey/anfang")
def passkey_anfang(
    request: Request, passwort: str = Body("", embed=True), ich: Person = Depends(angemeldet)
):
    state = request.app.state
    kennung, aufgabe = state.passkeys.neu(f"neu-{ich.id}")
    try:
        with state.db.lesen() as con:
            _passwort_nochmal(request, con, ich, passwort)
            wahl = passkey.einrichten_anfang(
                con, ich, passkey.wo(request)[0], aufgabe, state.settings.secret_key
            )
    except PersonenFehler as f:
        return JSONResponse({"fehler": str(f)}, 422)
    request.session["passkey"] = kennung
    return wahl


@router.post("/zugang/passkey")
def passkey_einrichten(
    request: Request, antwort: dict = Body(embed=True), ich: Person = Depends(angemeldet)
):
    state = request.app.state
    aufgabe = state.passkeys.einloesen(request.session.pop("passkey", ""), f"neu-{ich.id}")
    name = passkey.geraetename(request.headers.get("user-agent", ""))
    try:
        with state.db.schreiben() as con:
            passkey.einrichten(con, ich, antwort, aufgabe, passkey.wo(request), name, heute())
    except PersonenFehler as f:
        return JSONResponse({"fehler": str(f)}, 422)
    hinweis(request, "Eingerichtet. Beim nächsten Mal geht das Anmelden ohne Passwort.")
    return {"ziel": "/einstellungen/zugang"}


@router.post("/zugang/passkey/{nr}/entfernen")
def passkey_entfernen(request: Request, nr: int, ich: Person = Depends(angemeldet)):
    """Etwa nach einem verlorenen Handy: Dort endet auch die laufende Anmeldung."""
    with request.app.state.db.schreiben() as con:
        if not passkey.entfernen(con, ich.id, nr):
            raise HTTPException(404)
        neu = personen.ueberall_abmelden(con, ich)
    sitzung_beginnen(request, neu)
    hinweis(request, "Entfernt. Alle anderen Geräte sind abgemeldet.")
    return _zur("zugang")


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
    try:
        with request.app.state.db.schreiben() as con:
            _passwort_nochmal(request, con, ich, bisher)
            hatte = passkey.alle(con, ich.id)
            neu = personen.passwort_setzen(con, ich, passwort, wiederholung)
    except PersonenFehler as f:
        return _zugang(request, ich, 422, str(f))
    sitzung_beginnen(request, neu)
    hinweis(
        request,
        (
            "Neues Passwort gespeichert. Andere Geräte sind abgemeldet, das Anmelden ohne Passwort "
            "bitte neu einrichten."
            if hatte
            else "Neues Passwort gespeichert. Andere Geräte sind abgemeldet."
        ),
    )
    return _zur("zugang")


# --- Bereiche ----------------------------------------------------------------------------------


@router.get("/bereiche", dependencies=[Depends(verwalter)])
def bereiche_seite(request: Request):
    return _bereiche(request)


def _bereiche(request: Request, status: int = 200, fehler: str = ""):
    with request.app.state.db.lesen() as con:
        aktive = e.aktive_bereiche(con, request.app.state.bereiche)
        nachfrage = schutz.nachfrage(con)
    return _seite(
        request,
        "bereiche",
        status,
        bereiche=request.app.state.bereiche,
        aktive=aktive,
        nachfrage=nachfrage,
        fehler=fehler,
    )


@router.post("/finanzen-nachfrage")
def finanzen_nachfrage(
    request: Request,
    an: bool = Form(False),
    passwort: str = Form(""),
    ich: Person = Depends(verwalter),
):
    # Abschalten nur mit Passwort, sonst wäre die Nachfrage an einem offenen Gerät wertlos
    if not an and (fehler := schutz.aufschliessen(request, ich, passwort)):
        return _bereiche(request, 422, fehler)
    with request.app.state.db.schreiben() as con:
        e.setzen(con, "finanzen_nachfrage", an)
    hinweis(request, f"Die Passwortabfrage der Finanzen ist {'ein' if an else 'aus'}geschaltet.")
    return _zur("bereiche")


@router.post("/bereiche", dependencies=[Depends(verwalter)])
def bereiche_speichern(request: Request, bereich: list[str] = Form(default=[])):
    bekannt = [b.kennung for b in request.app.state.bereiche if b.kennung in bereich]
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
    elif v.dienst == "paperless":
        paperless.pruefen(v, transport)
    else:
        immich.bild(v, immich.foto_des_tages(v, heute(), transport).kennung, transport)


def _antwortet(v: e.Verbindung, transport) -> None:
    """Kurz und kostenlos: Ist der Dienst da und nimmt er den Schlüssel?"""
    if v.dienst == "homeassistant":
        homeassistant.kalender(v, transport, STAND_S)
    elif v.dienst == "paperless":
        paperless.pruefen(v, transport, STAND_S)
    elif v.dienst == "immich":
        immich.antwortet(v, heute(), transport, STAND_S)
    else:
        try:
            sprachmodell.modelle(v, transport, STAND_S)
        except DienstFehler as f:
            if f.status not in (404, 405):  # manche Anbieter haben keine Modellliste
                raise


@router.get("/verbindungen/{dienst}/stand", dependencies=[Depends(verwalter)])
def verbindung_stand(request: Request, dienst: str):
    """Lädt nach, damit ein Dienst, der schweigt, die Seite nicht aufhält."""
    state = request.app.state
    if dienst not in DIENSTE:
        raise HTTPException(404)
    with state.db.lesen() as con:
        v = e.verbindung(con, dienst, state.settings.secret_key)
    if v is None:
        return HTMLResponse('<span class="leise klein">nicht verbunden</span>')
    try:
        state.speicher.holen(
            ("stand", dienst, v.adresse), 20, lambda: _antwortet(v, state.transport)
        )
        stand, klasse = "verbunden", "marke-gut"
    except DienstFehler as f:
        stand = "Schlüssel abgelehnt" if f.status in (401, 403) else "antwortet nicht"
        klasse = "marke-knapp"
    return HTMLResponse(f'<span class="marke {klasse}">{stand}</span>')


def _verbindungen(
    request: Request,
    status: int = 200,
    dienst: str = "",
    adresse="",
    fehler=None,
    modell=None,
    link=None,
    rollen=None,
    texte=None,
    anbieter: str = "",
):
    """Ein Dienst auf seiner Seite. Beim Einrichten ohne `dienst` alle auf einmal."""
    state = request.app.state
    with state.db.lesen() as con:
        aktive = e.aktive_bereiche(con, state.bereiche)
        noetig = [dienst] if dienst else _noetig(request, aktive)
        stand = {d: e.verbindung(con, d, state.settings.secret_key) for d in noetig}
        muell, weitere = e.lesen(con, "kalender_muell", ""), e.lesen(con, "kalender", [])
        energie = e.lesen(con, "energie", None)
        if modell is None:
            modell = e.lesen(con, "sprachmodell_modell", "")
        if rollen is None:
            rollen = ki.modelle(con)
        if link is None:
            link = dokumente.link(con)
        benutzte, preise = modellwahl.benutzt(con), modellwahl.gemerkt(con)
    kalender, sensoren, kalender_fehler = {}, {}, None
    if ha := stand.get("homeassistant"):
        try:
            if "termine" in aktive:
                kalender = homeassistant.kalender(ha, state.transport, STAND_S)
            if "energie" in aktive:
                sensoren = homeassistant.sensoren(ha, state.transport, STAND_S)
        except DienstFehler as f:
            kalender_fehler = str(f)
    return _seite(
        request,
        "verbindungen",
        status,
        aktive=aktive,
        dienste=[(d, *DIENSTE[d], stand[d].adresse if stand[d] else None) for d in noetig],
        kalender=kalender,
        sensoren=sensoren,
        messwerte=homeassistant.MESSWERTE,
        energie=homeassistant.vorschlag(sensoren) if energie is None else energie,
        energie_neu=energie is None,
        titel=DIENSTE[dienst][0] if dienst else "",
        einzeln=bool(dienst),
        kalender_fehler=kalender_fehler,
        muell=muell,
        weitere=weitere,
        betroffen=dienst if fehler else "",
        eingabe=adresse,
        modell=modell,
        ki=_modellfelder(
            state,
            stand.get("sprachmodell"),
            anbieter,
            {"modell": modell, **rollen},
            texte or {},
            adresse if dienst == "sprachmodell" and fehler else None,
            (benutzte, preise),
        )
        if "sprachmodell" in noetig
        else None,
        link=link,
        fehler=fehler,
    )


def _bei_openrouter(adresse: str) -> bool:
    try:
        return sprachmodell.ist_openrouter(e.Verbindung("", e.adresse_pruefen(adresse), ""))
    except e.EingabeFehler:
        return False


def _modellfelder(state, v, anbieter: str, gewaehlt: dict, texte: dict, eingabe, stand) -> dict:
    """Bei OpenRouter ein Dropdown je Aufgabe, sonst Textfelder mit Vorschlägen des Anbieters.

    `eingabe` ist die Adresse nach einem Fehler. Welche Felder kommen, richtet sich dann nach ihr,
    sonst nach `anbieter` und der gespeicherten Verbindung.
    """
    if eingabe is not None:
        openrouter = _bei_openrouter(eingabe)
    elif anbieter:
        openrouter = anbieter == "openrouter"
    else:
        openrouter = v is None or sprachmodell.ist_openrouter(v)
    passt = v is not None and sprachmodell.ist_openrouter(v) == openrouter
    if passt:
        liste = ki.liste(state, v)
    elif openrouter:  # noch nicht verbunden: Die Liste ist öffentlich, ein Schlüssel geht nicht mit
        liste = ki.liste(state, e.Verbindung("sprachmodell", sprachmodell.OPENROUTER, ""))
    else:
        liste = {}
    if not passt and eingabe is None:  # getrennt oder ein anderer Anbieter: nur, was es hier gibt
        gewaehlt = {k: m for k, m in gewaehlt.items() if openrouter and m in liste}
    wahl = {k: gewaehlt.get(k, "") for k in modellwahl.AUFGABEN}
    adresse = eingabe if eingabe is not None else v.adresse if passt else ""
    if not openrouter:
        namen = {k: a.name for k, a in modellwahl.AUFGABEN.items()}
        kennungen = sorted(liste)[:200]
        return {"openrouter": False, "adresse": adresse, "passt": passt, "liste": kennungen} | {
            "felder": [(k, n, wahl[k]) for k, n in namen.items()]
        }
    # Gespeichertes ohne eigene Wahl nutzt das allgemeine Modell, das steht dann auch da
    allgemein = "" if wahl["modell"] == modellwahl.ANDERES else wahl["modell"]
    return {
        "openrouter": True,
        "adresse": adresse or sprachmodell.OPENROUTER,
        "passt": passt,
        "liste": bool(liste),
        "felder": [
            modellwahl.feld(k, liste, heute(), wahl[k] or allgemein, texte.get(k, ""))
            for k in modellwahl.AUFGABEN
        ],
        "hinweise": modellwahl.hinweise(liste, *stand, heute()) if passt else [],
    }


def _zurueck(request: Request, dienst: str) -> RedirectResponse:
    """Auf die Seite des Dienstes. Beim Einrichten stehen alle untereinander."""
    with request.app.state.db.lesen() as con:
        offen = e.lesen(con, "einrichtung_offen", False)
    return _zur("verbindungen" if offen else f"verbindungen/{dienst}")


def _verbindung_geaendert(request: Request, dienst: str) -> RedirectResponse:
    """Bausteine holen danach vielleicht lange Daten nach, darauf wartet hier niemand."""
    request.app.state.speicher.leeren()
    antwort = _zurueck(request, dienst)
    antwort.background = BackgroundTasks()
    for b in request.app.state.bausteine:
        if b.dienst == dienst and b.neu_verbunden:
            antwort.background.add_task(b.neu_verbunden)
    return antwort


@router.get("/verbindungen", dependencies=[Depends(verwalter)])
def verbindungen_seite(request: Request):
    with request.app.state.db.lesen() as con:
        if e.lesen(con, "einrichtung_offen", False):
            return _verbindungen(request)
        aktive = e.aktive_bereiche(con, request.app.state.bereiche)
        zeilen = _dienstzeilen(con, _noetig(request, aktive))
    return _seite(request, "verbindungen", vorlage="uebersicht", gruppen=[("", zeilen)])


@router.get("/verbindungen/{dienst}", dependencies=[Depends(verwalter)])
def verbindung_seite(request: Request, dienst: str, anbieter: str = ""):
    if dienst not in DIENSTE:
        raise HTTPException(404)
    return _verbindungen(request, dienst=dienst, anbieter=anbieter)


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
        return _zurueck(request, "homeassistant")
    with state.db.schreiben() as con:
        e.setzen(con, "kalender_muell", muell if muell in bekannt else "")
        e.setzen(con, "kalender", [k for k in bekannt if k in kalender and k != muell])
    state.speicher.leeren()
    hinweis(request, "Kalender gespeichert.")
    return _zurueck(request, "homeassistant")


@router.post("/verbindungen/energie", dependencies=[Depends(verwalter)])
async def energie_speichern(request: Request):
    form, state = await request.form(), request.app.state

    def speichern() -> None:
        with state.db.lesen() as con:
            v = e.verbindung(con, "homeassistant", state.settings.secret_key)
        try:
            bekannt = homeassistant.sensoren(v, state.transport) if v else {}
        except DienstFehler as f:
            return hinweis(request, str(f), "fehler")
        auswahl = {k: str(form.get(k, "")) for k, *_ in homeassistant.MESSWERTE}
        with state.db.schreiben() as con:
            e.setzen(con, "energie", {k: s for k, s in auswahl.items() if s in bekannt})
        hinweis(request, "Sensoren gespeichert.")

    await run_in_threadpool(speichern)
    return _zurueck(request, "homeassistant")


@router.post("/verbindungen/sprachmodell/wechseln", dependencies=[Depends(verwalter)])
def modell_wechseln(request: Request, von: str = Form(""), auf: str = Form("")):
    """Der Knopf eines Hinweises. Ohne `auf` ist nur der neue Preis in Ordnung."""
    state = request.app.state
    with state.db.lesen() as con:
        v = e.verbindung(con, "sprachmodell", state.settings.secret_key)
    liste = ki.liste(state, v) if v else {}
    with state.db.schreiben() as con:
        stand = modellwahl.benutzt(con), modellwahl.gemerkt(con)
        h = next((h for h in modellwahl.hinweise(liste, *stand, heute()) if h.modell == von), None)
        if h and not auf:
            modellwahl.merken(con, liste, von)
            text = "Der neue Preis ist notiert."
        elif h and h.nachfolger and h.nachfolger.kennung == auf:
            modellwahl.wechseln(con, von, auf, liste)
            text = f"Gewechselt auf {h.nachfolger.name}."
        else:
            text = ""
    hinweis(request, text or "Das hat sich inzwischen geändert.", "ok" if text else "warnung")
    return _zurueck(request, "sprachmodell")


def _gewaehlt(aufgabe: str, wert: str, anderes: str, pflicht: bool) -> str:
    """Die Kennung aus Dropdown oder Textfeld. Leer heißt: das allgemeine Modell."""
    a = modellwahl.AUFGABEN[aufgabe].name
    if wert == modellwahl.ANDERES:
        if not anderes.strip():
            raise e.EingabeFehler(f"{a}: Bitte die Kennung des Modells eintragen.")
        wert = anderes
    if not wert.strip() and not pflicht:
        return ""
    try:
        return sprachmodell.modell_pruefen(wert)
    except e.EingabeFehler as f:
        raise e.EingabeFehler(f"{a}: {f}") from None


@router.post("/verbindungen/{dienst}", dependencies=[Depends(verwalter)])
def verbindung_speichern(
    request: Request,
    dienst: str,
    adresse: str = Form(""),
    schluessel: str = Form(""),
    modell: str = Form(""),
    link: str = Form(""),
    sammeln: str = Form(""),
    planen: str = Form(""),
    lektion: str = Form(""),
    modell_anderes: str = Form(""),
    sammeln_anderes: str = Form(""),
    planen_anderes: str = Form(""),
    lektion_anderes: str = Form(""),
):
    if dienst not in DIENSTE:
        raise HTTPException(404)
    state = request.app.state
    with state.db.lesen() as con:
        alt = e.verbindung(con, dienst, state.settings.secret_key)
    rollen = {"sammeln": sammeln[:200], "planen": planen[:200], "lektion": lektion[:200]}
    texte = {
        "modell": modell_anderes[:200],
        "sammeln": sammeln_anderes[:200],
        "planen": planen_anderes[:200],
        "lektion": lektion_anderes[:200],
    }
    wahl, liste = {"modell": modell[:200], **rollen}, {}
    try:
        v = e.verbindung_pruefen(alt, dienst, adresse, schluessel)
        if dienst == "sprachmodell":
            fertig = {k: _gewaehlt(k, w, texte[k], k == "modell") for k, w in wahl.items()}
            modell = fertig.pop("modell")
            rollen = {k: m for k, m in fertig.items() if m}
            liste = ki.pruefen(state, v, modell, list(rollen.values()))
        else:
            link = dokumente.link_pruefen(link) if dienst == "paperless" else link
            _pruefen(v, state.transport)
    except (e.EingabeFehler, DienstFehler) as f:
        eingaben = (adresse[:500], str(f), wahl.pop("modell") or None)
        return _verbindungen(request, 422, dienst, *eingaben, link[:500] or None, wahl, texte)
    with state.db.schreiben() as con:
        e.verbindung_speichern(con, v, state.settings.secret_key)
        if dienst == "immich":
            e.setzen(con, "foto", None)
        if dienst == "sprachmodell":
            modellwahl.speichern(con, modell, rollen, liste)
        if dienst == "paperless":
            dokumente.verbunden(con, link, heute())
    hinweis(request, f"{DIENSTE[dienst][0]} ist verbunden.")
    return _verbindung_geaendert(request, dienst)


@router.post("/verbindungen/{dienst}/trennen", dependencies=[Depends(verwalter)])
def verbindung_trennen(request: Request, dienst: str):
    if dienst not in DIENSTE:
        raise HTTPException(404)
    with request.app.state.db.schreiben() as con:
        e.verbindung_trennen(con, dienst)
        if dienst == "immich":
            e.setzen(con, "foto", None)
    hinweis(request, f"Verbindung zu {DIENSTE[dienst][0]} getrennt, der Schlüssel ist gelöscht.")
    return _verbindung_geaendert(request, dienst)


# --- Astro -------------------------------------------------------------------------------------


def _ha(request: Request) -> e.Verbindung | None:
    with request.app.state.db.lesen() as con:
        return e.verbindung(con, "homeassistant", request.app.state.settings.secret_key)


def _grad(wert: float) -> str:
    """Vier Nachkommastellen sind etwa zehn Meter, genauer muss es nicht sein."""
    return f"{wert:.4f}".rstrip("0").rstrip(".").replace(".", ",")


RICHTUNGEN = ("Nord", "Nordost", "Ost", "Südost", "Süd", "Südwest", "West", "Nordwest")


def _alben(request: Request, gewaehlt: str) -> tuple[list[tuple[str, str]] | None, str]:
    """Die Alben aus Immich und was dabei schiefging. `None`: Immich ist nicht verbunden."""
    state = request.app.state
    with state.db.lesen() as con:
        v = e.verbindung(con, "immich", state.settings.secret_key)
    if v is None:
        return None, ""
    liste, fehler = [], ""
    try:
        liste = immich.alben(v, state.transport)
    except DienstFehler as f:
        fehler = str(f)
    if gewaehlt and gewaehlt not in dict(liste):
        liste.append((gewaehlt, "bisheriges Album"))
    return liste, fehler


def _astro(request: Request, status: int = 200, werte: dict | None = None, fehler=None):
    v, handys = _ha(request), []
    with request.app.state.db.lesen() as con:
        a = e.astro(con)
    if v:
        with suppress(DienstFehler):
            handys = homeassistant.handys(v, request.app.state.transport)
    if a.handy and a.handy not in handys:
        handys.append(a.handy)
    vorgabe = {
        "breite": _grad(a.ort.breite) if a.ort else "",
        "laenge": _grad(a.ort.laenge) if a.ort else "",
        "teleskop": a.teleskop,
        "lang": _grad(a.feld[0]),
        "kurz": _grad(a.feld[1]),
        "handy": a.handy,
        "ab": a.ab,
        "kachel_ab": a.kachel_ab,
        "album": a.album,
        "horizont": (a.ort.horizont if a.ort else ()) or [0] * 8,
    }
    werte = werte or vorgabe
    alben, albumfehler = _alben(request, werte["album"])
    return _seite(
        request,
        "astro",
        status,
        werte=werte,
        alben=alben,
        albumfehler=albumfehler,
        richtungen=RICHTUNGEN,
        teleskope=TELESKOPE,
        handys=handys,
        ha=v is not None,
        fehler=fehler,
    )


@router.get("/astro", dependencies=[Depends(verwalter)])
def astro_seite(request: Request):
    return _astro(request)


@router.post("/astro/standort", dependencies=[Depends(verwalter)])
def astro_standort(request: Request):
    v, state = _ha(request), request.app.state
    if v is None:
        raise HTTPException(404)
    try:
        ort = Ort(*homeassistant.standort(v, state.transport))
    except DienstFehler as f:
        hinweis(request, str(f), "fehler")
        return _zur("astro")
    with state.db.schreiben() as con:
        a = e.astro(con)
        # Die freie Sicht gehört zum selben Garten und bleibt
        ort = replace(ort, horizont=a.ort.horizont if a.ort else ())
        e.astro_setzen(con, replace(a, ort=ort))
    hinweis(request, "Standort aus Home Assistant übernommen.")
    return _zur("astro")


@router.post("/astro", dependencies=[Depends(verwalter)])
def astro_speichern(
    request: Request,
    breite: str = Form(""),
    laenge: str = Form(""),
    teleskop: str = Form(""),
    lang: str = Form("2"),
    kurz: str = Form("1,5"),
    handy: str = Form(""),
    ab: str = Form("70"),
    kachel_ab: str = Form("40"),
    album: str = Form(""),
    horizont: list[str] = Form([]),
):
    werte = {
        "breite": breite[:20],
        "laenge": laenge[:20],
        "teleskop": teleskop,
        "lang": lang[:20],
        "kurz": kurz[:20],
        "handy": handy,
        "ab": ab[:20],
        "kachel_ab": kachel_ab[:20],
        "album": album if re.fullmatch(r"[0-9a-fA-F-]{36}", album) else "",
        "horizont": [x[:20] for x in (*horizont, *[""] * 8)[:8]],
    }
    try:
        ort = Ort(e.grad(breite, "Breitengrad", -66, 66), e.grad(laenge, "Längengrad", -180, 180))
        kante = tuple(
            round(e.grad(x, f"Freie Sicht nach {name}", 0, 90)) if x.strip() else 0
            for name, x in zip(RICHTUNGEN, werte["horizont"], strict=True)
        )
        ort = replace(ort, horizont=kante if any(kante) else ())
        feld = (0.2, 20.0)
        seiten = sorted((e.grad(lang, "Bildfeld", *feld), e.grad(kurz, "Bildfeld", *feld)))
        schwelle = round(e.grad(ab, "Punkte für die Nachricht", 1, 100))
        kachel = round(e.grad(kachel_ab, "Punkte für die Kachel", 0, 100))
        if handy and not re.fullmatch(r"mobile_app_[a-z0-9_]{1,80}", handy):
            raise e.EingabeFehler("Dieses Handy gibt es nicht.")
        if teleskop not in (*TELESKOPE, "eigenes"):
            raise e.EingabeFehler("Bitte ein Teleskop auswählen.")
    except e.EingabeFehler as f:
        return _astro(request, 422, werte, str(f))
    with request.app.state.db.schreiben() as con:
        feld = (seiten[1], seiten[0])
        neu = e.Astro(ort, teleskop, feld, handy, schwelle, kachel, werte["album"])
        e.astro_setzen(con, neu)
        schema = "https" if request.app.state.settings.https else request.url.scheme
        e.setzen(con, "astro_adresse", f"{schema}://{request.headers['host']}/astro")
    hinweis(request, "Astro gespeichert.")
    return _zur("astro")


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
