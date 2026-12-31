"""Gemeinsame Web-Hilfen: Vorlagen, Anmeldung, Hinweise, Menü."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Request, Response
from fastapi.templating import Jinja2Templates

from app import einstellungen, personen
from app.config import TZ
from app.personen import Person
from app.symbole import symbol

SITZUNG = "zuhause_sitzung"  # Name des Cookies

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.globals["symbol"] = symbol


class NichtAngemeldet(Exception):
    def __init__(self, weiter: str = "/"):
        self.weiter = weiter


class EinrichtungNoetig(Exception):
    """Es gibt noch keine Person."""


class NurVerwalter(Exception):
    pass


class FremdeHerkunft(Exception):
    pass


def heute() -> date:
    return datetime.now(TZ).date()


def sicheres_ziel(weiter: str | None) -> str:
    """Nur Pfade in der eigenen App, sonst führte die Anmeldung auf fremde Seiten."""
    if (
        not weiter
        or not weiter.startswith("/")
        or weiter.startswith("//")
        or "\\" in weiter
        or not weiter.isprintable()
    ):
        return "/"
    return weiter


def pruefe_herkunft(request: Request) -> None:
    """Schutz vor Formularen fremder Seiten, zusätzlich zu SameSite=Lax."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        raise FremdeHerkunft()


def aktuelle_person(request: Request) -> Person | None:
    """Liest die Person bei jeder Anfrage neu: Entzogene Zugänge enden sofort."""
    pid, sitzung = request.session.get("person"), request.session.get("sitzung")
    if not isinstance(pid, int) or not isinstance(sitzung, str):
        return None
    with request.app.state.db.lesen() as con:
        p = personen.holen(con, pid)
        if p is None or not hmac.compare_digest(p.sitzung.encode(), sitzung.encode()):
            return None
        kennung = request.session.get("kennung")
        alt = not isinstance(kennung, str)
        if alt:  # Angemeldet, bevor es Kennungen gab: Aus demselben Cookie wird immer dieselbe
            cookie = request.cookies.get(SITZUNG, "")
            kennung = hashlib.sha256(cookie.encode()).hexdigest()[:32]
        if personen.sitzung_beendet(con, kennung):
            return None
    if alt:
        request.session["kennung"] = kennung
    return p


def sitzung_beginnen(request: Request, p: Person) -> None:
    request.session.clear()
    request.session["person"] = p.id
    request.session["sitzung"] = p.sitzung
    request.session["kennung"] = secrets.token_hex(16)  # je Gerät, siehe `sitzung_beenden`
    request.session["finanzen"] = int(time.time())  # Passwort gerade eingegeben, app/schutz.py


def sitzung_beenden(request: Request) -> None:
    """Abmelden auf diesem Gerät. Auch eine Kopie des Cookies gilt danach nicht mehr."""
    if p := aktuelle_person(request):
        with request.app.state.db.schreiben() as con:
            personen.sitzung_beenden(con, p, request.session["kennung"])
    request.session.clear()


def angemeldet(request: Request) -> Person:
    pruefe_herkunft(request)
    p = aktuelle_person(request)
    if p is None:
        with request.app.state.db.lesen() as con:
            if personen.noch_keine(con):
                raise EinrichtungNoetig()
        weiter = request.url.path
        if request.url.query:
            weiter += f"?{request.url.query}"
        raise NichtAngemeldet(weiter if request.method == "GET" else "/")
    request.state.person = p
    return p


def verwalter(request: Request) -> Person:
    p = angemeldet(request)
    if not p.verwalter:
        raise NurVerwalter()
    return p


def hinweis(request: Request, text: str, art: str = "ok") -> None:
    """Einmalige Meldung für die nächste Seite (art: ok, warnung, fehler)."""
    request.session["hinweise"] = [
        *request.session.get("hinweise", []),
        {"text": text, "art": art},
    ]


UNTEN = 2  # so viele Bereiche stehen unten am Handy neben „Start“, „Eintragen“ und „Alles“
OBEN = 3  # so viele passen auf dem iPad im Querformat in die Zeile oben


def menue(aktive: list[str], bausteine, unten: list[str] = ()) -> list[dict]:
    """Die Bereiche im Menü; dieselbe Liste bekommt jeder Baustein mit.

    `unten` sind die Bereiche, die sich jemand für die Leiste am Handy ausgesucht hat.
    `klasse` sagt, wo ein Punkt fehlt: „ab-ipad“ in der Leiste unten, „nur-gross“ auch in der
    schmalen Zeile oben. Beides steht dann unter „Alles“. „nur-unten“ gibt es nur in der Leiste.
    """
    punkte = [
        {"name": b.name, "ziel": f"/{b.kennung}", "symbol": b.symbol, "kennung": b.kennung}
        for b in einstellungen.BEREICHE
        if b.symbol and b.kennung in aktive
    ]
    # Bausteine dahinter: Unten am Handy stehen die Bereiche für jeden Tag
    punkte += [
        {"name": b.name, "ziel": f"{b.basis}/", "symbol": b.symbol, "kennung": b.kennung}
        for b in bausteine
        if b.kennung in aktive
    ]
    alle = [p["kennung"] for p in punkte]
    vorn = [k for k in unten if k in alle]
    vorn = [*vorn, *(k for k in alle if k not in vorn)][:UNTEN]
    oben = [*vorn, *(k for k in alle if k not in vorn)][:OBEN]
    knapp = len(alle) > OBEN
    out = [{"name": "Start", "ziel": "/", "symbol": "haus", "klasse": ""}]
    plus = {"name": "Eintragen", "ziel": "/eintragen", "symbol": "plus", "klasse": "nur-unten plus"}
    for p in punkte:
        k = p.pop("kennung")
        klasse = "" if k in vorn else "ab-ipad" if k in oben else "nur-gross"
        out.append({**p, "klasse": klasse})
        if vorn and k == min(vorn, key=alle.index):
            out.append(plus)
    if not vorn:
        out.append(plus)
    einstellen = {"name": "Einstellungen", "ziel": "/einstellungen", "symbol": "regler"}
    out.append({**einstellen, "klasse": "nur-gross" if knapp else "ab-ipad"})
    alles = {"name": "Alles", "ziel": "/mehr", "symbol": "tabelle"}
    out.append({**alles, "klasse": "nur-klein" if knapp else "nur-unten"})
    return out


def render(request: Request, vorlage: str, status_code: int = 200, **ctx):
    p = getattr(request.state, "person", None)
    ctx.setdefault("person", p)
    if not vorlage.startswith("teile/"):
        ctx["hinweise"] = request.session.pop("hinweise", [])
        if p:
            state = request.app.state
            with state.db.lesen() as con:
                aktive = einstellungen.aktive_bereiche(con, state.bereiche)
                unten = einstellungen.startwahl(con, p.id)["unten"]
            ctx["menue"] = menue(aktive, state.bausteine, unten)
    return templates.TemplateResponse(request, vorlage, ctx, status_code=status_code)


def fehlerseite(request: Request, status: int, text: str = "") -> Response:
    """Für alles, was es nicht (mehr) gibt oder nicht geht, bei jeder Methode. Mit htmx lädt die
    offene Seite neu und zeigt den Grund oben: Dort steht dann auch, was inzwischen anders ist."""
    if not text and request.method == "GET":
        text = "Diese Seite gibt es nicht."
    elif not text and status == 422:
        text = "Das ließ sich nicht speichern, eine Angabe fehlt oder passt nicht."
    elif not text:
        text = "Das gibt es nicht mehr. Gespeichert wurde nichts."
    if "hx-request" in request.headers:
        if request.method == "GET":
            return Response(text, status, media_type="text/plain")
        hinweis(request, text, "fehler")
        return Response(text, status, {"HX-Refresh": "true"}, "text/plain")
    kennung, _, dahinter = request.url.path.strip("/").partition("/")
    bereich = next((b for b in einstellungen.BEREICHE if b.kennung == kennung and b.symbol), None)
    if not dahinter or getattr(request.state, "person", None) is None:
        bereich = None  # gerade dort klemmt es, oder niemand ist angemeldet
    titel = {403: "Das geht nicht", 422: "Das hat nicht geklappt"}.get(status, "Nicht gefunden")
    ctx = {"text": text, "titel": titel, "bereich": bereich}
    return render(request, "fehler.html", status, pfad="", **ctx)
