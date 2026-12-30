"""Zweites Schloss vor den Finanzen: nach 15 Minuten ohne Aktivität noch einmal das Passwort.

Wann zuletzt etwas geschah, steht in der signierten Sitzung. Trifft die Sperre ein Formular, trägt
die Nachfrage dessen Felder verdeckt weiter und schickt sie mit dem Passwort an dieselbe Adresse.
Unter Einstellungen, Bereiche lässt sich die Nachfrage abschalten.
"""

from __future__ import annotations

import sqlite3
import time
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from starlette.datastructures import UploadFile

from app import einstellungen, personen
from app.personen import Person
from app.web import angemeldet, render, sicheres_ziel

PAUSE_S = 15 * 60
FELD = "finanz_passwort"
PLAN = "/projekte/plan?teil=jahre"  # zeigt Konten und Rücklage, sobald aufgeschlossen ist
ZU_OFT = "Zu viele Fehlversuche. Bitte in einer Minute noch einmal versuchen."


class Gesperrt(Exception):
    def __init__(self, felder: list[tuple[str, str]], datei: bool = False, fehler: str = ""):
        self.felder, self.datei, self.fehler = felder, datei, fehler


def aktiv(request: Request, p: Person = Depends(angemeldet)) -> Person:
    state = request.app.state
    with state.db.lesen() as con:
        if "finanzen" not in einstellungen.aktive_bereiche(con, state.bereiche):
            raise HTTPException(404)
        request.state.nachfrage = nachfrage(con)
    return p


def nachfrage(con: sqlite3.Connection) -> bool:
    return einstellungen.lesen(con, "finanzen_nachfrage", True) is not False


def _offen(request: Request) -> bool:
    if not request.state.nachfrage:
        return True
    zuletzt = request.session.get("finanzen")
    return isinstance(zuletzt, int) and 0 <= time.time() - zuletzt < PAUSE_S


def einsehen(request: Request) -> str:
    """Für Seiten, die auch ohne die Finanzen brauchbar sind: „aus“, „zu“ oder „offen“."""
    state = request.app.state
    with state.db.lesen() as con:
        if "finanzen" not in einstellungen.aktive_bereiche(con, state.bereiche):
            return "aus"
        request.state.nachfrage = nachfrage(con)
    if not _offen(request):
        return "zu"
    request.session["finanzen"] = int(time.time())
    return "offen"


def aufschliessen(request: Request, p: Person, passwort: str) -> str:
    """Leer, wenn es geklappt hat, sonst die Meldung."""
    bremse = request.app.state.bremse
    if bremse.gesperrt(p.name):
        return ZU_OFT
    with request.app.state.db.lesen() as con:
        stimmt = personen.pruefen(con, p.name, passwort)
    if not stimmt:
        bremse.fehlversuch(p.name)
        return "Das Passwort ist falsch."
    bremse.erfolg(p.name)
    request.session["finanzen"] = int(time.time())
    return ""


async def _formular(request: Request, p: Person = Depends(aktiv)) -> list[tuple[str, object]]:
    if request.method != "POST" or _offen(request):
        return []
    return (await request.form()).multi_items()


def offen(
    request: Request, p: Person = Depends(aktiv), formular: list = Depends(_formular)
) -> Person:
    if _offen(request):
        request.session["finanzen"] = int(time.time())
        return p
    felder = [(k, w) for k, w in formular if isinstance(w, str) and k != FELD]
    datei = any(isinstance(w, UploadFile) for _, w in formular)
    passwort = next((w for k, w in formular if k == FELD), None)
    fehler = ""
    if isinstance(passwort, str) and not datei:
        fehler = aufschliessen(request, p, passwort)
        if not fehler:
            return p
    raise Gesperrt(felder, datei, fehler)


def _seite(request: Request, ziel: str, weiter: str = "", felder=(), datei=False, fehler=""):
    return render(
        request,
        "finanzen/gesperrt.html",
        422 if fehler else 200 if weiter and not datei else 403,
        ziel=ziel,
        weiter=weiter,
        felder=felder,
        datei=datei,
        fehler=fehler,
        pfad="/finanzen",
    )


def entsperren_fuer(pfad: str) -> str:
    return f"/finanzen/entsperren?weiter={quote(pfad)}"


async def nachfragen(request: Request, exc: Gesperrt) -> Response:
    pfad = request.url.path
    if request.headers.get("hx-request"):
        ziel = "/finanzen" if pfad.startswith("/finanzen") else entsperren_fuer(PLAN)
        return Response(status_code=401, headers={"HX-Redirect": ziel})
    if request.method != "POST":
        if request.url.query:
            pfad += f"?{request.url.query}"
        return RedirectResponse(entsperren_fuer(pfad), status_code=303)
    if exc.datei:
        return _seite(request, "/finanzen/entsperren", "/finanzen/import", datei=True)
    return _seite(request, pfad, felder=exc.felder, fehler=exc.fehler)


router = APIRouter()


def _ziel(weiter: str) -> str:
    ziel = sicheres_ziel(weiter)
    erlaubt = ziel.startswith(("/finanzen", "/projekte/plan")) and "/entsperren" not in ziel
    return ziel if erlaubt else "/finanzen"


@router.get("/finanzen/entsperren")
def entsperren_seite(request: Request, weiter: str = "", p: Person = Depends(aktiv)):
    if _offen(request):
        return RedirectResponse(_ziel(weiter), status_code=303)
    return _seite(request, "/finanzen/entsperren", _ziel(weiter))


@router.post("/finanzen/entsperren")
def entsperren(
    request: Request,
    weiter: str = Form(""),
    passwort: str = Form("", alias=FELD),
    p: Person = Depends(aktiv),
):
    fehler = aufschliessen(request, p, passwort)
    if fehler:
        return _seite(request, "/finanzen/entsperren", _ziel(weiter), fehler=fehler)
    return RedirectResponse(_ziel(weiter), status_code=303)


@router.post("/finanzen/sperren")
def sperren(request: Request, p: Person = Depends(aktiv)):
    request.session.pop("finanzen", None)
    return RedirectResponse("/", status_code=303)
