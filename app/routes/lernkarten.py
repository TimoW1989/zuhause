"""Karteikarten: abfragen, ändern, zurückstellen, dazu Import und Export für Anki."""

from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from app import ki, lernanki, lernauftrag, lernen, lernkarten
from app.einstellungen import EingabeFehler
from app.routes import lernen as seiten
from app.routes.lernen import Ich, _fertig_neu_laden, _oder_404, _seite, _thema, _zu, aktiv
from app.web import hinweis, render, sicheres_ziel

router = APIRouter(dependencies=[Depends(aktiv)])
STAENDE = {
    "neu": "neu",
    "aufbau": "im Aufbau",
    "sitzt": "sitzt",
    "wackelt": "wackelt",
    "ausgesetzt": "ausgesetzt",
    "markiert": "markiert",
}
LISTE_MAX = 200


def _tag():
    return seiten._jetzt().date()


# --- Abfragen ----------------------------------------------------------------------------------


@router.post("/lernen/karten/neue")
def neue_trotzdem(request: Request, ich: int = Ich):
    """Gilt nur heute."""
    with request.app.state.db.schreiben() as con:
        lernkarten.neue_trotzdem(con, ich, _tag())
    return _zu("/lernen/karten")


@router.get("/lernen/karten")
def karten(request: Request, ich: int = Ich):
    tag = _tag()
    with request.app.state.db.lesen() as con:
        s = lernkarten.heute(con, ich, tag)
        behalten = lernkarten.wahl(con, ich).behalten
        z = s.abfragen[0] if s.abfragen else None
        ctx = {
            "s": s,
            "z": z,
            "letzte": lernkarten.letzte_antwort(con, ich, tag),
            "ueberblick": None if z else lernkarten.ueberblick(con, ich, tag),
            "bestand": lernkarten.bestand(con, ich),
            "behalten": behalten,
        }
    if z:
        ctx["vorn"], ctx["hinten"] = lernkarten.vorderseite(z), lernkarten.rueckseite(z)
        ctx["termine"] = [
            (n, lernkarten.NOTEN[n], t.text)
            for n, t in lernkarten.termine(z, tag, behalten).items()
        ]
    return _seite(request, "karten", heute=tag, reiter="karten", **ctx)


@router.post("/lernen/stapel/{sid}/note")
def bewerten(
    request: Request, sid: int, note: int = Form(0), gesehen: int = Form(-1), ich: int = Ich
):
    with request.app.state.db.schreiben() as con:
        z = _oder_404(lernkarten.abfrage(con, ich, sid))
        try:
            folge = lernkarten.bewerten(con, ich, sid, note, gesehen, seiten._jetzt())
        except EingabeFehler as f:
            hinweis(request, str(f), "fehler")
            folge = ""
    if folge == "ausgesetzt":
        hinweis(
            request,
            f"{lernkarten.PATZER_MAX} Mal nicht gewusst: Die Karte ist ausgesetzt. Mach sie"
            " einfacher oder teile sie auf.",
            "warnung",
        )
        return _zu(f"/lernen/karte/{z['karte']}")
    return _zu("/lernen/karten")


@router.post("/lernen/karten/zurueck")
def zuruecknehmen(request: Request, antwort: int = Form(0), ich: int = Ich):
    """Die Karte steht danach wieder da, mit genau dem Stand von vorher."""
    with request.app.state.db.schreiben() as con:
        if lernkarten.zuruecknehmen(con, ich, _tag(), antwort) is not None:
            hinweis(request, "Die letzte Antwort ist zurückgenommen.")
    return _zu("/lernen/karten")


@router.post("/lernen/stapel/{sid}/eingriff")
def eingreifen(
    request: Request, sid: int, was: str = Form(""), zurueck: str = Form(""), ich: int = Ich
):
    with request.app.state.db.schreiben() as con:
        _oder_404(lernkarten.abfrage(con, ich, sid))
        try:
            if text := lernkarten.eingreifen(con, ich, sid, was, _tag()):
                hinweis(request, text)
        except EingabeFehler as f:
            hinweis(request, str(f), "fehler")
    return _zu(sicheres_ziel(zurueck) if zurueck else "/lernen/karten")


@router.get("/lernen/karten/alle")
def alle(request: Request, stand: str = "", q: str = "", thema: int | None = None, ich: int = Ich):
    with request.app.state.db.lesen() as con:
        t = _oder_404(lernen.thema(con, ich, thema)) if thema is not None else None
        zeilen = lernkarten.abfragen(con, ich, thema)
        bestand = lernkarten.bestand(con, ich, thema)
        ueberblick = lernkarten.ueberblick(con, ich, _tag())
        behalten = lernkarten.wahl(con, ich).behalten
        sorten = {}
        for k in lernanki.karten(con, ich, thema) if t else ():
            sorten[lernanki.sorte(k)] = sorten.get(lernanki.sorte(k), 0) + 1
    stand = stand if stand in STAENDE else ""
    text = q.strip()[:100].casefold()
    liste = [
        (z, lernkarten.stand(z), lernkarten.vorderseite(z))
        for z in zeilen
        if (not stand or (z["markiert"] if stand == "markiert" else lernkarten.stand(z) == stand))
        and (not text or text in f"{lernkarten.ohne_luecken(z['frage'])} {z['antwort']}".casefold())
    ]
    return _seite(
        request,
        "alle_karten",
        t=t,
        liste=liste[:LISTE_MAX],
        gefunden=len(liste),
        bestand=bestand,
        staende=STAENDE,
        stand=stand,
        q=q[:100],
        ueberblick=ueberblick,
        heute=_tag(),
        behalten=behalten,
        sorten=[(k, n, sorten[k]) for k, n in lernanki.SORTEN.items() if k in sorten],
        reiter="" if t else "karten",  # im Thema stehen dessen eigene Reiter
        blatt="karten",
    )


# --- Eine Karte --------------------------------------------------------------------------------


def _karteform(request: Request, t, status: int = 200, k=None, x=None, werte=None, **ctx):
    werte = werte or (dict(k) if k else {})
    return _seite(request, "karteform", status, t=t, k=k, x=x, werte=werte, **ctx)


def _lektion_dazu(request: Request, ich: int, tid: int, lid: int | None):
    if lid is None:
        return None
    with request.app.state.db.lesen() as con:
        x = _oder_404(lernen.lektion(con, ich, lid))
    return x if x["thema"] == tid else _oder_404(None)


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
    umkehr: str = Form(""),
    lektion: int | None = Form(None),
    ich: int = Ich,
):
    t, x = _thema(request, ich, tid), _lektion_dazu(request, ich, tid, lektion)
    try:
        with request.app.state.db.schreiben() as con:
            lernkarten.anlegen(con, tid, frage, antwort, lektion, ich, bool(umkehr))
            lernkarten.verteilen(con, tid)
    except EingabeFehler as f:
        werte = {"frage": frage[:1000], "antwort": antwort[:4000], "umkehr": bool(umkehr)}
        return _karteform(request, t, 422, x=x, werte=werte, fehler=str(f))
    hinweis(request, "Karte gespeichert. Hier ist Platz für die nächste.")
    return _zu(f"/lernen/themen/{tid}/karte" + (f"?lektion={lektion}" if x else ""))


def _karte(request: Request, ich: int, kid: int):
    with request.app.state.db.lesen() as con:
        k = _oder_404(lernkarten.karte(con, ich, kid))
        return lernen.thema(con, ich, k["thema"]), k


def _karte_zeigen(request: Request, ich: int, kid: int, status: int = 200, **ctx):
    state = request.app.state
    t, k = _karte(request, ich, kid)
    with state.db.lesen() as con:
        abfragen = [
            (z, lernkarten.stand(z), lernkarten.vorderseite(z))
            for z in lernkarten.abfragen(con, ich, kid=kid)
        ]
        hilfe = lernauftrag.antworten(con, ich, None, kid)
        mit = lernen.mitlernende(con, ich, t["id"]) if k["person"] is None else []
        verbunden = ki.zugang(con, state.settings.secret_key) is not None
        nachrichten = lernauftrag.karten_nachrichten(con, k, "teilen") if verbunden else []
    vorschlag = hilfe[0] if hilfe else None
    if vorschlag and vorschlag["antwort"]:
        vorschlag["karten"] = json.loads(vorschlag["antwort"])
    kosten = ki.schaetzen(state, "lektion", nachrichten, 300) if verbunden else None
    ctx = {"abfragen": abfragen, "vorschlag": vorschlag, "mit": mit, "kosten": kosten} | ctx
    ctx |= {"staende": STAENDE, "nachrichten": nachrichten, "patzer_max": lernkarten.PATZER_MAX}
    return _karteform(request, t, status, k=k, **ctx)


@router.get("/lernen/karte/{kid}")
def karte_bearbeiten(request: Request, kid: int, ich: int = Ich):
    return _karte_zeigen(request, ich, kid)


@router.post("/lernen/karte/{kid}")
def karte_aendern(
    request: Request,
    kid: int,
    frage: str = Form(""),
    antwort: str = Form(""),
    umkehr: str = Form(""),
    ich: int = Ich,
):
    _, k = _karte(request, ich, kid)
    try:
        with request.app.state.db.schreiben() as con:
            lernkarten.aendern(con, kid, frage, antwort, bool(umkehr))
    except EingabeFehler as f:
        werte = {"frage": frage[:1000], "antwort": antwort[:4000], "umkehr": bool(umkehr)}
        return _karte_zeigen(request, ich, kid, 422, werte=werte, fehler=str(f))
    hinweis(request, "Karte gespeichert.")
    return _zu(_von_hier(k))


def _von_hier(k) -> str:
    """Zur Lektion, wenn die Karte aus einer kommt, sonst zu den Karten."""
    if k["lektion"] is not None:
        return f"/lernen/lektion/{k['lektion']}?schritt=karten"
    return "/lernen/karten"


@router.post("/lernen/karte/{kid}/entfernen")
def karte_entfernen(request: Request, kid: int, ich: int = Ich):
    _, k = _karte(request, ich, kid)
    with request.app.state.db.schreiben() as con:
        lernkarten.streichen(con, ich, k)
    hinweis(request, "Karte gestrichen.")
    return _zu(_von_hier(k))


@router.post("/lernen/karte/{kid}/tutor")
def karte_verbessern(request: Request, kid: int, art: str = Form(""), ich: int = Ich):
    _, k = _karte(request, ich, kid)
    try:
        lernauftrag.fragen(request.app.state, ich, None, k, art)
    except EingabeFehler as f:
        hinweis(request, str(f), "fehler")
    return _zu(f"/lernen/karte/{kid}")


@router.get("/teile/lernen/kartenhilfe/{kid}")
def kartenhilfe(request: Request, kid: int, ich: int = Ich):
    _karte(request, ich, kid)
    with request.app.state.db.lesen() as con:
        laeuft = any(a["laeuft"] for a in lernauftrag.antworten(con, ich, None, kid))
    if not laeuft:
        return _fertig_neu_laden()
    return render(request, "teile/lerntutor.html", ziel=f"/teile/lernen/kartenhilfe/{kid}")


@router.post("/lernen/karte/{kid}/vorschlag")
def vorschlag(request: Request, kid: int, nummer: int = Form(0), ich: int = Ich):
    _, k = _karte(request, ich, kid)
    with request.app.state.db.schreiben() as con:
        if not lernauftrag.vorschlag_uebernehmen(con, ich, k, nummer):
            raise HTTPException(404)
    hinweis(request, "Übernommen. Die Karte fängt von vorn an.")
    return _zu("/lernen/karten")


# --- Import und Export -------------------------------------------------------------------------


@router.get("/lernen/themen/{tid}/export/{sorte}")
def exportieren(request: Request, tid: int, sorte: str, ich: int = Ich):
    t = _thema(request, ich, tid)
    if sorte not in lernanki.SORTEN:
        raise HTTPException(404)
    with request.app.state.db.lesen() as con:
        text = lernanki.schreiben(lernanki.karten(con, ich, tid), sorte, t["name"])
    name = re.sub(r"[^a-z0-9]+", "-", t["name"].lower()).strip("-") or "karten"
    return Response(
        text.encode(),
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}-{sorte}.txt"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/lernen/themen/{tid}/import")
def importieren(request: Request, tid: int, datei: UploadFile = File(None), ich: int = Ich):
    _thema(request, ich, tid)
    ziel = f"/lernen/karten/alle?thema={tid}"
    try:
        if datei is None or not datei.filename:
            raise EingabeFehler("Bitte eine Datei auswählen.")
        fund = lernanki.lesen(datei.file.read(lernanki.DATEI_MAX + 1))
        with request.app.state.db.schreiben() as con:
            neu, doppelt = lernanki.uebernehmen(con, ich, tid, fund)
    except EingabeFehler as f:
        hinweis(request, str(f), "fehler")
        return _zu(ziel)
    text = f"{neu} {'Karte' if neu == 1 else 'Karten'} übernommen."
    if doppelt:
        text += f" {doppelt} gab es schon."
    if fund.ausgelassen:
        text += f" {fund.ausgelassen} ohne Text, ohne Rückseite oder zu lang ausgelassen."
    hinweis(request, text, "warnung" if fund.ausgelassen else "ok")
    return _zu(ziel)
