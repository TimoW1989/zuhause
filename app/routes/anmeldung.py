"""Ersteinrichtung, Anmeldung und Abmeldung."""

from __future__ import annotations

import hmac

from fastapi import APIRouter, Body, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app import einstellungen, passkey, personen
from app.personen import Bremse
from app.web import (
    aktuelle_person,
    heute,
    hinweis,
    pruefe_herkunft,
    render,
    sicheres_ziel,
    sitzung_beenden,
    sitzung_beginnen,
)

router = APIRouter()
TIPP = (
    "Beim nächsten Mal geht es ohne Passwort: Unter Einstellungen, Mein Zugang lassen sich "
    "Face ID, Fingerabdruck oder Windows Hello einrichten."
)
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


def _login(request: Request, status: int = 200, **werte):
    with request.app.state.db.lesen() as con:
        ohne_passwort = passkey.gibt_es(con, passkey.wo(request)[0])
    # Wer nur einen Leselink hat, landet nach dessen Ablauf auch hier
    leselink = next(
        (
            b.name
            for b in request.app.state.bausteine
            if b.leser and werte.get("weiter", "").startswith(f"{b.basis}/")
        ),
        "",
    )
    return render(
        request, "login.html", status, ohne_passwort=ohne_passwort, leselink=leselink, **werte
    )


@router.get("/login")
def login_seite(request: Request, weiter: str = "/"):
    if _noch_keine(request):
        return RedirectResponse("/einrichten", status_code=303)
    if aktuelle_person(request):
        return RedirectResponse(sicheres_ziel(weiter), status_code=303)
    return _login(request, weiter=sicheres_ziel(weiter), name="", fehler=None)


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
            host = passkey.wo(request)[0]
            ohne = p and not passkey.gibt_es(con, host, p.id)
        if p:
            bremse.erfolg(name)
            sitzung_beginnen(request, p)
            if ohne and request.app.state.settings.https:
                hinweis(request, TIPP)
            return RedirectResponse(weiter, status_code=303)
        bremse.fehlversuch(name)
        fehler = "Name oder Passwort ist falsch."
    return _login(request, 422, weiter=weiter, name=name[:60], fehler=fehler)


@router.post("/login/passkey/anfang")
def passkey_anfang(request: Request):
    pruefe_herkunft(request)
    kennung, aufgabe = request.app.state.passkeys.neu("login")
    request.session["passkey"] = kennung
    return passkey.anmelden_anfang(passkey.wo(request)[0], aufgabe)


@router.post("/login/passkey")
def passkey_anmelden(request: Request, antwort: dict = Body({}), weiter: str = Body("/")):
    pruefe_herkunft(request)
    aufgabe = request.app.state.passkeys.einloesen(request.session.pop("passkey", ""), "login")
    with request.app.state.db.schreiben() as con:
        pid = passkey.pruefen(con, antwort, aufgabe, passkey.wo(request), heute())
        p = personen.holen(con, pid) if pid else None
    if p is None:
        text = "Das hat nicht geklappt. Bitte noch einmal oder mit dem Passwort anmelden."
        return JSONResponse({"fehler": text}, 422)
    sitzung_beginnen(request, p)
    return {"ziel": sicheres_ziel(weiter)}


@router.post("/abmelden")
def abmelden(request: Request):
    pruefe_herkunft(request)
    sitzung_beenden(request)
    return RedirectResponse("/login", status_code=303)
