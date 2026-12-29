"""Hausprojekte: Übersicht, ein Projekt mit Schritten, Angeboten und Kosten, Steuer."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from app import dokumente, einstellungen
from app import projekte as pr
from app.einstellungen import EingabeFehler
from app.geld import eingabe, euro, euro_rund
from app.haushalt import datum, wann
from app.projekte import Angebot, Projekt, Rechnung, Schritt
from app.routes.haushalt import eingaben
from app.web import angemeldet, heute, hinweis, render


def _eingeschaltet(request: Request) -> None:
    state = request.app.state
    with state.db.lesen() as con:
        if "projekte" not in einstellungen.aktive_bereiche(con, state.bereiche):
            raise HTTPException(404)


router = APIRouter(dependencies=[Depends(angemeldet), Depends(_eingeschaltet)])


def _seite(request: Request, vorlage: str, status: int = 200, reiter: str = "projekte", **ctx):
    tag = heute()
    return render(
        request,
        f"projekte/{vorlage}.html",
        status,
        pfad="/projekte",
        reiter=reiter,
        heute=tag,
        wann=lambda t: wann(t, tag),
        datum=lambda t: datum(t, tag),
        euro=euro,
        euro_rund=euro_rund,
        **ctx,
    )


def _zu(ziel: str) -> RedirectResponse:
    return RedirectResponse(ziel, status_code=303)


def _holen(con, art, nr: int):
    if (x := pr.holen(con, art, nr)) is None:
        raise HTTPException(404, "Das gibt es nicht mehr")
    return x


# --- Übersicht ---------------------------------------------------------------------------------


def _uebersicht(request: Request, con, name: str = "", fehler: str = ""):
    schritte, angebote = pr.alle(con, Schritt), pr.alle(con, Angebot)
    rechnungen = pr.alle(con, Rechnung)
    gruppen = {k: [] for k in pr.STAENDE}
    for p in pr.alle(con, Projekt):
        eigene = [s for s in schritte if s.projekt_id == p.id]
        gruppen[p.stand].append(
            {
                "p": p,
                "alle": len(eigene),
                "erledigt": sum(1 for s in eigene if s.erledigt),
                "naechster": next((s for s in eigene if not s.erledigt), None),
                "angebote": sum(1 for a in angebote if a.projekt_id == p.id),
                "kosten": pr.kosten(p, angebote, rechnungen),
            }
        )
    gruppen["fertig"].sort(key=lambda x: x["p"].abschluss, reverse=True)
    return _seite(
        request,
        "uebersicht",
        422 if fehler else 200,
        gruppen=gruppen,
        vorlagen=pr.VORLAGEN,
        name=name,
        fehler=fehler,
    )


@router.get("/projekte")
def uebersicht(request: Request):
    with request.app.state.db.lesen() as con:
        return _uebersicht(request, con)


@router.post("/projekte")
def anlegen(request: Request, w: dict = Depends(eingaben)):
    db, name, vorlage = request.app.state.db, w.get("name", ""), w.get("vorlage", "")
    try:
        with db.schreiben() as con:
            pid = pr.anlegen(con, name, vorlage)
    except EingabeFehler as f:
        with db.lesen() as con:
            return _uebersicht(request, con, name, str(f))
    if vorlage:
        hinweis(request, "Angelegt, mit Schritten zum Anpassen.")
        return _zu(f"/projekte/{pid}")
    hinweis(request, "Idee gemerkt.")
    return _zu("/projekte")


@router.get("/projekte/steuer")
def steuer(request: Request, jahr: int = 0):
    tag = heute()
    jahr = jahr or tag.year
    with request.app.state.db.lesen() as con:
        jahre = pr.steuerjahre(con, tag)
        if jahr not in jahre:
            raise HTTPException(404)
        return _seite(
            request,
            "steuer",
            reiter="steuer",
            jahr=jahr,
            jahre=jahre,
            s=pr.steuer(con, jahr, tag),
            namen={p.id: p.name for p in pr.alle(con, Projekt)},
            unsicher=jahr >= pr.STEUER_UNSICHER_AB,
        )


# --- Ein Projekt -------------------------------------------------------------------------------


def _projekt(request: Request, con, pid: int, fehler: dict | None = None):
    """`fehler`: `wo` („neu“ oder die Nummer des Schritts), `text` und die Eingaben `werte`."""
    p = _holen(con, Projekt, pid)
    schritte, angebote = pr.alle(con, Schritt, pid), pr.alle(con, Angebot, pid)
    rechnungen = pr.alle(con, Rechnung, pid)
    return _seite(
        request,
        "projekt",
        422 if fehler else 200,
        p=p,
        schritte=schritte,
        offen=[s for s in schritte if not s.erledigt],
        gewerke=pr.gewerke(angebote),
        rechnungen=rechnungen,
        kosten=pr.kosten(p, angebote, rechnungen),
        vorlagen=pr.VORLAGEN,
        fehler=fehler or {},
    )


@router.get("/projekte/{pid}")
def projekt(request: Request, pid: int):
    with request.app.state.db.lesen() as con:
        return _projekt(request, con, pid)


@router.post("/projekte/{pid}/stand")
def stand(request: Request, pid: int, w: dict = Depends(eingaben)):
    """Weiter zum nächsten Stand; „fertig“ hat eine eigene Seite."""
    if (neu := w.get("stand", "")) not in ("idee", "geplant", "laeuft"):
        raise HTTPException(422)
    with request.app.state.db.schreiben() as con:
        _holen(con, Projekt, pid)
        pr.speichern(con, Projekt, pid, stand=neu)
    return _zu(f"/projekte/{pid}")


@router.post("/projekte/{pid}/vorlage")
def vorlage(request: Request, pid: int, w: dict = Depends(eingaben)):
    if (kennung := w.get("vorlage", "")) not in pr.VORLAGEN:
        raise HTTPException(422)
    with request.app.state.db.schreiben() as con:
        _holen(con, Projekt, pid)
        pr.vorlage_uebernehmen(con, pid, kennung)
    return _zu(f"/projekte/{pid}")


def _bearbeiten(request: Request, p: Projekt, werte=None, fehler=""):
    tage = ("abschluss", "gewaehr")
    werte = werte or {
        **vars(p),
        "budget": eingabe(p.budget),
        "gefoerdert": "1" if p.gefoerdert else "",
        **{k: getattr(p, k).isoformat() if getattr(p, k) else "" for k in tage},
    }
    status = 422 if fehler else 200
    staende = [(k, n) for k, n in pr.STAENDE.items() if k != "fertig"]
    return _seite(request, "bearbeiten", status, p=p, werte=werte, fehler=fehler, staende=staende)


@router.get("/projekte/{pid}/bearbeiten")
def bearbeiten(request: Request, pid: int):
    with request.app.state.db.lesen() as con:
        p = _holen(con, Projekt, pid)
    return _bearbeiten(request, p)


@router.post("/projekte/{pid}/bearbeiten")
def aendern(request: Request, pid: int, w: dict = Depends(eingaben)):
    with request.app.state.db.schreiben() as con:
        p = _holen(con, Projekt, pid)
        try:
            pr.aendern(con, p, w)
        except EingabeFehler as f:
            fehler = str(f)
        else:
            fehler = ""
    if fehler:
        return _bearbeiten(request, p, w, fehler)
    hinweis(request, "Gespeichert.")
    return _zu(f"/projekte/{pid}")


def _abschluss(request: Request, con, pid: int, werte=None, fehler=""):
    p = _holen(con, Projekt, pid)
    firma = any(a.angenommen for a in pr.alle(con, Angebot, pid)) or any(
        r.lohn for r in pr.alle(con, Rechnung, pid)
    )
    return _seite(
        request,
        "fertig",
        422 if fehler else 200,
        p=p,
        werte=werte
        or {
            "abschluss": heute().isoformat(),
            "jahre": "5" if firma else "0",
            "verbaut": p.verbaut,
        },
        fehler=fehler,
        gewaehr=tuple(pr.GEWAEHR.items()),
        offen=sum(1 for s in pr.alle(con, Schritt, pid) if not s.erledigt),
    )


@router.get("/projekte/{pid}/fertig")
def fertig(request: Request, pid: int):
    with request.app.state.db.lesen() as con:
        return _abschluss(request, con, pid)


@router.post("/projekte/{pid}/fertig")
def abschliessen(request: Request, pid: int, w: dict = Depends(eingaben)):
    db = request.app.state.db
    try:
        with db.schreiben() as con:
            pr.abschliessen(con, _holen(con, Projekt, pid), w, heute())
    except EingabeFehler as f:
        with db.lesen() as con:
            return _abschluss(request, con, pid, w, str(f))
    hinweis(request, "Geschafft! Das Projekt ist fertig.")
    return _zu(f"/projekte/{pid}")


@router.post("/projekte/{pid}/gewaehrleistung")
def gewaehrleistung(request: Request, pid: int, w: dict = Depends(eingaben)):
    """Hakt die Erinnerung ab oder schaltet sie wieder ein."""
    with request.app.state.db.schreiben() as con:
        _holen(con, Projekt, pid)
        pr.speichern(con, Projekt, pid, gewaehr_gesehen=w.get("wieder") != "1")
    if "hx-request" in request.headers:
        return Response(status_code=204, headers={"HX-Trigger": "anstehend"})
    return _zu(f"/projekte/{pid}")


@router.post("/projekte/{pid}/entfernen")
def projekt_entfernen(request: Request, pid: int):
    with request.app.state.db.schreiben() as con:
        p = _holen(con, Projekt, pid)
        pr.entfernen(con, Projekt, pid)
    hinweis(request, f"„{p.name}“ ist gelöscht.")
    return _zu("/projekte")


# --- Schritte ----------------------------------------------------------------------------------


def _schritt_speichern(request: Request, pid: int, s: Schritt | None, w: dict):
    db = request.app.state.db
    try:
        with db.schreiben() as con:
            _holen(con, Projekt, pid)
            pr.schritt_speichern(con, pid, s, w)
    except EingabeFehler as f:
        with db.lesen() as con:
            fehler = {"wo": s.id if s else "neu", "text": str(f), "werte": w}
            return _projekt(request, con, pid, fehler)
    return _zu(f"/projekte/{pid}#schritte")


@router.post("/projekte/{pid}/schritte")
def schritt_neu(request: Request, pid: int, w: dict = Depends(eingaben)):
    return _schritt_speichern(request, pid, None, w)


@router.post("/projekte/schritte/{sid}")
def schritt_aendern(request: Request, sid: int, w: dict = Depends(eingaben)):
    with request.app.state.db.lesen() as con:
        s = _holen(con, Schritt, sid)
    return _schritt_speichern(request, s.projekt_id, s, w)


@router.post("/projekte/schritte/{sid}/{tun}")
def schritt_tun(request: Request, sid: int, tun: str):
    if tun not in ("erledigt", "offen", "hoch", "runter", "entfernen"):
        raise HTTPException(404)
    with request.app.state.db.schreiben() as con:
        s = _holen(con, Schritt, sid)
        if tun == "entfernen":
            pr.entfernen(con, Schritt, sid)
        elif tun in ("hoch", "runter"):
            pr.schieben(con, s, -1 if tun == "hoch" else 1)
        else:
            pr.abhaken(con, s, tun == "erledigt", heute(), datetime.now(UTC))
    # Auf der Seite des Projekts folgt htmx der Umleitung und tauscht nur die Schritte aus
    if "hx-request" in request.headers and "hx-target" not in request.headers:
        return Response(status_code=204, headers={"HX-Trigger": "anstehend"})
    return _zu(
        f"/projekte/{s.projekt_id}" + ("" if "hx-request" in request.headers else "#schritte")
    )


# --- Angebote und Rechnungen -------------------------------------------------------------------


def _formular(request: Request, con, art, pid: int, x=None, werte=None, fehler="", aus=None):
    p = _holen(con, Projekt, pid)
    if werte is None and x:
        werte = {
            k: eingabe(w)
            if k in ("betrag", "lohn")
            else ("1" if w else "")
            if isinstance(w, bool)
            else w or ""
            for k, w in vars(x).items()
        }
        if art is Rechnung and not x.lohn:
            werte["lohn"] = ""
    elif werte is None and art is Rechnung:
        zusagen = [a.firma for a in pr.alle(con, Angebot, pid) if a.angenommen]
        firma = zusagen[0] if len(zusagen) == 1 else ""
        werte = {"datum": heute().isoformat(), "ueberweisung": "1", "firma": firma}
    if x is None and aus:  # aus einem Dokument übernommen
        werte = {**(werte or {}), "firma": aus["absender"] or aus["titel"], "link": aus["link"]}
        werte |= {"betrag": aus["betrag"]} | ({"datum": aus["datum"]} if art is Rechnung else {})
    vorlage = "angebot" if art is Angebot else "rechnung"
    return _seite(
        request, vorlage, 422 if fehler else 200, p=p, x=x, werte=werte or {}, fehler=fehler
    )


def _formular_speichern(request: Request, art, pid: int, x, w: dict):
    db = request.app.state.db
    try:
        with db.schreiben() as con:
            _holen(con, Projekt, pid)
            if art is Angebot:
                pr.angebot_speichern(con, pid, x, w)
            else:
                pr.rechnung_speichern(con, pid, x, w, heute())
    except EingabeFehler as f:
        with db.lesen() as con:
            return _formular(request, con, art, pid, x, w, str(f))
    hinweis(request, "Angebot gespeichert." if art is Angebot else "Rechnung gespeichert.")
    return _zu(f"/projekte/{pid}")


ARTEN = {"angebote": Angebot, "rechnungen": Rechnung}


def _art(name: str):
    if name not in ARTEN:
        raise HTTPException(404)
    return ARTEN[name]


@router.get("/projekte/{pid}/{name}/neu")
def neu(request: Request, pid: int, name: str, dokument: int = 0):
    with request.app.state.db.lesen() as con:
        aus = dokumente.uebernahme(con, dokument)
        return _formular(request, con, _art(name), pid, aus=aus)


@router.post("/projekte/{pid}/{name}/neu")
def neu_speichern(request: Request, pid: int, name: str, w: dict = Depends(eingaben)):
    return _formular_speichern(request, _art(name), pid, None, w)


@router.get("/projekte/{name}/{nr}")
def ansehen(request: Request, name: str, nr: int):
    with request.app.state.db.lesen() as con:
        x = _holen(con, _art(name), nr)
        return _formular(request, con, type(x), x.projekt_id, x)


@router.post("/projekte/{name}/{nr}")
def ansehen_speichern(request: Request, name: str, nr: int, w: dict = Depends(eingaben)):
    with request.app.state.db.lesen() as con:
        x = _holen(con, _art(name), nr)
    return _formular_speichern(request, type(x), x.projekt_id, x, w)


@router.post("/projekte/angebote/{nr}/{tun}")
def angebot_tun(request: Request, nr: int, tun: str):
    with request.app.state.db.schreiben() as con:
        a = _holen(con, Angebot, nr)
        if tun == "annehmen":
            pr.annehmen(con, a)
        elif tun == "zuruecknehmen":
            pr.speichern(con, Angebot, nr, angenommen=False)
        elif tun == "entfernen":
            pr.entfernen(con, Angebot, nr)
        else:
            raise HTTPException(404)
    return _zu(f"/projekte/{a.projekt_id}#angebote")


@router.post("/projekte/rechnungen/{nr}/{tun}")
def rechnung_tun(request: Request, nr: int, tun: str):
    with request.app.state.db.schreiben() as con:
        r = _holen(con, Rechnung, nr)
        if tun == "bezahlt":
            if not r.bezahlt:
                pr.speichern(con, Rechnung, nr, bezahlt=heute())
        elif tun == "entfernen":
            pr.entfernen(con, Rechnung, nr)
        else:
            raise HTTPException(404)
    if tun == "bezahlt":
        hinweis(request, "Heute als Tag der Zahlung eingetragen.")
        return _zu(f"/projekte/{r.projekt_id}")
    return _zu(f"/projekte/{r.projekt_id}#kosten")
