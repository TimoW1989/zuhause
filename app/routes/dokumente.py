"""Dokumente: neue Post einordnen, Fristen und Beträge bestätigen, Steuermappe, Suche."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import PurePath
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from app import dokumente as d
from app import einstellungen, fundstellen, projekte, steuermappe, unterlagen
from app.dienste import paperless
from app.dienste.abruf import DienstFehler
from app.dienste.paperless import Dok
from app.einstellungen import EingabeFehler, Verbindung
from app.web import angemeldet, heute, hinweis, render

JE_SEITE = 10
VORSCHAU = 100  # so viele Dokumente ordnet eine Regel auf einmal ein
KURZ_S = 60  # so lange gilt, was Paperless geantwortet hat
DATEIEN_MAX = 10
DATEI_MAX = 25 * 1024 * 1024
ANFRAGE_MAX = 60 * 1024 * 1024
_AUFTRAG = re.compile(r"[0-9a-f-]{36}")


def _eingeschaltet(request: Request) -> None:
    if any(isinstance(w, int) and w > 2**31 for w in request.path_params.values()):
        raise HTTPException(404)
    with request.app.state.db.lesen() as con:
        if "dokumente" not in einstellungen.aktive_bereiche(con, request.app.state.bereiche):
            raise HTTPException(404)


router = APIRouter(dependencies=[Depends(angemeldet), Depends(_eingeschaltet)])


# --- Hilfen --------------------------------------------------------------------------------------


def _seite(request: Request, vorlage: str, status: int = 200, **ctx):
    tag = heute()
    ctx |= {
        "heute": tag,
        "euro": d.euro,
        "tag": lambda t: d.tag_text(t, tag),
        "wann": lambda t: d.wann(t, tag),
        "bereiche": d.BEREICHE,
        "themen": d.THEMEN,
        "arten": fundstellen.ARTEN,
        "pfad": "/dokumente",
    }
    return render(request, vorlage, status, **ctx)


def _zu(ziel: str) -> RedirectResponse:
    return RedirectResponse(ziel, status_code=303)


def _htmx(request: Request) -> bool:
    return "hx-request" in request.headers


def _verbindung(request: Request) -> Verbindung | None:
    state = request.app.state
    with state.db.lesen() as con:
        return einstellungen.verbindung(con, "paperless", state.settings.secret_key)


def _noetig(request: Request) -> Verbindung:
    v = _verbindung(request)
    if v is None:
        raise DienstFehler("Paperless ist noch nicht verbunden.")
    return v


def _oeffnen(request: Request, v: Verbindung | None) -> str:
    """Anfang der Adresse, unter der der Browser ein Dokument öffnet."""
    with request.app.state.db.lesen() as con:
        basis = d.link(con) or (v.adresse if v else "")
    return f"{basis}/documents/" if basis else ""


def _namen(request: Request, v: Verbindung) -> dict[int, str]:
    state = request.app.state
    return state.speicher.holen(
        ("paperless-absender", v.adresse),
        KURZ_S,
        lambda: paperless.absender(v, state.transport),
        paperless.FEHLER_S,
    )


def _dokumente(request: Request, v: Verbindung, ids: list[int]) -> list[Dok]:
    state = request.app.state

    def laden() -> list[Dok]:
        # Beide Abfragen zugleich: Antwortet Paperless langsam, wartet die Seite nur einmal
        with ThreadPoolExecutor(1) as nebenher:
            namen = nebenher.submit(_namen, request, v)
            return paperless.dokumente(v, ids, namen.result, state.transport)

    schluessel = ("paperless-dokumente", v.adresse, *ids)
    return state.speicher.holen(schluessel, KURZ_S, laden, paperless.FEHLER_S)


def _dokument(request: Request, nr: int) -> Dok | None:
    return next(iter(_dokumente(request, _noetig(request), [nr])), None)


# --- Neu eingegangen -----------------------------------------------------------------------------


def _offene(request: Request, v: Verbindung) -> list[int]:
    """Nummern aller Dokumente, die noch niemand angesehen hat."""
    state = request.app.state
    with state.db.lesen() as con:
        ab, bekannt = d.ab(con, heute()).isoformat(), d.bekannte(con)
    ids = state.speicher.holen(
        ("paperless-neu", v.adresse, ab),
        KURZ_S,
        lambda: paperless.kennungen(v, state.transport, added__date__gte=ab),
        paperless.FEHLER_S,
    )
    return [i for i in ids if i not in bekannt]


def _fristen(dok: Dok) -> list[fundstellen.Frist]:
    return fundstellen.fristen(dok.text, dok.datum)


def _neu(request: Request, seite: int = 1) -> dict:
    """Alles für den Teil „Neu eingegangen“; ohne Paperless steht dort der Grund."""
    tag = heute()
    with request.app.state.db.lesen() as con:
        regeln, ab = d.regeln(con), d.ab(con, tag)
    ctx = {"karten": [], "offen": 0, "seite": seite, "ab": ab, "fehler": None}
    ctx["ohne_verbindung"] = (v := _verbindung(request)) is None
    if v is None:
        return ctx
    try:
        with ThreadPoolExecutor(1) as nebenher:
            nebenher.submit(_namen, request, v)  # liegt gleich bereit; Fehler zeigt die Liste
            offen = _offene(request, v)
        von = (seite - 1) * JE_SEITE
        liste = _dokumente(request, v, offen[von : von + JE_SEITE])
    except DienstFehler as f:
        return ctx | {"fehler": str(f)}
    karten = [
        {
            "dok": dok,
            "regel": d.regel_fuer(regeln, dok),
            "frist": next((f for f in _fristen(dok) if f.tag >= tag), None),
            "betrag": next(iter(fundstellen.betraege(dok.text)), None),
        }
        for dok in liste
    ]
    return ctx | {
        "karten": karten,
        # Was eine Frist nennt, soll niemand ungesehen ablegen
        "nach_regel": [k["dok"].id for k in karten if k["regel"] and not k["frist"]],
        "offen": len(offen),
        "weitere": len(offen) > seite * JE_SEITE,
        "seit": [
            (f"{tag.year}-01-01", f"Seit Januar {tag.year}"),
            (f"{tag.year - 1}-01-01", f"Seit Januar {tag.year - 1}"),
            ("1990-01-01", "Alles"),
            (tag.isoformat(), "Nur ab heute"),
        ],
    }


def _neu_antwort(request: Request, text: str, eintrag: d.Eintrag | None = None, art="ok"):
    """Mit htmx der neue Teil, sonst zurück auf die Seite."""
    if not _htmx(request):
        hinweis(request, text, art)
        return _zu("/dokumente/neu")
    immer = False
    if eintrag and eintrag.bereich and eintrag.absender:
        with request.app.state.db.lesen() as con:
            dok = Dok(eintrag.id, eintrag.titel, eintrag.absender, eintrag.datum)
            immer = d.regel_fuer(d.regeln(con), dok) is None
    meldung = {"text": text, "eintrag": eintrag, "immer": immer, "art": art}
    return _seite(request, "teile/dokumente_neu.html", meldung=meldung, **_neu(request))


@router.get("/teile/dokumente")
def kachel(request: Request):
    """Nur wenn etwas da ist: Eine leere Kachel hilft morgens niemandem."""
    n = _neu(request)
    if not n["karten"]:
        return Response("", media_type="text/html")
    return _seite(request, "teile/dokumente.html", **n)


@router.get("/teile/dokumente/neu")
def neu_teil(request: Request):
    return _seite(request, "teile/dokumente_neu.html", **_neu(request))


@router.get("/dokumente/neu")
def neu_seite(request: Request, seite: int = Query(1, ge=1, le=10000)):
    return _seite(request, "dokumente/neu.html", **_neu(request, seite))


@router.post("/dokumente/{nr:int}/ablegen")
def ablegen(request: Request, nr: int, bereich: str = Form(d.OHNE), regel: int = Form(0)):
    """Ein Tipp auf der Karte: Bereich, Vorschlag der Regel oder „nichts zu tun“."""
    try:
        dok = _dokument(request, nr)
        if dok is None:
            raise EingabeFehler("Dieses Dokument gibt es in Paperless nicht mehr.")
        with request.app.state.db.schreiben() as con:
            r = next((r for r in d.regeln(con) if r.id == regel), None)
            if r:
                e = d.neu(r.bereich, dok, r.thema)
            else:
                e = d.neu("" if bereich == d.OHNE else bereich, dok)
            frisch = d.speichern(con, e, nur_neu=True)
            e = d.eintrag(con, nr)
    except (DienstFehler, EingabeFehler) as f:
        return _neu_antwort(request, str(f), art="fehler")
    wo = f"liegt unter {e.bereich_name}" if e.bereich else "ist als angesehen gemerkt"
    return _neu_antwort(request, f"„{e.titel}“ {wo if frisch else 'war schon eingeordnet'}.", e)


@router.post("/dokumente/{nr:int}/immer")
def immer_so(request: Request, nr: int):
    with request.app.state.db.schreiben() as con:
        e = d.eintrag(con, nr)
        if e is None:
            raise HTTPException(404)
        try:
            d.regel_speichern(con, "absender", e.absender, e.bereich, e.thema)
        except EingabeFehler as f:
            text, art = str(f), "fehler"
        else:
            text, art = f"Neue Post von {e.absender} schlägt ab jetzt {e.bereich_name} vor.", "ok"
    return _neu_antwort(request, text, art=art)


@router.post("/dokumente/nach-regel")
def nach_regel(request: Request, nr: list[int] = Form(default=[])):
    try:
        liste = _dokumente(request, _noetig(request), nr[:JE_SEITE])
    except DienstFehler as f:
        return _neu_antwort(request, str(f), art="fehler")
    anzahl = 0
    with request.app.state.db.schreiben() as con:
        regeln = d.regeln(con)
        for dok in liste:
            if r := d.regel_fuer(regeln, dok):
                anzahl += d.speichern(con, d.neu(r.bereich, dok, r.thema), nur_neu=True)
    return _neu_antwort(request, f"{_anzahl(anzahl)} nach Regel eingeordnet.")


def _anzahl(n: int) -> str:
    return "Ein Dokument" if n == 1 else f"{n} Dokumente"


@router.post("/dokumente/ab")
def ab_setzen(request: Request, ab: str = Form("")):
    try:
        tag = min(d.tag_lesen(ab, "Zeitraum"), heute())
    except EingabeFehler as f:
        hinweis(request, str(f), "fehler")
        return _zu("/dokumente/neu")
    with request.app.state.db.schreiben() as con:
        d.ab_setzen(con, tag)
    return _zu("/dokumente/neu")


# --- Übersicht und Listen ------------------------------------------------------------------------


@router.get("/dokumente")
def uebersicht(request: Request):
    """Kommt ohne Paperless aus, „Neu eingegangen“ lädt nach."""
    with request.app.state.db.lesen() as con:
        ctx = {
            "fristen": d.offene_fristen(con),
            "anzahl": d.je_bereich(con),
            "jahr": d.steuerjahr(heute()),
            "regeln": len(d.regeln(con)),
        }
        ctx["steuer"] = d.steuer(con, ctx["jahr"])
        ctx["fehlt"] = sum(e.stand == "fehlt" for e in d.erwartet(con, ctx["jahr"]))
    verbunden = _verbindung(request) is not None
    return _seite(request, "dokumente/uebersicht.html", verbunden=verbunden, **ctx)


@router.get("/dokumente/bereich/{bereich}")
def bereich_seite(request: Request, bereich: str):
    if bereich not in d.BEREICHE and bereich != d.OHNE:
        raise HTTPException(404)
    with request.app.state.db.lesen() as con:
        jahre = d.im_bereich(con, "" if bereich == d.OHNE else bereich)
    name = "Ohne Bereich" if bereich == d.OHNE else d.BEREICHE[bereich][0]
    return _seite(request, "dokumente/bereich.html", name=name, bereich=bereich, jahre=jahre)


@router.get("/dokumente/suche")
def suche(request: Request, q: str = "", seite: int = Query(1, ge=1, le=1000)):
    q = " ".join(q.split())[:200]
    ctx = {"q": q, "seite": seite, "treffer": None, "fehler": None, "hier": [], "eintraege": {}}
    if len(q) >= 2:
        try:
            v = _noetig(request)
            namen = _namen(request, v)
            ctx["treffer"] = paperless.suchen(v, q, seite, namen, request.app.state.transport)
        except DienstFehler as f:
            ctx["fehler"] = str(f)
        with request.app.state.db.lesen() as con:
            if ctx["treffer"]:
                eintraege = (d.eintrag(con, dok.id) for dok, _ in ctx["treffer"].treffer)
                ctx["eintraege"] = {e.id: e for e in eintraege if e}
            else:
                ctx["hier"] = d.finden(con, q)
    if ctx["treffer"] and ctx["treffer"].gesamt > seite * 20:
        ctx["weiter"] = "/dokumente/suche?" + urlencode({"q": q, "seite": seite + 1})
    return _seite(request, "dokumente/suche.html", **ctx)


# --- Ein Dokument --------------------------------------------------------------------------------


def _werte(e: d.Eintrag | None, regel: d.Regel | None, dok: Dok) -> dict:
    """Vorbelegung des Formulars: das Gespeicherte, sonst was eine Regel sagt."""
    if e:
        return {
            "bereich": e.bereich or d.OHNE,
            "thema": e.thema,
            "jahr": e.jahr or e.datum.year,
            "betrag_wahl": str(e.betrag or ""),
            "frist_wahl": f"{e.frist}|{e.art}" if e.frist else "",
            "erledigt": bool(e.erledigt),
        }
    vorschlag = {"bereich": regel.bereich, "thema": regel.thema} if regel else {}
    return {"bereich": "", "thema": "", "jahr": dok.datum.year, **vorschlag}


PROJEKTE_OFFEN = 3  # gehört es zu keinem, stehen so viele gleich da, mehr klappen auf
Ziele = list[tuple[str, list[tuple[str, str]]]]


def _weiter(request: Request, con, nr: int) -> tuple[Ziele, Ziele]:
    """Wohin sich ein eingeordnetes Dokument übernehmen lässt, statt es dort neu einzutippen:
    zuerst das Projekt, zu dem es gehört, dann die anderen Bereiche. Übrige Projekte getrennt."""
    aktive = einstellungen.aktive_bereiche(con, request.app.state.bereiche)
    ziele, andere = [], []
    if "projekte" in aktive:
        eigene = {p.id for p, _ in unterlagen.projekte_zu(con, nr)}
        for p in projekte.alle(con, projekte.Projekt):
            basis = f"/projekte/{p.id}"
            wege = [
                ("Rechnung", f"{basis}/rechnungen/neu?dokument={nr}"),
                ("Angebot", f"{basis}/angebote/neu?dokument={nr}"),
            ]
            if p.id in eigene and p.lage != "verworfen":
                ziele.append((f"Projekt {p.name}", wege))
            elif p.lage in ("geplant", "laeuft"):
                andere.append((f"Projekt {p.name}", wege))
    if "haushalt" in aktive:
        wege = [("Gerät mit Garantie", f"/haushalt/geraete/neu?dokument={nr}")]
        ziele.append(("Haushalt", wege))
    if "finanzen" in aktive:
        wege = [("Vertrag oder feste Ausgabe", f"/finanzen/vertraege/neu?dokument={nr}")]
        ziele.append(("Finanzen", wege))
    if not any(p.startswith("Projekt ") for p, _ in ziele) and len(andere) <= PROJEKTE_OFFEN:
        return andere + ziele, []
    return ziele, andere


def _dokumentseite(request: Request, nr: int, status=200, werte=None, fehler=None):
    v, dok, hinweis_ = _verbindung(request), None, None
    try:
        dok = _dokument(request, nr)
        fort = dok is None
    except DienstFehler as f:
        hinweis_, fort = str(f), False
    with request.app.state.db.lesen() as con:
        e, regeln = d.eintrag(con, nr), d.regeln(con)
        weiter, andere_projekte = _weiter(request, con, nr) if e else ([], [])
        gehoert_zu, projekt_wahl = [], []
        if "projekte" in einstellungen.aktive_bereiche(con, request.app.state.bereiche):
            gehoert_zu = unterlagen.projekte_zu(con, nr)
            projekt_wahl = [
                p for p in projekte.alle(con, projekte.Projekt) if p.lage != "verworfen"
            ]
    if dok is None and e is None:
        if fort:
            raise HTTPException(404, "Dieses Dokument gibt es in Paperless nicht.")
        dok = Dok(nr, f"Dokument {nr}", "", heute())
    elif dok is None:
        dok = Dok(nr, e.titel, e.absender, e.datum)
    regel = None if e else d.regel_fuer(regeln, dok)
    w = werte or _werte(e, regel, dok)
    betraege = [(str(b.cent), d.euro(b.cent), b.stelle) for b in fundstellen.betraege(dok.text)]
    fristen = [(f.wert, f.tag, f.art, f) for f in _fristen(dok)]
    if e and e.betrag and str(e.betrag) not in [b[0] for b in betraege]:
        betraege.insert(0, (str(e.betrag), d.euro(e.betrag), None))
    if e and e.frist and f"{e.frist}|{e.art}" not in [f[0] for f in fristen]:
        fristen.insert(0, (f"{e.frist}|{e.art}", e.frist, e.art, None))
    basis = _oeffnen(request, v)
    return _seite(
        request,
        "dokumente/dokument.html",
        status,
        dok=dok,
        e=e,
        w=w,
        regel=regel,
        betraege=betraege,
        fristen=fristen,
        fort=fort,
        weiter=weiter,
        andere_projekte=andere_projekte,
        gehoert_zu=gehoert_zu,
        projekt_wahl=projekt_wahl,
        projekt_arten=list(unterlagen.ARTEN.items()),
        paperless_fehler=hinweis_,
        oeffnen=f"{basis}{nr}/details" if basis and not fort else "",
        fehler=fehler,
    )


@router.get("/dokumente/{nr:int}")
def dokument(request: Request, nr: int):
    return _dokumentseite(request, nr)


@router.get("/dokumente/{nr:int}/bild")
def bild(request: Request, nr: int):
    """Reicht das Vorschaubild durch; der Token bleibt auf dem Server."""
    state = request.app.state
    try:
        v = _noetig(request)
        inhalt, art = state.speicher.holen(
            ("paperless-bild", v.adresse, nr), 3600, lambda: paperless.bild(v, nr, state.transport)
        )
    except DienstFehler as f:
        raise HTTPException(404 if f.status == 404 else 502, "Kein Vorschaubild") from None
    return Response(inhalt, media_type=art, headers={"Cache-Control": "private, max-age=3600"})


def _betrag(wahl: str, eigener: str) -> int | None:
    """Selbst Eingetragenes geht vor."""
    if (wert := d.betrag_lesen(eigener)) is not None:
        return wert
    if not wahl:
        return None
    if not re.fullmatch(r"\d{1,12}", wahl) or not 0 < int(wahl) <= d.BETRAG_MAX:
        raise EingabeFehler("Bitte einen Betrag wählen.")
    return int(wahl)


def _frist(wahl: str, eigene: str, art: str) -> tuple[date | None, str]:
    if not eigene.strip():
        eigene, _, art = wahl.partition("|")
    if not eigene.strip():
        return None, ""
    if art not in fundstellen.ARTEN:
        raise EingabeFehler("Bitte wählen, was bis zur Frist zu tun ist.")
    return d.tag_lesen(eigene), art


@router.post("/dokumente/{nr:int}")
def dokument_speichern(
    request: Request,
    nr: int,
    bereich: str = Form(""),
    thema: str = Form(""),
    jahr: str = Form(""),
    betrag_wahl: str = Form(""),
    betrag: str = Form(""),
    frist_wahl: str = Form(""),
    frist: str = Form(""),
    art: str = Form("zahlen"),
    erledigt: str = Form(""),
    immer: str = Form(""),
    weiter: str = Form(""),
):
    werte = {
        "bereich": bereich,
        "thema": thema,
        "jahr": jahr[:10],
        "betrag_wahl": betrag_wahl,
        "betrag": betrag[:40],
        "frist_wahl": frist_wahl,
        "frist": frist[:10],
        "art": art,
        "erledigt": erledigt,
        "immer": immer,
    }
    db = request.app.state.db
    with db.lesen() as con:
        alt = d.eintrag(con, nr)
    try:
        if not bereich:
            raise EingabeFehler("Bitte einen Bereich wählen. „Kein Bereich“ geht auch.")
        try:
            dok = _dokument(request, nr)
        except DienstFehler:
            if alt is None:
                raise
            dok = None
        if dok is None and alt is None:
            raise EingabeFehler("Dieses Dokument gibt es in Paperless nicht mehr.")
        dok = dok or Dok(nr, alt.titel, alt.absender, alt.datum)
        tag, art = _frist(frist_wahl, frist, art)
        fertig = None
        if tag and erledigt and alt and alt.frist == tag:
            fertig = alt.erledigt or heute().isoformat()
        e = d.neu(
            "" if bereich == d.OHNE else bereich,
            dok,
            thema,
            jahr=d.jahr_lesen(jahr) if thema else None,
            betrag=_betrag(betrag_wahl, betrag),
            frist=tag,
            art=art,
            erledigt=fertig,
        )
        bezahlt = ""
        with db.schreiben() as con:
            d.speichern(con, e)
            if fertig and not alt.erledigt:
                bezahlt = unterlagen.frist_erledigt(con, nr, heute())
            if immer and e.bereich and e.absender:
                d.regel_speichern(con, "absender", e.absender, e.bereich, e.thema)
    except (EingabeFehler, DienstFehler) as f:
        return _dokumentseite(request, nr, 422, werte, str(f))
    hinweis(request, f"„{e.titel}“ ist gespeichert.{_auch_bezahlt(bezahlt)}")
    if weiter:
        try:
            naechste = next((i for i in _offene(request, _noetig(request)) if i != nr), None)
        except DienstFehler:
            naechste = None
        return _zu(f"/dokumente/{naechste}" if naechste else "/dokumente")
    return _zu("/dokumente" if alt is None else f"/dokumente/{nr}")


def _auch_bezahlt(projekt: str) -> str:
    return f" Die Rechnung in „{projekt}“ ist als bezahlt eingetragen." if projekt else ""


@router.post("/dokumente/{nr:int}/erledigt")
def erledigt(request: Request, nr: int):
    with request.app.state.db.schreiben() as con:
        e = d.eintrag(con, nr)
        d.erledigen(con, nr, heute())
        offen = e and e.frist and not e.erledigt
        projekt = unterlagen.frist_erledigt(con, nr, heute()) if offen else ""
    if projekt:
        hinweis(request, f"Erledigt.{_auch_bezahlt(projekt)}")
        if _htmx(request):  # neu laden, sonst bliebe die zweite Wirkung unbemerkt
            return Response(status_code=204, headers={"HX-Refresh": "true"})
    if _htmx(request):
        return Response(status_code=204, headers={"HX-Trigger": "anstehend"})
    return _zu("/dokumente")


@router.post("/dokumente/{nr:int}/vergessen")
def vergessen(request: Request, nr: int):
    with request.app.state.db.schreiben() as con:
        d.vergessen(con, nr)
    hinweis(request, "Die Zuordnung ist gelöscht. In Paperless hat sich nichts geändert.")
    return _zu("/dokumente")


# --- Regeln --------------------------------------------------------------------------------------


def _regeln(request: Request, status: int = 200, werte: dict | None = None, fehler=None):
    with request.app.state.db.lesen() as con:
        liste = d.regeln(con)
    return _seite(
        request,
        "dokumente/regeln.html",
        status,
        regeln=liste,
        felder=d.FELDER,
        w=werte or {"feld": "absender"},
        fehler=fehler,
    )


@router.get("/dokumente/regeln")
def regeln_seite(request: Request):
    return _regeln(request)


@router.post("/dokumente/regeln")
def regel_anlegen(
    request: Request,
    feld: str = Form(""),
    enthaelt: str = Form(""),
    bereich: str = Form(""),
    thema: str = Form(""),
):
    try:
        with request.app.state.db.schreiben() as con:
            rid = d.regel_speichern(con, feld, enthaelt, bereich, thema)
    except EingabeFehler as f:
        werte = {"feld": feld, "enthaelt": enthaelt[:200], "bereich": bereich, "thema": thema}
        return _regeln(request, 422, werte, str(f))
    hinweis(request, "Regel gespeichert. Sie gilt für neue Post, hier steht, was schon da ist.")
    return _zu(f"/dokumente/regeln/{rid}")


def _regel(request: Request, rid: int) -> d.Regel:
    with request.app.state.db.lesen() as con:
        r = next((r for r in d.regeln(con) if r.id == rid), None)
    if r is None:
        raise HTTPException(404)
    return r


@router.get("/dokumente/regeln/{rid:int}")
def regel_vorschau(request: Request, rid: int):
    """Was die Regel im Bestand träfe. Schon Zugeordnetes bleibt außen vor."""
    r, state = _regel(request, rid), request.app.state
    liste, gesamt, fehler = [], 0, None
    try:
        v = _noetig(request)
        ids = paperless.kennungen(v, state.transport, **r.filter)
        with state.db.lesen() as con:
            bekannt = d.bekannte(con)
        offen = [i for i in ids if i not in bekannt]
        namen, gesamt = _namen(request, v), len(offen)
        liste = paperless.dokumente(v, offen[:VORSCHAU], namen, state.transport, text=False)
    except DienstFehler as f:
        fehler = str(f)
    return _seite(request, "dokumente/regel.html", r=r, liste=liste, gesamt=gesamt, fehler=fehler)


@router.post("/dokumente/regeln/{rid:int}/anwenden")
def regel_anwenden(request: Request, rid: int, nr: list[int] = Form(default=[])):
    r, state = _regel(request, rid), request.app.state
    try:
        v = _noetig(request)
        # Mit derselben Bedingung: Es zählt, was jetzt noch passt
        liste = paperless.dokumente(
            v, nr[:VORSCHAU], _namen(request, v), state.transport, text=False, **r.filter
        )
    except DienstFehler as f:
        hinweis(request, str(f), "fehler")
        return _zu(f"/dokumente/regeln/{rid}")
    with state.db.schreiben() as con:
        anzahl = sum(d.speichern(con, d.neu(r.bereich, x, r.thema), nur_neu=True) for x in liste)
    hinweis(request, f"{_anzahl(anzahl)} unter {d.BEREICHE[r.bereich][0]} eingeordnet.")
    return _zu(f"/dokumente/regeln/{rid}" if len(nr) >= VORSCHAU else "/dokumente/regeln")


@router.post("/dokumente/regeln/{rid:int}/entfernen")
def regel_entfernen(request: Request, rid: int):
    with request.app.state.db.schreiben() as con:
        d.regel_entfernen(con, rid)
    hinweis(request, "Regel gelöscht. Schon Eingeordnetes bleibt, wo es ist.")
    return _zu("/dokumente/regeln")


# --- Steuermappe ---------------------------------------------------------------------------------


@router.get("/dokumente/steuer")
def steuer(request: Request, jahr: int | None = Query(None, ge=1990, le=2100)):
    jahr = jahr or d.steuerjahr(heute())
    with request.app.state.db.lesen() as con:
        mit_projekten = "projekte" in einstellungen.aktive_bereiche(con, request.app.state.bereiche)
        ctx = {
            "lohn": projekte.steuer(con, jahr, heute()).lohn if mit_projekten else 0,
            "themen_liste": d.steuer(con, jahr),
            "erwartet": d.erwartet(con, jahr),
            "jahre": sorted({jahr, *d.steuerjahre(con, heute())}, reverse=True),
        }
    return _seite(request, "dokumente/steuer.html", jahr=jahr, **ctx)


@router.post("/dokumente/steuer/{jahr:int}/abhaken")
def abhaken(
    request: Request,
    jahr: int,
    thema: str = Form(""),
    absender: str = Form(""),
    zurueck: str = Form(""),
):
    with request.app.state.db.schreiben() as con:
        d.abhaken(con, jahr, thema, absender, not zurueck)
    return _zu(f"/dokumente/steuer?jahr={jahr}#fehlt")


@router.get("/dokumente/steuer/{jahr:int}/mappe.zip")
def mappe(request: Request, jahr: int):
    state = request.app.state
    with state.db.lesen() as con:
        themen, lohn = d.steuer(con, jahr), []
        if "projekte" in einstellungen.aktive_bereiche(con, state.bereiche):
            lohn = steuermappe.lohntabelle(con, jahr, heute())
    try:
        if not themen and not lohn:
            raise steuermappe.MappeFehler("Für dieses Jahr liegt noch nichts in der Mappe.")
        v = _noetig(request) if themen else None  # die Lohntabelle allein braucht Paperless nicht
        datei, groesse = steuermappe.packen(
            themen,
            lambda nr: paperless.datei(v, nr, state.transport),
            state.settings.data_dir,
            lohn,
        )
    except (DienstFehler, steuermappe.MappeFehler) as f:
        hinweis(request, str(f), "fehler")
        return _zu(f"/dokumente/steuer?jahr={jahr}")
    return StreamingResponse(
        steuermappe.stueckweise(datei),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="Steuermappe-{jahr}.zip"',
            "Content-Length": str(groesse),
            "Cache-Control": "no-store",
        },
    )


# --- Hochladen -----------------------------------------------------------------------------------

_ARTEN = (
    (b"%PDF-", "application/pdf", ".pdf"),
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
)


def _datei_pruefen(name: str, inhalt: bytes) -> tuple[str, str, bytes]:
    """Name, Art und Inhalt. Die Art sagt der Inhalt, nicht der Name."""
    anfang = inhalt[:1024]
    name = re.sub(r"[^\w .()-]", "_", PurePath(name.replace("\\", "/")).name)[:120] or "Datei"
    if not inhalt:
        raise EingabeFehler(f"„{name}“ ist leer.")
    if len(inhalt) > DATEI_MAX:
        raise EingabeFehler(f"„{name}“ ist größer als {DATEI_MAX // 1024**2} MB.")
    for kopf, art, endung in _ARTEN:
        # Vor dem Kopf eines PDF dürfen ein paar Zeichen stehen
        if anfang.startswith(kopf) or (endung == ".pdf" and kopf in anfang):
            stamm = name.rsplit(".", 1)[0].strip(" .") or "Datei"
            return f"{stamm}{endung}", art, inhalt
    raise EingabeFehler(f"„{name}“ ist kein PDF, JPG oder PNG.")


def _hochladen(request: Request, status: int = 200, titel: str = "", fehler=None, **ctx):
    ctx.setdefault("auftraege", [])
    ctx["ohne_verbindung"] = _verbindung(request) is None
    return _seite(request, "dokumente/hochladen.html", status, titel=titel, fehler=fehler, **ctx)


def _auftraege(request: Request, kennungen: list[str], runde: int) -> dict:
    """Wie weit Paperless mit dem Einlesen ist."""
    v, liste = _verbindung(request), []
    for k in [k for k in kennungen if _AUFTRAG.fullmatch(k)][:DATEIEN_MAX]:
        stand, nr = "unbekannt", None
        if v:
            try:
                stand, nr = paperless.auftrag(v, k, request.app.state.transport)
            except (DienstFehler, ValueError):
                v = None  # nicht für jede Datei neu warten
        liste.append({"kennung": k, "stand": stand, "nr": nr})
    laeuft = any(a["stand"] == "laeuft" for a in liste)
    if any(a["stand"] == "fertig" for a in liste) and not laeuft:
        request.app.state.speicher.leeren()  # damit es gleich unter „Neu“ steht
    abfrage = urlencode({"auftrag": [a["kennung"] for a in liste], "runde": runde + 1}, True)
    return {
        "auftraege": liste,
        "nachsehen": f"/teile/dokumente/hochgeladen?{abfrage}" if laeuft and runde < 60 else "",
    }


@router.get("/dokumente/hochladen")
def hochladen_seite(request: Request, auftrag: list[str] = Query(default=[])):
    return _hochladen(request, **(_auftraege(request, auftrag, 0) if auftrag else {}))


@router.get("/teile/dokumente/hochgeladen")
def hochgeladen_teil(
    request: Request, auftrag: list[str] = Query(default=[]), runde: int = Query(0, ge=0)
):
    ctx = _auftraege(request, auftrag, runde)
    return _seite(request, "teile/dokumente_hochgeladen.html", **ctx)


@router.post("/dokumente/hochladen")
async def hochladen(request: Request):
    # Vor dem Einlesen prüfen, sonst läuft die Platte voll
    laenge = request.headers.get("content-length", "")
    if not laenge.isdecimal() or int(laenge) > ANFRAGE_MAX:
        zu_gross = f"Zusammen höchstens {ANFRAGE_MAX // 1024**2} MB auf einmal."
        return await run_in_threadpool(_hochladen, request, 413, "", zu_gross)
    async with request.form(max_files=DATEIEN_MAX + 1, max_fields=5) as form:
        titel = " ".join(str(form.get("titel") or "").split())[:128]
        roh = [f for f in form.getlist("datei") if not isinstance(f, str) and f.filename]
        dateien = [(f.filename, await f.read()) for f in roh]

    def senden():
        gesendet: list[str] = []
        try:
            if not dateien:
                raise EingabeFehler("Bitte ein Foto oder ein PDF auswählen.")
            if len(dateien) > DATEIEN_MAX:
                raise EingabeFehler(f"Höchstens {DATEIEN_MAX} Dateien auf einmal.")
            v = _noetig(request)
            for name, art, inhalt in [_datei_pruefen(*x) for x in dateien]:
                eigener = titel if len(dateien) == 1 else ""
                k = paperless.hochladen(v, name, art, inhalt, eigener, request.app.state.transport)
                gesendet.append(k)
        except (EingabeFehler, DienstFehler) as f:
            text = str(f)
            if gesendet:
                text += f" Angekommen sind {len(gesendet)} von {len(dateien)}."
            return _hochladen(request, 422, titel, text, **_auftraege(request, gesendet, 0))
        return _zu("/dokumente/hochladen?" + urlencode({"auftrag": gesendet}, True))

    return await run_in_threadpool(senden)
