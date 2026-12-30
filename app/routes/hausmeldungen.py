"""Einstellungen, Verbindungen, Hinweise fürs Haus: welche Werte aus Home Assistant zählen."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request

from app import einstellungen as e
from app import hausmeldungen as h
from app.dienste import homeassistant
from app.dienste.abruf import DienstFehler
from app.dienste.homeassistant import Zustand
from app.routes.einstellungen import _ha, _seite, _zur
from app.web import hinweis, verwalter

router = APIRouter(
    prefix="/einstellungen/verbindungen/hausmeldungen", dependencies=[Depends(verwalter)]
)
SEITE = "verbindungen/hausmeldungen"


def _ist_warnung(k: str, z: Zustand) -> bool:
    text = f"{k} {z.name}".casefold()
    return k.startswith("sensor.") and ("warn" in text or "unwetter" in text)


def _misst(k: str, z: Zustand) -> bool:
    art = k.partition(".")[0]
    return art in ("sensor", "number", "input_number", "counter") and (
        bool(z.einheit) or h._zahl(z) is not None
    )


def _auswaehlbar(alle: dict[str, Zustand], passt, gewaehlt: str) -> list[tuple[str, str]]:
    """Kennung und Name. Was gewählt ist, bleibt wählbar, auch wenn es gerade fehlt."""
    liste = [(k, z) for k, z in alle.items() if passt(k, z)]
    namen = [z.name for _, z in liste]
    out = [(k, z.name if namen.count(z.name) == 1 else f"{z.name} ({k})") for k, z in liste]
    out.sort(key=lambda x: x[1].casefold())
    if gewaehlt and gewaehlt not in dict(out):
        out.insert(0, (gewaehlt, f"{gewaehlt} (gerade nicht da)"))
    return out


def _zeigen(request: Request, status: int = 200, offen: int | None = None, werte=None, fehler=None):
    """`offen` ist der Messwert mit dem Fehler, 0 der neue."""
    v, state = _ha(request), request.app.state
    with state.db.lesen() as con:
        a, messwerte = h.auswahl(con), h.messwerte(con)
    alle, stoerung = {}, ""
    if v:
        try:
            alle = homeassistant.alle_zustaende(v, state.transport, h.ZEIT_S)
        except DienstFehler as f:
            stoerung = str(f)
    schalter = _auswaehlbar(alle, lambda k, z: k.startswith("input_boolean."), a.muell)
    formulare = [
        {
            "id": m.id,
            "name": m.name,
            "kennung": m.kennung,
            "richtung": m.richtung,
            "schwelle": h.schreiben(m.schwelle),
            "jetzt": _jetzt(alle.get(m.kennung)),
        }
        for m in messwerte
    ]
    formulare.append({"id": 0, "name": "", "kennung": "", "richtung": "unter", "schwelle": ""})
    for m in formulare:
        if m["id"] == offen:
            m |= werte or {}
        m["liste"] = _auswaehlbar(alle, _misst, m["kennung"])
    return _seite(
        request,
        "verbindungen",
        status,
        "hausmeldungen",
        verbunden=v is not None,
        stoerung=stoerung,
        a=a,
        schalter=schalter,
        warnungen=_auswaehlbar(alle, _ist_warnung, a.unwetter),
        stufen=h.STUFEN,
        formulare=formulare,
        offen=offen,
        fehler=fehler,
    )


def _jetzt(z: Zustand | None) -> str:
    wert = h._zahl(z)
    return "gerade kein Wert" if wert is None else f"jetzt {h.schreiben(wert)} {z.einheit}".strip()


@router.get("")
def seite(request: Request):
    return _zeigen(request)


def _pruefen(request: Request, kennung: str, bisher: str, passt) -> str:
    """Nur, was Home Assistant wirklich kennt. Leer und Unverändertes geht immer."""
    if kennung in ("", bisher):
        return kennung
    v = _ha(request)
    if v is None:
        raise e.EingabeFehler("Dafür muss Home Assistant verbunden sein.")
    alle = homeassistant.alle_zustaende(v, request.app.state.transport, h.ZEIT_S)
    if kennung not in alle or not passt(kennung, alle[kennung]):
        raise e.EingabeFehler("Diesen Wert gibt es in Home Assistant nicht.")
    return kennung


@router.post("")
def speichern(
    request: Request, muell: str = Form(""), unwetter: str = Form(""), stufe: str = Form("2")
):
    state = request.app.state
    with state.db.lesen() as con:
        alt = h.auswahl(con)
    try:
        if stufe not in {str(s) for s in h.STUFEN}:
            raise e.EingabeFehler("Bitte eine Stufe auswählen.")
        neu = h.Auswahl(
            _pruefen(request, muell, alt.muell, lambda k, z: k.startswith("input_boolean.")),
            _pruefen(request, unwetter, alt.unwetter, _ist_warnung),
            int(stufe),
        )
    except (e.EingabeFehler, DienstFehler) as f:
        hinweis(request, str(f), "fehler")
        return _zur(SEITE)
    with state.db.schreiben() as con:
        h.auswahl_setzen(con, neu)
    hinweis(request, "Hinweise gespeichert.")
    return _zur(SEITE)


@router.post("/messwert")
@router.post("/messwert/{mid}")
def messwert_speichern(
    request: Request,
    mid: int = 0,
    name: str = Form(""),
    kennung: str = Form(""),
    richtung: str = Form(""),
    schwelle: str = Form(""),
):
    state = request.app.state
    with state.db.lesen() as con:
        alt = next((m for m in h.messwerte(con) if m.id == mid), None)
    if mid and alt is None:
        raise HTTPException(404)
    try:
        if not kennung:
            raise e.EingabeFehler("Bitte einen Wert auswählen.")
        _pruefen(request, kennung, alt.kennung if alt else "", _misst)
        with state.db.schreiben() as con:
            h.messwert_speichern(con, mid or None, name, kennung, richtung, schwelle)
    except (e.EingabeFehler, DienstFehler) as f:
        werte = {"name": name[:80], "schwelle": schwelle[:20], "richtung": richtung[:10]}
        return _zeigen(request, 422, mid, werte | {"kennung": kennung[:255]}, str(f))
    hinweis(request, "Messwert gespeichert.")
    return _zur(SEITE)


@router.post("/messwert/{mid}/entfernen")
def messwert_entfernen(request: Request, mid: int):
    with request.app.state.db.schreiben() as con:
        h.messwert_entfernen(con, mid)
    hinweis(request, "Messwert entfernt.")
    return _zur(SEITE)
