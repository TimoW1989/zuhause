"""Haushalt: Aufgaben und Bereiche, Geräte und Autos, Einkaufsliste, Nachricht am Morgen."""

from __future__ import annotations

from contextlib import suppress
from datetime import datetime, timedelta
from urllib.parse import quote, urljoin

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from app import dokumente, einstellungen, morgen, personen, suche, woche
from app import haushalt as h
from app.config import TZ
from app.dienste import homeassistant
from app.dienste.abruf import DienstFehler
from app.einstellungen import EingabeFehler
from app.personen import Person
from app.routes.start import WOCHENTAGE, termine_holen
from app.web import angemeldet, heute, hinweis, render, sicheres_ziel

ARTIKEL_MAX = 100
ARTIKEL_KACHEL = 6
ZULETZT = 12
WOCHE = "/haushalt/woche"
SEITE_WARTET_S = 1.0  # danach steht die Seite schon da, und die Listen laden nach
SUCHE_WARTET_S = 2.0  # so lange wartet die Suche höchstens auf die Einkaufslisten
# Tage → Beschriftung, wenn es heute fällig ist, und wenn es erst noch kommt
SPAETER = {
    1: ("Morgen", "Einen Tag später"),
    3: ("In 3 Tagen", "3 Tage später"),
    7: ("In einer Woche", "Eine Woche später"),
    30: ("In 30 Tagen", "30 Tage später"),
}


def _eingeschaltet(request: Request) -> None:
    state = request.app.state
    with state.db.lesen() as con:
        if "haushalt" not in einstellungen.aktive_bereiche(con, state.bereiche):
            raise HTTPException(404)


async def eingaben(request: Request) -> dict[str, str]:
    form = await request.form()
    return {k: w[:5000] for k, w in form.items() if isinstance(w, str)}


router = APIRouter(dependencies=[Depends(angemeldet), Depends(_eingeschaltet)])


def _datum() -> dict:
    tag = heute()
    return {
        "heute": tag,
        "wann": lambda t: h.wann(t, tag),
        "datum": lambda t: h.datum(t, tag),
        "zustand": h.zustand,
    }


def _seite(request: Request, vorlage: str, status: int = 200, **ctx):
    ctx |= _datum()
    return render(request, f"haushalt/{vorlage}.html", status, pfad="/haushalt", **ctx)


def _zu(ziel: str) -> RedirectResponse:
    return RedirectResponse(ziel, status_code=303)


def _htmx(request: Request) -> bool:
    return "hx-request" in request.headers


def _aufgabe(con, aid: int) -> h.Aufgabe:
    a = h.aufgabe(con, aid)
    if a is None:
        raise HTTPException(404, "Diese Aufgabe gibt es nicht mehr")
    return a


def _bereich(con, bid: int) -> h.Bereich:
    b = h.bereich(con, bid)
    if b is None:
        raise HTTPException(404, "Diesen Bereich gibt es nicht mehr")
    return b


def _geraet(con, gid: int) -> h.Geraet:
    g = h.geraet(con, gid)
    if g is None:
        raise HTTPException(404, "Dieses Gerät gibt es nicht mehr")
    return g


# --- Übersicht ---------------------------------------------------------------------------------


def _gruppen(con, pid: int) -> dict:
    """Nach Termin. Mit einer Grenze für den Tag steht unter „Heute“ nur die Auswahl."""
    tag = heute()
    zeilen = h.zeilen(con, datetime.now(TZ))
    woche, warten = tag + timedelta(days=6), h.kann_warten(con, pid, tag)
    jetzt = [z for z in zeilen if z.faellig <= tag]
    ruhe = h.pause(con)
    return {
        "gruppen": [
            ("Heute", [z for z in jetzt if z.eintrag or z.a.id not in warten]),
            ("In den nächsten 7 Tagen", [z for z in zeilen if tag < z.faellig <= woche]),
            ("Später", [z for z in zeilen if z.faellig > woche]),
        ],
        "warten": [z for z in jetzt if not z.eintrag and z.a.id in warten],
        "spaeter": SPAETER,
        "liegen": len(h.liegen_geblieben(con, tag)),
        "verteilen_ab": h.VERTEILEN_AB,
        "pause": ruhe if ruhe and ruhe >= tag else None,
    }


def _bereich_inhalt(con, b: h.Bereich) -> dict:
    tag = heute()
    return {
        "b": b,
        "zeilen": h.bereich_zeilen(con, b.id or None, datetime.now(TZ)),
        "ruht": b.ruht(tag),
        "spaeter": SPAETER,
    }


def _ohne_bereich() -> h.Bereich:
    return h.Bereich(0, "Ohne Bereich", "mehr", 0)


@router.get("/haushalt")
def uebersicht(request: Request, ansicht: str = "", ich: Person = Depends(angemeldet)):
    """Die zuletzt gewählte Ansicht bleibt je Person."""
    schluessel, db = f"haushalt_ansicht_{ich.id}", request.app.state.db
    if ansicht in ("termin", "bereiche"):
        with db.schreiben() as con:
            einstellungen.setzen(con, schluessel, ansicht)
    with db.lesen() as con:
        if not h.aufgaben(con) and not h.bereiche(con):
            return _vorschlaege(request, con, anfang=True)
        ansicht = einstellungen.lesen(con, schluessel, "termin")
        ruhe, tag = h.pause(con), heute()
        ctx = {
            "ansicht": ansicht,
            "budget": h.budget(con, ich.id),
            "budgets": tuple(h.BUDGETS.items()),
            "pause": ruhe if ruhe and ruhe >= tag else None,
        }
        if ansicht == "bereiche":
            ctx |= {
                "staende": h.staende(con, tag),
                "ueblich": _ueblich(con),
                "symbole_ueblich": h.UEBLICH,
                "einsortierbar": len(h.einsortierbar(con)),
            }
        else:
            ctx |= _gruppen(con, ich.id)
        return _seite(request, "aufgaben", reiter="aufgaben", **ctx)


def _ueblich(con) -> list[str]:
    da = {b.name.casefold() for b in h.bereiche(con)}
    return [n for n in h.UEBLICH if n.casefold() not in da]


def _erledigt_antwort(request: Request, ziel: str, pid: int, bereich: str = ""):
    """Mit htmx die neue Liste, dazu das Zeichen für „Steht an“ auf der Startseite."""
    if not _htmx(request):
        return _zu(ziel)
    with request.app.state.db.lesen() as con:
        if ziel == WOCHE:
            inhalt = _woche_inhalt(request, con, woche.montag(heute()))
            antwort = render(request, "teile/haushalt_woche.html", **_datum(), **inhalt)
        elif bereich.isdecimal() and (
            b := h.bereich(con, int(bereich)) if int(bereich) else _ohne_bereich()
        ):
            inhalt = _bereich_inhalt(con, b)
            antwort = render(request, "teile/haushalt_bereich.html", **_datum(), **inhalt)
        else:
            inhalt = _gruppen(con, pid)
            antwort = render(request, "teile/haushalt_aufgaben.html", **_datum(), **inhalt)
    antwort.headers["HX-Trigger"] = "anstehend"
    return antwort


def _fertig(request: Request, w: dict, ich: Person):
    ziel = sicheres_ziel(w.get("zurueck") or "/haushalt")
    return _erledigt_antwort(request, ziel, ich.id, w.get("bereich", "")[:9])


@router.post("/haushalt/aufgaben/{aid}/erledigt")
def erledigt(
    request: Request,
    aid: int,
    faellig: str = "",
    ich: Person = Depends(angemeldet),
    w: dict = Depends(eingaben),
):
    """`faellig` ist der Termin, den die Person sieht. Ist er schon weiter, war jemand schneller."""
    with request.app.state.db.schreiben() as con:
        a = _aufgabe(con, aid)
        if a.offen and faellig in ("", a.faellig.isoformat() if a.faellig else "ohne"):
            h.erledigen(con, a, ich.id, heute(), datetime.now(TZ))
    return _fertig(request, w, ich)


@router.post("/haushalt/aufgaben/{aid}/spaeter")
def spaeter(
    request: Request,
    aid: int,
    faellig: str = "",
    ich: Person = Depends(angemeldet),
    w: dict = Depends(eingaben),
):
    """Um einige Tage verschieben oder, mit `tage=aus`, dieses eine Mal überspringen."""
    tage = w.get("tage", "")
    if tage != "aus" and tage not in {str(t) for t in SPAETER}:
        raise HTTPException(422)
    with request.app.state.db.schreiben() as con:
        a = _aufgabe(con, aid)
        if a.faellig and faellig in ("", a.faellig.isoformat()):
            if tage == "aus":
                h.ueberspringen(con, a, ich.id, datetime.now(TZ))
            else:
                h.verschieben(con, a, int(tage), heute())
    return _fertig(request, w, ich)


@router.post("/haushalt/aufgaben/{aid}/punkt")
def punkt(request: Request, aid: int, w: dict = Depends(eingaben)):
    """Einen Unterpunkt der Checkliste abhaken oder den Haken wegnehmen."""
    nr = w.get("nr", "")
    if not nr.isdecimal() or len(nr) > 3:
        raise HTTPException(422)
    with request.app.state.db.schreiben() as con:
        h.punkt_setzen(con, _aufgabe(con, aid), int(nr))
    return _zu(f"/haushalt/aufgaben/{aid}#checkliste")


@router.post("/haushalt/verteilen")
def verteilen(request: Request, w: dict = Depends(eingaben)):
    with request.app.state.db.schreiben() as con:
        anzahl = h.verteilen(con, heute())
    if anzahl:
        hinweis(request, f"{anzahl} Aufgaben auf die nächsten sieben Tage verteilt.")
    return _zu(sicheres_ziel(w.get("zurueck") or "/haushalt"))


@router.post("/haushalt/verlauf/{vid}/zurueck")
def zurueck(
    request: Request, vid: int, ich: Person = Depends(angemeldet), w: dict = Depends(eingaben)
):
    with request.app.state.db.schreiben() as con:
        h.zuruecknehmen(con, vid)
    return _fertig(request, w, ich)


@router.get("/haushalt/verlauf")
def verlauf(request: Request):
    with request.app.state.db.lesen() as con:
        return _seite(request, "verlauf", reiter="aufgaben", eintraege=h.verlauf(con))


@router.post("/haushalt/budget")
def budget(request: Request, ich: Person = Depends(angemeldet), w: dict = Depends(eingaben)):
    """Jede Person stellt nur ihre eigene Menge ein."""
    try:
        with request.app.state.db.schreiben() as con:
            h.budget_setzen(con, ich.id, w.get("budget", ""))
    except EingabeFehler:
        raise HTTPException(422) from None
    hinweis(request, "Gespeichert.")
    return _zu("/haushalt")


@router.post("/haushalt/pause")
def pause(request: Request, w: dict = Depends(eingaben)):
    """Der ganze Haushalt ruht bis zu einem Tag, mit `ende` ist die Pause vorbei."""
    tag = heute()
    try:
        with request.app.state.db.schreiben() as con:
            if "ende" in w:
                h.pause_beenden(con, tag)
                text = "Die Pause ist vorbei. Liegengebliebenes ist auf sieben Tage verteilt."
            else:
                bis = h.pause_setzen(con, w.get("bis", ""), tag)
                text = f"Pause bis {h.datum(bis, tag)}. Danach verteilt sich alles auf eine Woche."
    except EingabeFehler as f:
        hinweis(request, str(f), "fehler")
        return _zu("/haushalt")
    hinweis(request, text)
    return _zu("/haushalt")


# --- Wochenrückblick ---------------------------------------------------------------------------


def _woche_inhalt(request: Request, con, von, warten: bool = False) -> dict:
    """Wartet nur mit `warten` auf Home Assistant, sonst lädt „Was kommt“ die Termine nach."""
    jetzt = datetime.now(TZ)
    tag = jetzt.date()
    diese, state, stoerung = woche.montag(tag), request.app.state, ""
    ctx = {
        "von": von,
        "diese": diese,
        "wochentage": WOCHENTAGE,
        "spaeter": SPAETER,
        "verteilen_ab": h.VERTEILEN_AB,
    }
    if von <= diese:
        gruppen = woche.geschafft(con, von)
        ctx |= {"geschafft": gruppen, "anzahl": woche.anzahl(gruppen)}
    if von < diese:
        return ctx
    try:
        termine, muell = termine_holen(state, tag, woche.TAGE, warten)
    except DienstFehler as f:
        termine, muell, stoerung = [], "", str(f)
    aktive = einstellungen.aktive_bereiche(con, state.bereiche)
    liste = woche.kommt(con, aktive, jetzt, termine or [], muell)
    naechste, sonntag = diese + woche.WOCHE, diese + timedelta(days=6)
    abschnitte = [
        ("Heute noch" if tag == sonntag else "Noch diese Woche", tag, sonntag),
        ("Nächste Woche", naechste, naechste + timedelta(days=6)),
    ]
    offen = woche.liegen(con, jetzt) if von == diese else []
    ruhe = h.pause(con)
    return ctx | {
        "liegen": offen,
        "liegen_anzahl": sum(not z.eintrag for z in offen),
        "pause": ruhe if ruhe and ruhe >= tag else None,
        "kommt": [
            (name, tage)
            for name, ab, bis in abschnitte
            if ab >= von or von == diese
            if (tage := woche.nach_tagen(liste, ab, bis))
        ],
        "laedt": termine is None,
        "stoerung": stoerung,
    }


@router.get("/haushalt/woche")
def wochenrueckblick(request: Request, ab: str = ""):
    tag = heute()
    with request.app.state.db.lesen() as con:
        von = woche.waehlen(con, ab, tag)
        inhalt = _woche_inhalt(request, con, von)
        zurueck = von - woche.WOCHE if von > woche.erste(con, tag) else None
    namen = {-7: "Letzte Woche", 0: "Diese Woche", 7: "Nächste Woche"}
    vor = von + woche.WOCHE if von <= inhalt["diese"] else None
    return _seite(
        request,
        "woche",
        reiter="aufgaben",
        name=namen.get((von - inhalt["diese"]).days, f"Woche vom {h.datum(von, tag)}"),
        bis=von + timedelta(days=6),
        zurueck=zurueck,
        vor=vor,
        **inhalt,
    )


@router.get("/teile/haushalt/woche")
def wochenrueckblick_teil(request: Request, ab: str = ""):
    # Erst die Termine holen, damit dabei keine Verbindung zur Datenbank offen bleibt
    with suppress(DienstFehler):
        termine_holen(request.app.state, heute(), woche.TAGE)
    with request.app.state.db.lesen() as con:
        von = woche.waehlen(con, ab, heute())
        inhalt = _woche_inhalt(request, con, von, warten=True)
    return render(request, "teile/haushalt_woche.html", **_datum(), **inhalt)


# --- Bereiche ----------------------------------------------------------------------------------


def _bereich_seite(request, con, b: h.Bereich, fehler=None, werte=None, fuellen=None):
    """`fehler` gehört zum Ändern, `fuellen` sind Eingaben und Fehler beim Eintragen."""
    leute = personen.alle(con)
    return _seite(
        request,
        "bereich",
        422 if fehler or (fuellen and fuellen.get("f")) else 200,
        reiter="aufgaben",
        fehler=fehler,
        werte=werte or {"name": b.name, "symbol": b.symbol},
        fuellen=fuellen or {},
        vorschlaege=h.bereich_vorschlaege(con, b) if b.id else [],
        takte=[(k, t[2]) for k, t in h.TAKTE.items()],
        symbole=h.SYMBOLE,
        leute=leute,
        einsortierbar=0 if b.id else len(h.einsortierbar(con)),
        **_bereich_inhalt(con, b),
    )


@router.post("/haushalt/bereiche")
def bereich_anlegen(request: Request, w: dict = Depends(eingaben)):
    """Ein üblicher Bereich zum Antippen oder ein eigener Name."""
    try:
        with request.app.state.db.schreiben() as con:
            bid = h.bereich_anlegen(con, w.get("ueblich") or w.get("name", ""))
    except EingabeFehler as f:
        hinweis(request, str(f), "fehler")
        return _zu("/haushalt?ansicht=bereiche")
    return _zu(f"/haushalt/bereiche/{bid}")


@router.post("/haushalt/einsortieren")
def einsortieren(request: Request):
    with request.app.state.db.schreiben() as con:
        anzahl = h.einsortieren(con)
    if anzahl:
        hinweis(
            request, "1 Aufgabe einsortiert." if anzahl == 1 else f"{anzahl} Aufgaben einsortiert."
        )
    return _zu("/haushalt?ansicht=bereiche")


@router.get("/haushalt/bereiche/{bid}")
def bereich(request: Request, bid: int):
    with request.app.state.db.lesen() as con:
        return _bereich_seite(request, con, _bereich(con, bid) if bid else _ohne_bereich())


@router.post("/haushalt/bereiche/{bid}")
def bereich_aendern(request: Request, bid: int, w: dict = Depends(eingaben)):
    db = request.app.state.db
    try:
        with db.schreiben() as con:
            h.bereich_aendern(con, _bereich(con, bid), w.get("name", ""), w.get("symbol", ""))
    except EingabeFehler as f:
        with db.lesen() as con:
            return _bereich_seite(request, con, _bereich(con, bid), str(f), w)
    hinweis(request, "Gespeichert.")
    return _zu(f"/haushalt/bereiche/{bid}")


@router.post("/haushalt/bereiche/{bid}/fuellen")
def bereich_fuellen(request: Request, bid: int, w: dict = Depends(eingaben)):
    db = request.app.state.db
    try:
        with db.schreiben() as con:
            anzahl = h.fuellen(con, _bereich(con, bid), w, heute())
    except EingabeFehler as f:
        with db.lesen() as con:
            return _bereich_seite(request, con, _bereich(con, bid), fuellen={**w, "f": str(f)})
    hinweis(request, "1 Aufgabe angelegt." if anzahl == 1 else f"{anzahl} Aufgaben angelegt.")
    return _zu(f"/haushalt/bereiche/{bid}")


@router.get("/teile/haushalt/bereiche/{bid}")
def bereich_blatt(request: Request, bid: int):
    """Der Raum als Blatt von unten, auf Handy und iPad."""
    with request.app.state.db.lesen() as con:
        b = _bereich(con, bid) if bid else _ohne_bereich()
        takte = [(k, t[2]) for k, t in h.TAKTE.items()]
        inhalt = _bereich_inhalt(con, b)
        return render(request, "teile/haushalt_blatt.html", takte=takte, **_datum(), **inhalt)


@router.post("/haushalt/bereiche/{bid}/dazu")
def bereich_dazu(request: Request, bid: int, w: dict = Depends(eingaben)):
    """Eine Aufgabe aus dem Blatt, zurück kommt die Liste."""
    fehler, daten = "", {k: w.get(k, "") for k in ("aufgaben", "takt")}
    try:
        with request.app.state.db.schreiben() as con:
            h.fuellen(con, _bereich(con, bid), daten, heute())
    except EingabeFehler as f:
        fehler = str(f)
    if not _htmx(request):
        if fehler:
            hinweis(request, fehler, "fehler")
        return _zu(f"/haushalt/bereiche/{bid}")
    with request.app.state.db.lesen() as con:
        inhalt = _bereich_inhalt(con, _bereich(con, bid))
        return render(
            request, "teile/haushalt_bereich.html", fehler_dazu=fehler, **_datum(), **inhalt
        )


@router.post("/haushalt/bereiche/{bid}/stelle")
def bereich_stelle(request: Request, bid: int, w: dict = Depends(eingaben)):
    with request.app.state.db.schreiben() as con:
        h.bereich_schieben(con, _bereich(con, bid), w.get("richtung") == "vor")
    return _zu("/haushalt?ansicht=bereiche")


@router.post("/haushalt/bereiche/{bid}/pause")
def bereich_pause(request: Request, bid: int, w: dict = Depends(eingaben)):
    tag = heute()
    try:
        with request.app.state.db.schreiben() as con:
            b = _bereich(con, bid)
            if "ende" in w:
                h.bereich_fortsetzen(con, b, tag)
            else:
                h.bereich_pause(con, b, w.get("bis", ""), tag)
    except EingabeFehler as f:
        hinweis(request, str(f), "fehler")
        return _zu(f"/haushalt/bereiche/{bid}")
    hinweis(request, f"„{b.name}“ läuft weiter." if "ende" in w else f"„{b.name}“ macht Pause.")
    return _zu(sicheres_ziel(w.get("zurueck") or f"/haushalt/bereiche/{bid}"))


@router.post("/haushalt/bereiche/{bid}/entfernen")
def bereich_entfernen(request: Request, bid: int):
    with request.app.state.db.schreiben() as con:
        b = _bereich(con, bid)
        h.bereich_entfernen(con, bid)
    hinweis(request, f"Der Bereich „{b.name}“ ist gelöscht. Seine Aufgaben sind noch da.")
    return _zu("/haushalt?ansicht=bereiche")


# --- Vorschläge --------------------------------------------------------------------------------


def _vorschlaege(request, con, auto=None, anfang=False, werte=None, fehler=None):
    gruppen: dict[str, list[h.Vorschlag]] = {}
    for v in h.vorschlaege(con, auto):
        if not (anfang and v.spaeter):  # die erste Auswahl bleibt kurz
            gruppen.setdefault(v.gruppe, []).append(v)
    if werte is None:
        alle = [v for g in gruppen.values() for v in g]
        werte = {f"v-{v.kennung}": "1" for v in alle if v.vorgabe and anfang}
    return _seite(
        request,
        "vorschlaege",
        422 if fehler else 200,
        reiter="aufgaben",
        gruppen=gruppen,
        werte=werte,
        fehler=fehler,
        anfang=anfang,
        auto=h.geraet(con, auto) if auto else None,
        mehrere=len(personen.alle(con)) > 1,
    )


def _auto(con, geraet: int) -> int | None:
    if geraet and _geraet(con, geraet).art != "auto":
        raise HTTPException(404)
    return geraet or None


@router.get("/haushalt/vorschlaege")
def vorschlaege(request: Request, geraet: int = 0):
    with request.app.state.db.lesen() as con:
        return _vorschlaege(request, con, _auto(con, geraet))


@router.post("/haushalt/vorschlaege")
def uebernehmen(request: Request, geraet: int = 0, w: dict = Depends(eingaben)):
    db = request.app.state.db
    try:
        with db.schreiben() as con:
            auto = _auto(con, geraet)
            anzahl = h.vorschlaege_uebernehmen(con, w, heute(), auto)
    except EingabeFehler as f:
        with db.lesen() as con:
            anfang = not h.aufgaben(con)
            return _vorschlaege(request, con, geraet or None, anfang, w, str(f))
    hinweis(request, "1 Aufgabe angelegt." if anzahl == 1 else f"{anzahl} Aufgaben angelegt.")
    return _zu(f"/haushalt/geraete/{geraet}" if geraet else "/haushalt")


# --- Eine Aufgabe ------------------------------------------------------------------------------


def _wer(a: h.Aufgabe) -> str:
    return f"{a.zustaendig}-{a.person_id}" if a.wer else "egal"


def _aufgabe_seite(request, con, a: h.Aufgabe | None, werte=None, fehler=None, eintragen=None):
    if werte is None and a:
        werte = {
            "name": a.name,
            "bereich": str(a.bereich_id or ""),
            "faellig": a.faellig.isoformat() if a.faellig else "",
            "anzahl": a.anzahl or 1,
            "einheit": "" if a.wochentage else a.einheit,
            "zustaendig": a.zustaendig if a.zustaendig == "beide" else _wer(a),
            "monat_von": a.monate.split("-")[0],
            "monat_bis": a.monate.split("-")[-1],
            "punkte": a.punkte,
            "aufwand": str(a.aufwand),
            **{f"wt-{t}": "1" for t in a.wochentage},
            "zaehlt": "termin" if a.ab_termin else "erledigen",
            "vorlauf": str(a.vorlauf),
            "geraet": str(a.geraet_id or ""),
            "notiz": a.notiz,
        }
    return _seite(
        request,
        "aufgabe",
        422 if fehler or eintragen else 200,
        reiter="aufgaben",
        a=a,
        werte=werte,
        fehler=fehler,
        eintragen=eintragen,
        bereiche=[("", "ohne Bereich"), *((b.id, b.name) for b in h.bereiche(con))],
        wochentage=tuple(enumerate(h.WOCHENTAGE)),
        gewaehlte_tage=[i for i in range(7) if (werte or {}).get(f"wt-{i}")],
        pause=h.pause(con),
        monate=(("", "ganzes Jahr"), *enumerate(h.MONATE, 1)),
        aufwand=tuple(h.AUFWAND.items()),
        einheiten=h.EINHEITEN,
        vorlauf=tuple(h.VORLAUF.items()),
        spaeter=SPAETER,
        leute=personen.alle(con),
        geraete=[("", "nichts Bestimmtem"), *((g.id, g.name) for g in h.geraete(con))],
        eintraege=h.verlauf(con, a.id, 20) if a else [],
        letzter=h.letzter_eintrag(con, a.id) if a else 0,
    )


@router.get("/haushalt/neu")
def neu(request: Request, geraet: int = 0, bereich: int = 0):
    with request.app.state.db.lesen() as con:
        _geraet(con, geraet) if geraet else None
        werte = {
            "faellig": heute().isoformat(),
            "geraet": str(geraet or ""),
            "bereich": str(bereich or ""),
            "aufwand": "15",
        }
        return _aufgabe_seite(request, con, None, werte)


@router.post("/haushalt/neu")
def anlegen(request: Request, w: dict = Depends(eingaben)):
    return _speichern(request, None, w)


@router.get("/haushalt/aufgaben/{aid}")
def aufgabe(request: Request, aid: int):
    with request.app.state.db.lesen() as con:
        return _aufgabe_seite(request, con, _aufgabe(con, aid))


@router.post("/haushalt/aufgaben/{aid}")
def aendern(request: Request, aid: int, w: dict = Depends(eingaben)):
    return _speichern(request, aid, w)


def _speichern(request: Request, aid: int | None, w: dict):
    db = request.app.state.db
    try:
        with db.schreiben() as con:
            a, dazu = _aufgabe(con, aid) if aid else None, w.get("neuer_bereich", "").strip()
            gewaehlt = {"bereich": str(h.bereich_zu(con, dazu))} if dazu else {}
            h.aufgabe_speichern(con, a, w | gewaehlt)
    except EingabeFehler as f:
        with db.lesen() as con:
            return _aufgabe_seite(request, con, h.aufgabe(con, aid) if aid else None, w, str(f))
    hinweis(request, "Aufgabe gespeichert.")
    gid, bid = w.get("geraet", ""), (w | gewaehlt).get("bereich", "")
    if aid is None and (gid or bid):  # zurück dorthin, wo sie angelegt wurde
        return _zu(f"/haushalt/geraete/{gid}" if gid else f"/haushalt/bereiche/{bid}")
    return _zu("/haushalt")


@router.post("/haushalt/aufgaben/{aid}/eintragen")
def eintragen(request: Request, aid: int, w: dict = Depends(eingaben)):
    """Nachträglich: an einem anderen Tag oder von der anderen Person erledigt."""
    db = request.app.state.db
    try:
        with db.schreiben() as con:
            a = _aufgabe(con, aid)
            tag = h.tag_pruefen(w.get("tag", ""), "Erledigt am")
            if tag > heute():
                raise EingabeFehler("Erledigt am: Das Datum liegt in der Zukunft.")
            wer = w.get("wer", "")
            if wer not in {str(p.id) for p in personen.alle(con)}:
                raise EingabeFehler("Bitte auswählen, wer es gemacht hat.")
            h.erledigen(con, a, int(wer), tag, datetime.now(TZ))
    except EingabeFehler as f:
        with db.lesen() as con:
            return _aufgabe_seite(request, con, _aufgabe(con, aid), eintragen={**w, "f": str(f)})
    hinweis(request, "Eingetragen.")
    return _zu(f"/haushalt/aufgaben/{aid}")


@router.post("/haushalt/aufgaben/{aid}/entfernen")
def entfernen(request: Request, aid: int):
    with request.app.state.db.schreiben() as con:
        a = _aufgabe(con, aid)
        h.aufgabe_entfernen(con, aid)
    hinweis(request, f"„{a.name}“ ist gelöscht.")
    return _zu("/haushalt")


# --- Geräte und Autos --------------------------------------------------------------------------


@router.get("/haushalt/geraete")
def geraete(request: Request):
    with request.app.state.db.lesen() as con:
        naechste: dict[int, h.Aufgabe] = {}
        for a in h.aufgaben(con):
            if a.geraet_id and a.faellig:
                naechste.setdefault(a.geraet_id, a)
        return _seite(
            request, "geraete", reiter="geraete", geraete=h.geraete(con), naechste=naechste
        )


def _geraet_seite(request, con, g: h.Geraet | None, werte=None, fehler=None):
    if werte is None and g:
        werte = {
            **vars(g),
            "kauf": g.kauf.isoformat() if g.kauf else "",
            "garantie": g.garantie.isoformat() if g.garantie else "",
        }
    return _seite(
        request,
        "geraet",
        422 if fehler else 200,
        reiter="geraete",
        g=g,
        werte=werte,
        fehler=fehler,
        aufgaben=[a for a in h.aufgaben(con) if g and a.geraet_id == g.id],
        vorschlaege=len(h.vorschlaege(con, g.id)) if g and g.art == "auto" else 0,
    )


@router.get("/haushalt/geraete/neu")
def geraet_neu(request: Request, art: str = "geraet", dokument: int = 0):
    with request.app.state.db.lesen() as con:
        werte = {"art": art if art in h.GERAETE else "geraet"}
        if aus := dokumente.uebernahme(con, dokument):  # Kaufbeleg: Garantie ab dem Datum
            werte |= {"name": aus["titel"], "kauf": aus["datum"], "link": aus["link"]}
        return _geraet_seite(request, con, None, werte)


@router.get("/haushalt/geraete/{gid}")
def geraet(request: Request, gid: int):
    with request.app.state.db.lesen() as con:
        return _geraet_seite(request, con, _geraet(con, gid))


@router.post("/haushalt/geraete/neu")
def geraet_anlegen(request: Request, w: dict = Depends(eingaben)):
    return _geraet_speichern(request, None, w)


@router.post("/haushalt/geraete/{gid}")
def geraet_aendern(request: Request, gid: int, w: dict = Depends(eingaben)):
    return _geraet_speichern(request, gid, w)


def _geraet_speichern(request: Request, gid: int | None, w: dict):
    db = request.app.state.db
    try:
        with db.schreiben() as con:
            nr = h.geraet_speichern(con, _geraet(con, gid) if gid else None, w)
    except EingabeFehler as f:
        with db.lesen() as con:
            return _geraet_seite(request, con, h.geraet(con, gid) if gid else None, w, str(f))
    hinweis(request, "Gespeichert.")
    if gid is None and w.get("art") == "auto":
        return _zu(f"/haushalt/vorschlaege?geraet={nr}")
    return _zu(f"/haushalt/geraete/{nr}")


@router.post("/haushalt/geraete/{gid}/garantie")
def garantie(request: Request, gid: int, w: dict = Depends(eingaben)):
    """Hakt die Meldung zur ablaufenden Garantie ab oder schaltet sie wieder ein."""
    with request.app.state.db.schreiben() as con:
        _geraet(con, gid)
        h.garantie_gesehen(con, gid, w.get("wieder") != "1")
    if _htmx(request):
        return Response(status_code=204, headers={"HX-Trigger": "anstehend"})
    return _zu(f"/haushalt/geraete/{gid}")


@router.post("/haushalt/geraete/{gid}/entfernen")
def geraet_entfernen(request: Request, gid: int):
    with request.app.state.db.schreiben() as con:
        g = _geraet(con, gid)
        h.geraet_entfernen(con, gid)
    hinweis(request, f"„{g.name}“ ist gelöscht.")
    return _zu("/haushalt/geraete")


# --- Einkaufsliste -----------------------------------------------------------------------------


def _verbindung(request: Request) -> einstellungen.Verbindung | None:
    with request.app.state.db.lesen() as con:
        return einstellungen.verbindung(con, "homeassistant", request.app.state.settings.secret_key)


async def _angekreuzt(request: Request) -> list[str]:
    return [k for k in (await request.form()).getlist("liste") if isinstance(k, str)]


def _listen(request: Request) -> tuple[list[dict], str]:
    """Die ausgewählten Listen und die zuletzt benutzte. Die frühere Einzelauswahl gilt weiter."""
    with request.app.state.db.lesen() as con:
        wert = einstellungen.lesen(con, "haushalt_einkauf") or {}
        zuletzt = einstellungen.lesen(con, "haushalt_einkauf_zuletzt", "")
    return wert.get("listen") or ([wert] if wert.get("kennung") else []), zuletzt


def _stand(
    request: Request, v, kennungen: list[str], zeit: float = 8.0
) -> dict[str, list[homeassistant.Artikel]]:
    """Alle Listen aus einer Abfrage, kurz gemerkt."""
    state = request.app.state
    return state.speicher.holen(
        ("einkauf", v.adresse, *kennungen),
        15,
        lambda: homeassistant.artikel(v, kennungen, state.transport, zeit),
    )


def einkauf_suche(request: Request, text: str) -> list[suche.Treffer]:
    """Die Artikel liegen in Home Assistant. Antwortet es nicht gleich, sucht der Rest ohne sie."""
    v, listen = _verbindung(request), _listen(request)[0]
    if v is None or not listen:
        return []
    try:
        stand = _stand(request, v, [x["kennung"] for x in listen], SUCHE_WARTET_S)
    except DienstFehler:
        return []
    out, klein = [], text.casefold()
    for x in listen:
        alle = stand.get(x["kennung"], [])
        ziel = "/haushalt/einkauf" + (f"?liste={quote(x['kennung'])}" if len(listen) > 1 else "")
        # erst was fehlt, dann das zuletzt Abgehakte, so wie auf der Seite
        for a in [a for a in alle if a.offen] + [a for a in alle if not a.offen][:ZULETZT]:
            if klein in f"{a.name}\n{a.zusatz}".casefold():
                wo = "steht auf der Liste" if a.offen else "zuletzt abgehakt, Liste"
                out.append(suche.Treffer(a.name, f"{wo} {x['name']}", ziel, "Einkauf"))
    return out


def _einkauf(
    request: Request,
    v,
    nur: str = "",
    kurz: int = 0,
    fehler: str = "",
    artikel: str = "",
    nachladen: bool = False,
):
    """Die Listen mit ihrem Stand. Antwortet Home Assistant nicht, steht das statt der Artikel.
    Mit `nachladen` wartet die Seite nur kurz und holt die Artikel danach."""
    (listen, zuletzt), stand, stoerung, rest = _listen(request), None, "", kurz
    kennungen, laedt = [x["kennung"] for x in listen], False
    try:
        stand = _stand(request, v, kennungen, SEITE_WARTET_S if nachladen else 8.0)
    except DienstFehler as f:
        if nachladen and f.zu_spaet:
            request.app.state.speicher.vergessen(("einkauf", v.adresse, *kennungen))
            laedt = True
        else:
            stoerung = str(f)
    gruppen = []
    for x in listen:
        alle = (stand or {}).get(x["kennung"], [])
        offen = [a for a in alle if a.offen]
        sichtbar = offen[:rest] if kurz else offen
        rest -= len(sichtbar)
        gruppen.append(
            x
            | {
                "offen": offen,
                "sichtbar": sichtbar,
                "zuletzt": [a for a in alle if not a.offen][:ZULETZT],
                "fehlt": stand is not None and x["kennung"] not in stand,
            }
        )
    einzeln = next((g for g in gruppen if g["kennung"] == nur or len(gruppen) == 1), None)
    einzeln = None if kurz else einzeln
    return {
        "gruppen": gruppen,
        "einzeln": einzeln,
        "nur": einzeln["kennung"] if einzeln and len(gruppen) > 1 else "",
        "mehrere": len(gruppen) > 1,
        "ziele": sorted(gruppen, key=lambda g: g["kennung"] != zuletzt),
        "weitere": sum(len(g["offen"]) - len(g["sichtbar"]) for g in gruppen),
        "kurz": kurz,
        "fehler": fehler,
        "laedt": laedt,
        "stoerung": "" if stoerung == fehler else stoerung,
        "artikel": artikel,
    }


@router.get("/teile/haushalt")
def kachel(request: Request):
    v = _verbindung(request)
    if v is None or not _listen(request)[0]:
        return Response(media_type="text/html")
    return render(request, "teile/haushalt.html", **_einkauf(request, v, kurz=ARTIKEL_KACHEL))


@router.get("/teile/haushalt/einkauf")
def einkauf_teil(request: Request, liste: str = ""):
    v = _verbindung(request)
    if v is None or not _listen(request)[0]:
        raise HTTPException(404)
    return render(request, "teile/haushalt_einkauf.html", **_einkauf(request, v, liste))


def _einkauf_seite(request: Request, status: int = 200, auswahl: bool = False, **ctx):
    v, gewaehlt, listen, fehler = _verbindung(request), _listen(request)[0], {}, ""
    if v and gewaehlt and not auswahl:
        inhalt = _einkauf(request, v, **ctx)
        return _seite(request, "einkauf", status, reiter="einkauf", verbunden=True, **inhalt)
    if v:
        try:
            listen = homeassistant.listen(v, request.app.state.transport)
        except DienstFehler as f:
            fehler = str(f)
    return _seite(
        request,
        "einkauf",
        status,
        reiter="einkauf",
        verbunden=v is not None,
        auswahl=True,
        listen=listen,
        gewaehlt=[x["kennung"] for x in gewaehlt] or list(listen),
        fehler=ctx.get("fehler") or fehler,
    )


@router.get("/haushalt/einkauf")
def einkauf(request: Request, auswahl: bool = False, liste: str = "", warten: bool = False):
    return _einkauf_seite(request, auswahl=auswahl, nur=liste, nachladen=not warten)


@router.post("/haushalt/einkauf/liste")
def liste_waehlen(request: Request, angekreuzt: list[str] = Depends(_angekreuzt)):
    v = _verbindung(request)
    if v is None:
        return _zu("/haushalt/einkauf")
    try:
        listen = homeassistant.listen(v, request.app.state.transport)
        gewaehlt = [{"kennung": k, "name": n} for k, n in listen.items() if k in angekreuzt]
        if not gewaehlt or set(angekreuzt) - set(listen):
            raise EingabeFehler("Bitte mindestens eine Liste auswählen.")
    except (DienstFehler, EingabeFehler) as f:
        return _einkauf_seite(request, 422, auswahl=True, fehler=str(f))
    with request.app.state.db.schreiben() as con:
        einstellungen.setzen(con, "haushalt_einkauf", {"listen": gewaehlt})
    return _zu("/haushalt/einkauf")


def _einkauf_aendern(request: Request, w: dict, tun, artikel: str | None = None):
    """Führt `tun(v, liste, kennungen)` aus und zeigt den neuen Stand, sonst Fehler und Eingabe.

    Die Liste steht im Formular. Nur beim Hinzufügen darf sie fehlen, dann gilt die zuletzt
    benutzte.
    """
    v, (listen, zuletzt), fehler = _verbindung(request), _listen(request), ""
    if v is None or not listen:
        return _zu("/haushalt/einkauf")
    kennungen = [x["kennung"] for x in listen]
    nur = w.get("nur", "") if w.get("nur") in kennungen else ""
    vorgabe = zuletzt if zuletzt in kennungen else kennungen[0]
    dazu, artikel = artikel is not None, artikel or ""
    liste = w.get("liste") or (vorgabe if dazu or len(kennungen) == 1 else "")
    try:
        if liste not in kennungen:
            raise EingabeFehler("Diese Liste ist hier nicht ausgewählt.")
        tun(v, liste, kennungen)
        if dazu and liste != zuletzt:
            with request.app.state.db.schreiben() as con:
                einstellungen.setzen(con, "haushalt_einkauf_zuletzt", liste)
        artikel = ""
    except (DienstFehler, EingabeFehler) as f:
        fehler = str(f)
    request.app.state.speicher.vergessen(("einkauf", v.adresse, *kennungen))
    if _htmx(request):
        kurz = ARTIKEL_KACHEL if w.get("kurz") == "1" else 0
        inhalt = _einkauf(request, v, nur, kurz, fehler, artikel)
        inhalt |= {"fokus": dazu and not kurz, "auf": w.get("offen") == "1"}
        return render(request, "teile/haushalt_einkauf.html", **inhalt)
    if fehler:
        return _einkauf_seite(request, 422, nur=nur, fehler=fehler, artikel=artikel)
    return _zu("/haushalt/einkauf" + (f"?liste={quote(nur)}" if nur else ""))


@router.post("/haushalt/einkauf")
def artikel_dazu(request: Request, w: dict = Depends(eingaben)):
    name, transport = " ".join(w.get("artikel", "").split()), request.app.state.transport

    def tun(v, liste: str, kennungen: list[str]) -> None:
        if not 0 < len(name) <= ARTIKEL_MAX:
            raise EingabeFehler(f"Bitte einen Artikel mit höchstens {ARTIKEL_MAX} Zeichen nennen.")
        vorhanden = _stand(request, v, kennungen).get(liste, [])
        if any(x.offen and x.name.casefold() == name.casefold() for x in vorhanden):
            raise EingabeFehler(f"„{name}“ steht dort schon auf der Liste.")
        homeassistant.artikel_dazu(v, liste, name, transport=transport)

    return _einkauf_aendern(request, w, tun, name[:ARTIKEL_MAX])


@router.post("/haushalt/einkauf/setzen")
def artikel_setzen(request: Request, w: dict = Depends(eingaben)):
    """Abhaken, mit `offen=1` wieder auf die Liste setzen."""
    kennung, offen = w.get("kennung", ""), w.get("offen") == "1"

    def tun(v, liste: str, kennungen: list[str]) -> None:
        if not kennung:
            raise EingabeFehler("Diesen Artikel gibt es nicht mehr.")
        homeassistant.artikel_setzen(v, liste, kennung, offen, request.app.state.transport)

    return _einkauf_aendern(request, w, tun)


# --- Nachricht am Morgen -----------------------------------------------------------------------


def _nachricht_seite(request: Request, ich: Person, werte=None, fehler=None):
    v, handys, ha_fehler = _verbindung(request), [], ""
    with request.app.state.db.lesen() as con:
        werte = werte or h.nachricht_einstellung(con, ich.id)
        aktive = einstellungen.aktive_bereiche(con, request.app.state.bereiche)
    beispiel, rueckblick = morgen.text(request.app.state, ich.id, heute()), ""
    if v:
        try:
            handys = homeassistant.handys(v, request.app.state.transport)
        except DienstFehler as f:
            ha_fehler = str(f)
    if werte.get("rueckblick"):  # antwortet Home Assistant nicht, wartet die Seite nicht noch mal
        rueckblick = woche.text(request.app.state, ich.id, datetime.now(TZ), warten=not ha_fehler)
    if werte.get("handy") and werte["handy"] not in handys:
        handys.append(werte["handy"])
    return _seite(
        request,
        "nachricht",
        422 if fehler else 200,
        reiter="nachricht",
        verbunden=v is not None,
        handys=handys,
        werte=werte,
        fehler=fehler or ha_fehler,
        beispiel=beispiel,
        mit_lernen="lernen" in aktive,
        mit_essen="essen" in aktive,
        rueckblick=rueckblick,
        rueckblick_uhr=h.RUECKBLICK_UHR,
    )


@router.get("/haushalt/nachricht")
def nachricht(request: Request, ich: Person = Depends(angemeldet)):
    return _nachricht_seite(request, ich)


@router.post("/haushalt/nachricht")
def nachricht_speichern(
    request: Request, ich: Person = Depends(angemeldet), w: dict = Depends(eingaben)
):
    """Jede Person stellt nur ihre eigene Nachricht ein."""
    handy, uhr, v = w.get("handy", ""), w.get("uhr", ""), _verbindung(request)
    werte = {
        "handy": handy,
        "uhr": uhr,
        "lernen": w.get("lernen") == "1",
        "essen": w.get("essen") == "1",
        "morgens": w.get("morgens", "1") == "1",
        "rueckblick": w.get("rueckblick") == "1",
        "rueckblick_uhr": w.get("rueckblick_uhr") or h.RUECKBLICK_UHR,
    }
    schema = "https" if request.app.state.settings.https else request.url.scheme
    ziel = f"{schema}://{request.headers['host']}/"
    try:
        with request.app.state.db.schreiben() as con:
            h.nachricht_speichern(con, ich.id, jetzt=datetime.now(TZ), adresse=ziel, **werte)
        if "probe" in w:
            if not (handy and v):
                raise EingabeFehler("Bitte zuerst ein Handy auswählen.")
            if werte["rueckblick"] and not werte["morgens"]:
                titel, ziel = "Eure Woche", urljoin(ziel, WOCHE)
                text = woche.text(request.app.state, ich.id, datetime.now(TZ))
                wann = f"sonntags um {werte['rueckblick_uhr']}"
            else:
                titel, text = "Heute zu Hause", morgen.text(request.app.state, ich.id, heute())
                wann = f"um {uhr}"
            text = text or f"Die Nachricht kommt ab jetzt {wann} Uhr, wenn etwas ansteht."
            homeassistant.benachrichtigen(v, handy, titel, text, request.app.state.transport, ziel)
    except (EingabeFehler, DienstFehler) as f:
        return _nachricht_seite(request, ich, werte, str(f))
    hinweis(request, "Gespeichert und Probe verschickt." if "probe" in w else "Gespeichert.")
    return _zu("/haushalt/nachricht")
