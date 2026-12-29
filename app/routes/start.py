"""Startseite. Was aus anderen Systemen kommt, lädt nach: Ist eines aus, steht der Rest trotzdem."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from app import anstehend, einstellungen, energie
from app.config import TZ
from app.dienste import homeassistant, immich
from app.dienste.abruf import DienstFehler
from app.web import angemeldet, heute, render

log = logging.getLogger("zuhause")
router = APIRouter(dependencies=[Depends(angemeldet)])

TAGE = 7
WOCHENTAGE = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
MONATE = (
    "Januar",
    "Februar",
    "März",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Dezember",
)


def _verbindung(request: Request, bereich: str) -> einstellungen.Verbindung | None:
    dienst = next(b.dienst for b in einstellungen.BEREICHE if b.kennung == bereich)
    with request.app.state.db.lesen() as con:
        if bereich not in einstellungen.aktive_bereiche(con, request.app.state.bereiche):
            return None
        return einstellungen.verbindung(con, dienst, request.app.state.settings.secret_key)


def _gruss(stunde: int) -> str:
    if 5 <= stunde < 11:
        return "Guten Morgen"
    return "Guten Tag" if 11 <= stunde < 18 else "Guten Abend"


@router.get("/")
def start(request: Request):
    jetzt = datetime.now(TZ)
    with request.app.state.db.lesen() as con:
        aktive = einstellungen.aktive_bereiche(con, request.app.state.bereiche)
        links = einstellungen.links(con)
    return render(
        request,
        "start.html",
        gruss=_gruss(jetzt.hour),
        datum=f"{WOCHENTAGE[jetzt.weekday()]}, {jetzt.day}. {MONATE[jetzt.month - 1]} {jetzt.year}",
        aktive=aktive,
        steht_an=any(k in aktive for k in anstehend.QUELLEN),
        kacheln=[b for b in einstellungen.BEREICHE if b.kachel and b.kennung in aktive],
        bausteine=[b for b in request.app.state.bausteine if b.kennung in aktive],
        links=links,
        pfad="/",
    )


@router.get("/mehr")
def mehr(request: Request):
    return render(request, "mehr.html", pfad="/mehr")


@router.get("/teile/anstehend")
def anstehend_teil(request: Request):
    tag = heute()
    with request.app.state.db.lesen() as con:
        aktive = einstellungen.aktive_bereiche(con, request.app.state.bereiche)
        punkte = anstehend.alle(con, tag, aktive)
    return render(request, "teile/anstehend.html", punkte=punkte, heute=tag)


def muellhinweise(termine, kalender: str, tag) -> list[dict]:
    """Heute abgeholt, morgen abgeholt: das Zweite heißt heute rausstellen."""
    morgen = tag + timedelta(days=1)
    muell = [t for t in termine if t.kalender == kalender]
    return [
        {"titel": f"{t.titel} rausstellen", "text": "wird morgen geholt", "wann": "heute"}
        for t in muell
        if t.tag == morgen
    ] + [
        {"titel": f"{t.titel} wird geholt", "text": "Müllabfuhr", "wann": "heute"}
        for t in muell
        if t.tag == tag
    ]


@router.get("/teile/woche")
def woche(request: Request):
    v, tag = _verbindung(request, "termine"), heute()
    with request.app.state.db.lesen() as con:
        muell = einstellungen.lesen(con, "kalender_muell", "")
        kennungen = sorted({*einstellungen.lesen(con, "kalender", []), muell} - {""})
    termine, fehler = [], None
    if v is None or not kennungen:
        fehler = "Noch kein Kalender ausgewählt."
    else:
        try:
            termine = request.app.state.speicher.holen(
                ("termine", v.adresse, *kennungen, tag),
                600,
                lambda: homeassistant.termine(v, kennungen, tag, TAGE, request.app.state.transport),
            )
        except DienstFehler as e:
            fehler = str(e)
    tage = [tag + timedelta(days=i) for i in range(TAGE)]
    return render(
        request,
        "teile/woche.html",
        tage=[
            {
                "zahl": t.day,
                "name": "heute" if t == tag else WOCHENTAGE[t.weekday()][:2],
                "heute": t == tag,
                "termine": [x for x in termine if x.tag == t],
            }
            for t in tage
        ],
        muell=muellhinweise(termine, muell, tag),
        # am Handy als Liste, Mehrtägiges nur einmal
        liste=[
            {
                "tag": f"{WOCHENTAGE[t.tag.weekday()]}, {t.tag.day}. {MONATE[t.tag.month - 1]}",
                "t": t,
            }
            for t in sorted({(t.kalender, t.titel, t.uhrzeit): t for t in termine[::-1]}.values())
        ],
        fehler=fehler,
    )


@router.get("/teile/energie")
def energie_teil(request: Request):
    v, state = _verbindung(request, "energie"), request.app.state
    with state.db.lesen() as con:
        auswahl = einstellungen.lesen(con, "energie", {})
        aktive = einstellungen.aktive_bereiche(con, state.bereiche)
    werte, fehler = None, None
    if v is None or not auswahl:
        fehler = "Noch keine Sensoren ausgewählt."
    else:
        try:
            werte = state.speicher.holen(
                ("energie", v.adresse, *auswahl.values()),
                20,
                lambda: homeassistant.messwerte(v, auswahl, state.transport),
            )
        except DienstFehler as e:
            fehler = str(e)
    ziele = (b.basis + b.energie for b in state.bausteine if b.energie and b.kennung in aktive)
    return render(
        request,
        "teile/energie.html",
        satz=energie.satz(werte) if werte else "",
        kacheln=energie.kacheln(werte) if werte else [],
        akku=(werte or {}).get("akku"),
        uhr=f"{datetime.now(TZ):%H:%M}",
        ziel=next(ziele, None),
        fehler=fehler,
    )


@router.get("/teile/baustein/{kennung}")
def baustein_teil(request: Request, kennung: str):
    state = request.app.state
    with state.db.lesen() as con:
        aktive = einstellungen.aktive_bereiche(con, state.bereiche)
    b = next((b for b in state.bausteine if b.kennung == kennung and kennung in aktive), None)
    if b is None:
        raise HTTPException(404)
    try:
        stand = b.stand()
    except Exception:
        log.exception("Kennzahlen von %s nicht lesbar", kennung)
        stand = None
    return render(request, "teile/baustein.html", b=b, stand=stand)


def _foto(request: Request, v: einstellungen.Verbindung) -> immich.Foto:
    """Das Foto von heute. Es steht in der Datenbank, damit es auch nach einem Neustart bleibt."""
    db, tag = request.app.state.db, heute()

    def laden() -> immich.Foto:
        with db.lesen() as con:
            alt = einstellungen.lesen(con, "foto")
        if alt and alt["tag"] == tag.isoformat():
            return immich.Foto(**alt)
        neu = immich.foto_des_tages(v, tag, request.app.state.transport)
        with db.schreiben() as con:
            einstellungen.setzen(con, "foto", vars(neu))
        return neu

    return request.app.state.speicher.holen(("foto", v.adresse, tag), 86400, laden)


@router.get("/teile/foto")
def foto_teil(request: Request):
    v, foto, fehler = _verbindung(request, "foto"), None, None
    if v is None:
        fehler = "Noch nicht verbunden."
    else:
        try:
            foto = _foto(request, v)
        except DienstFehler as e:
            fehler = str(e)
    return render(
        request, "teile/foto.html", foto=foto, fehler=fehler, adresse=v.adresse if v else ""
    )


@router.get("/foto/{kennung}")
def foto_bild(request: Request, kennung: str):
    """Reicht nur das Foto des Tages durch; der Schlüssel für Immich bleibt auf dem Server."""
    v = _verbindung(request, "foto")
    try:
        if v is None or _foto(request, v).kennung != kennung:
            raise HTTPException(404)
        inhalt, art = request.app.state.speicher.holen(
            ("bild", v.adresse, kennung),
            86400,
            lambda: immich.bild(v, kennung, request.app.state.transport),
        )
    except DienstFehler:
        raise HTTPException(502, "Das Foto lässt sich gerade nicht laden") from None
    return Response(
        inhalt, media_type=art, headers={"Cache-Control": "private, max-age=86400, immutable"}
    )
