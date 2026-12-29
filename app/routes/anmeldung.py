"""Ersteinrichtung, Anmeldung und Abmeldung."""

from __future__ import annotations

import hmac

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from app import einstellungen, personen
from app.personen import Bremse
from app.web import (
    aktuelle_person,
    pruefe_herkunft,
    render,
    sicheres_ziel,
    sitzung_beginnen,
)

router = APIRouter()
ZU_OFT = "Zu viele Fehlversuche. Bitte in einer Minute noch einmal versuchen."


def _noch_keine(request: Request) -> bool:
    with request.app.state.db.lesen() as con:
        return personen.noch_keine(con)


@router.get("/einrichten")
def einrichten_seite(request: Request):
    if not _noch_keine(request):
        return RedirectResponse("/login", status_code=303)
    return render(request, "einrichten.html", name="", fehler=None)


@router.post("/einrichten")
def einrichten(
    request: Request,
    code: str = Form(""),
    name: str = Form(""),
    passwort: str = Form(""),
    wiederholung: str = Form(""),
):
    pruefe_herkunft(request)
    state = request.app.state
    if not _noch_keine(request):
        return RedirectResponse("/login", status_code=303)
    try:
        if state.bremse.gesperrt("einrichten"):
            raise personen.PersonenFehler(ZU_OFT)
        if not hmac.compare_digest(code.strip().encode(), state.einmalcode.encode()):
            state.bremse.fehlversuch("einrichten")
            raise personen.PersonenFehler("Der Einmalcode stimmt nicht.")
        with state.db.schreiben() as con:
            if not personen.noch_keine(con):  # zwei gleichzeitige Einrichtungen
                return RedirectResponse("/login", status_code=303)
            p = personen.anlegen(con, name, passwort, wiederholung, verwalter=True)
            einstellungen.setzen(con, "einrichtung_offen", True)
    except personen.PersonenFehler as e:
        return render(request, "einrichten.html", 422, name=name[:60], fehler=str(e))
    sitzung_beginnen(request, p)
    return RedirectResponse("/einstellungen/personen", status_code=303)


@router.get("/login")
def login_seite(request: Request, weiter: str = "/"):
    if _noch_keine(request):
        return RedirectResponse("/einrichten", status_code=303)
    if aktuelle_person(request):
        return RedirectResponse(sicheres_ziel(weiter), status_code=303)
    return render(request, "login.html", weiter=sicheres_ziel(weiter), name="", fehler=None)


@router.post("/login")
def login(
    request: Request,
    name: str = Form(""),
    passwort: str = Form(""),
    weiter: str = Form("/"),
):
    pruefe_herkunft(request)
    bremse: Bremse = request.app.state.bremse
    weiter = sicheres_ziel(weiter)
    if bremse.gesperrt(name):
        fehler = ZU_OFT
    else:
        with request.app.state.db.lesen() as con:
            p = personen.pruefen(con, name, passwort)
        if p:
            bremse.erfolg(name)
            sitzung_beginnen(request, p)
            return RedirectResponse(weiter, status_code=303)
        bremse.fehlversuch(name)
        fehler = "Name oder Passwort ist falsch."
    return render(request, "login.html", 422, weiter=weiter, name=name[:60], fehler=fehler)


@router.post("/abmelden")
def abmelden(request: Request):
    pruefe_herkunft(request)
    request.session.clear()
    return RedirectResponse("/login", status_code=303)
