"""Startseite. Was aus anderen Systemen kommt, lädt nach: Ist eines aus, steht der Rest trotzdem."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from app import anstehend, einstellungen, energie, finanzen, hausmeldungen, schutz
from app.config import TZ
from app.dienste import homeassistant, immich
from app.dienste.abruf import DienstFehler
from app.web import aktuelle_person, angemeldet, heute, render

log = logging.getLogger("zuhause")
router = APIRouter(dependencies=[Depends(angemeldet)])

TAGE = 7
# Dorthin bringt man etwas, vor der Tür steht dafür nichts
HINBRINGEN = re.compile(
    r"mobil\b|schadstoff|problemstoff|sondermüll|wertstoffhof|sammelstelle", re.IGNORECASE
)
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


def einzurichten(con, aktive: list[str], schluessel: str) -> dict[str, tuple[str, str]]:
    """Bereich → was noch fehlt und wo es sich einstellen lässt.

    Solange etwas fehlt, steht auf der Startseite statt der Kachel eine Zeile in einer Karte.
    """
    ha, wo = (
        einstellungen.verbindung(con, "homeassistant", schluessel),
        "/einstellungen/verbindungen",
    )
    einkauf = einstellungen.lesen(con, "haushalt_einkauf") or {}
    kalender = einstellungen.lesen(con, "kalender", []) or einstellungen.lesen(
        con, "kalender_muell"
    )
    fehlt = {
        "termine": (not ha or not kalender, "Kalender für Müllabfuhr und Termine", wo),
        "haushalt": (
            ha and not (einkauf.get("listen") or einkauf.get("kennung")),
            "Einkaufslisten auswählen",
            "/haushalt/einkauf",
        ),
        "dokumente": (
            not einstellungen.verbindung(con, "paperless", schluessel),
            "Paperless für neue Post",
            wo,
        ),
        "astro": (not einstellungen.astro(con).ort, "Standort für Astro", "/einstellungen/astro"),
        "energie": (
            not ha or not einstellungen.lesen(con, "energie"),
            "Sensoren für die Energie",
            wo,
        ),
        "foto": (
            not einstellungen.verbindung(con, "immich", schluessel),
            "Immich für das Foto des Tages",
            wo,
        ),
    }
    return {k: (text, ziel) for k, (offen, text, ziel) in fehlt.items() if offen and k in aktive}


def _gruss(stunde: int) -> str:
    if stunde < 5:
        return "Hallo"
    if stunde < 11:
        return "Guten Morgen"
    return "Guten Tag" if stunde < 18 else "Guten Abend"


ERSTE_SCHRITTE = (  # Bereich, ob es dort schon etwas gibt, Text, Ziel
    (
        "haushalt",
        "SELECT 1 FROM haushalt_aufgabe LIMIT 1",
        "Aufgaben im Haushalt aussuchen",
        "/haushalt/vorschlaege",
    ),
    ("essen", "SELECT 1 FROM essen_rezept LIMIT 1", "Das erste Rezept holen", "/essen/holen"),
    (
        "finanzen",
        "SELECT 1 FROM finanz_posten LIMIT 1",
        "Einnahmen und Verträge eintragen",
        "/finanzen/vertraege",
    ),
    (
        "projekte",
        "SELECT 1 FROM projekte_projekt LIMIT 1",
        "Ein Vorhaben am Haus anlegen",
        "/projekte",
    ),
    ("lernen", "SELECT 1 FROM lernen_weg LIMIT 1", "Ein Thema zum Lernen aussuchen", "/lernen"),
)


def erste_schritte(con, aktive: list[str]) -> list[tuple[str, str]]:
    """Leere Bereiche haben keine Kachel. Solange noch gar nichts da ist, steht hier der Anfang."""
    da = [x for x in ERSTE_SCHRITTE if x[0] in aktive]
    if any(con.execute(sql).fetchone() for _, sql, *_ in da):
        return []
    return [(text, ziel) for *_, text, ziel in da]


def budget(con, aktive: list[str]) -> dict | None:
    """Für die Kachel zum Eintragen. Nur wer ein Budget hat und die Finanzen offen lässt."""
    if "finanzen" not in aktive or schutz.nachfrage(con):
        return None
    stand = finanzen.budgetstand(con, heute())
    gesamt = sum(g["budget"] for g in stand)
    if not gesamt:
        return None
    return {"gesamt": gesamt, "rest": gesamt - sum(g["aus"] for g in stand)}


@router.get("/")
def start(request: Request):
    from app import woche as rueckblick  # braucht selbst die Termine von hier

    jetzt, state = datetime.now(TZ), request.app.state
    with request.app.state.db.lesen() as con:
        aktive = einstellungen.aktive_bereiche(con, request.app.state.bereiche)
        links = einstellungen.links(con)
        fehlt = einzurichten(con, aktive, state.settings.secret_key)
        topf = budget(con, aktive)
        anfang = erste_schritte(con, aktive)
        eure_woche = rueckblick.zeile(con, aktive, jetzt)
        haus = hausmeldungen.eingerichtet(con)
        aus = einstellungen.startwahl(con, request.state.person.id)["aus"]
    darf = request.state.person.verwalter
    return render(
        request,
        "start.html",
        gruss=_gruss(jetzt.hour),
        datum=f"{WOCHENTAGE[jetzt.weekday()]}, {jetzt.day}. {MONATE[jetzt.month - 1]} {jetzt.year}",
        aktive=[k for k in aktive if k not in fehlt],
        aus=aus,
        abend=jetzt.hour >= 17,
        # Verbindungen richtet ein, wer verwaltet; alle anderen sehen nur, was sie selbst können
        fehlt=[x for x in fehlt.values() if darf or not x[1].startswith("/einstellungen")],
        haus=haus,
        steht_an=haus
        or any(
            k in aktive
            for k in (*anstehend.QUELLEN, "termine", *(b.kennung for b in state.bausteine))
        ),
        kacheln=[
            b
            for b in einstellungen.BEREICHE
            if b.kachel and b.kennung in aktive and b.kennung not in (*fehlt, *aus)
        ],
        bausteine=[b for b in state.bausteine if b.kennung in aktive and b.kennung not in aus],
        links=links,
        topf=topf,
        anfang=anfang,
        eure_woche=eure_woche,
        gruppen=finanzen.BUDGETGRUPPEN,
        pfad="/",
    )


def muellhinweise(termine, kalender: str, tag, draussen=()) -> list[anstehend.Punkt]:
    """Heute abgeholt, morgen abgeholt: das Zweite heißt heute rausstellen, außer man bringt es
    hin. `draussen` nennt Tage, deren Tonne schon vor der Tür steht."""
    morgen = tag + timedelta(days=1)
    muell = [t for t in termine if t.kalender == kalender]
    out = []
    for abfuhr, wann in ((morgen, "morgen"), (tag, "heute")):
        for t in (t for t in muell if t.tag == abfuhr):
            if HINBRINGEN.search(t.titel):
                titel, text = t.titel, wann
            elif abfuhr in draussen:
                continue
            elif abfuhr == morgen:
                titel, text = f"{t.titel} rausstellen", "wird morgen geholt"
            else:
                titel, text = f"{t.titel} wird geholt", "Müllabfuhr"
            out.append(anstehend.Punkt(tag, titel, text, "", "tonne"))
    return out


def _kalender(request: Request) -> tuple[einstellungen.Verbindung | None, list[str], str]:
    v = _verbindung(request, "termine")
    with request.app.state.db.lesen() as con:
        muell = einstellungen.lesen(con, "kalender_muell", "")
        kennungen = sorted({*einstellungen.lesen(con, "kalender", []), muell} - {""})
    return v, kennungen, muell


def _stand(request: Request, b) -> dict | None:
    def laden() -> dict | None:
        try:
            return b.stand()
        except Exception:
            log.exception("Kennzahlen von %s nicht lesbar", b.kennung)
            return None

    # Kachel und „Zu tun“ brauchen dasselbe zur gleichen Zeit
    return request.app.state.speicher.holen(("stand", b.kennung), 10, laden)


def _von_bausteinen(request: Request, aktive: list[str], tag) -> list[anstehend.Punkt]:
    out = []
    for b in request.app.state.bausteine:
        if b.kennung in aktive and (stand := _stand(request, b)):
            out += [
                anstehend.Punkt(tag, p["titel"], p["text"], b.basis + p["ziel"], b.symbol)
                for p in stand["punkte"]
            ]
    return out


@router.get("/teile/anstehend")
def anstehend_teil(request: Request):
    """Wartet auf nichts: Die Müllabfuhr kommt dazu, sobald die Wochenleiste sie geladen hat."""
    tag, state = heute(), request.app.state
    v, kennungen, muell = _kalender(request)
    termine = v and state.speicher.vorhanden(_schluessel(v, kennungen, tag))
    ich = aktuelle_person(request)
    anstehend.PERSON.set(ich.id if ich else None)
    with state.db.lesen() as con:
        aktive = einstellungen.aktive_bereiche(con, state.bereiche)
        punkte = anstehend.alle(con, tag, aktive)
    lage = hausmeldungen.lage(state, datetime.now(TZ), warten=False)
    punkte = [*muellhinweise(termine or [], muell, tag, lage.draussen), *punkte, *lage.wartung]
    punkte += _von_bausteinen(request, aktive, tag)
    return render(request, "teile/anstehend.html", punkte=punkte, heute=tag)


def termine_holen(
    state, tag, tage: int = TAGE, warten: bool = True
) -> tuple[list[homeassistant.Termin] | None, str]:
    """Termine ab diesem Tag und der Kalender der Müllabfuhr. Ohne Kalender: nichts. Ohne
    `warten` nur, was schon geladen ist, sonst `None`."""
    with state.db.lesen() as con:
        if "termine" not in einstellungen.aktive_bereiche(con, state.bereiche):
            return [], ""
        v = einstellungen.verbindung(con, "homeassistant", state.settings.secret_key)
        muell = einstellungen.lesen(con, "kalender_muell", "")
        kennungen = sorted({*einstellungen.lesen(con, "kalender", []), muell} - {""})
    if v is None or not kennungen:
        return [], muell
    if not warten:
        return state.speicher.vorhanden(_schluessel(v, kennungen, tag, tage)), muell
    return _termine(state, v, kennungen, tag, tage), muell


def _schluessel(v, kennungen: list[str], tag, tage: int = TAGE) -> tuple:
    return ("termine", v.adresse, *kennungen, tag, tage)


def _termine(state, v, kennungen: list[str], tag, tage: int = TAGE) -> list[homeassistant.Termin]:
    return state.speicher.holen(
        _schluessel(v, kennungen, tag, tage),
        600,
        lambda: homeassistant.termine(v, kennungen, tag, tage, state.transport),
    )


@router.get("/teile/woche")
def woche(request: Request):
    (v, kennungen, muell), tag = _kalender(request), heute()
    termine, fehler = [], None
    if v is None or not kennungen:
        fehler = "Noch kein Kalender ausgewählt."
    else:
        try:
            termine = _termine(request.app.state, v, kennungen, tag)
        except DienstFehler as e:
            fehler = str(e)
    tage = [tag + timedelta(days=i) for i in range(TAGE)]
    antwort = render(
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
        fehler=fehler,
    )
    if muellhinweise(termine, muell, tag):
        antwort.headers["HX-Trigger"] = "anstehend"
    return antwort


@router.get("/teile/hausmeldungen")
def hausmeldungen_teil(request: Request):
    """Zeigt nur die Unwetterwarnung. Der Rest erscheint unter „Zu tun“, das danach neu lädt."""
    lage = hausmeldungen.lage(request.app.state, datetime.now(TZ))
    antwort = render(request, "teile/hausmeldungen.html", unwetter=lage.unwetter)
    if lage.draussen or lage.wartung:
        antwort.headers["HX-Trigger"] = "anstehend"
    return antwort


@router.get("/teile/energie")
def energie_teil(request: Request, seite: bool = False):
    """Mit `seite` der Kopf der Energieseite im Baustein, sonst die Kachel der Startseite."""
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
    if seite and (v is None or not auswahl):
        return Response("", media_type="text/html")
    ziele = (b.basis + b.energie for b in state.bausteine if b.energie and b.kennung in aktive)
    return render(
        request,
        "teile/energie_jetzt.html" if seite else "teile/energie.html",
        kurz=energie.kurz(werte) if werte else None,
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
    return render(request, "teile/baustein.html", b=b, stand=_stand(request, b))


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
