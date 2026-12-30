"""Essen als Rezeptsammlung: Foto, Kategorien, Einordnen, PDF und Rezeptheft."""

from __future__ import annotations

import secrets
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response

from app import essen, foto, rezeptpdf
from app import essen_kategorien as kat
from app.einstellungen import EingabeFehler
from app.routes import essen as seiten
from app.routes.essen import _eingeschaltet, _rezept, _seite, _zahl, _zu, eingaben
from app.web import angemeldet, hinweis

router = APIRouter(dependencies=[Depends(angemeldet), Depends(_eingeschaltet)])
TITEL_MAX = 80


# --- Foto --------------------------------------------------------------------------------------


@router.post("/essen/foto/{rid}")
def foto_setzen(request: Request, rid: int, foto_: list[UploadFile] = File([], alias="foto")):
    """Zwei Felder, Kamera und Mediathek. Es zählt das ausgefüllte."""
    state = request.app.state
    with state.db.lesen() as con:
        _rezept(con, rid)
    datei = next((f for f in foto_ if f.size), None)
    try:
        art, inhalt = foto.vom_handy(datei.file.read(foto.DATEI_MAX + 1) if datei else b"")
    except foto.KeinFoto as f:
        hinweis(request, str(f), "fehler")
        return _zu(f"/essen/rezepte/{rid}")
    with state.db.schreiben() as con:
        _rezept(con, rid)
        essen.bild_setzen(con, rid, secrets.token_hex(4), art, inhalt)
    hinweis(request, "Foto gespeichert.")
    return _zu(f"/essen/rezepte/{rid}")


@router.post("/essen/rezepte/{rid}/bild/entfernen")
def foto_entfernen(request: Request, rid: int):
    with request.app.state.db.schreiben() as con:
        _rezept(con, rid)
        essen.bild_entfernen(con, rid)
    hinweis(request, "Foto entfernt.")
    return _zu(f"/essen/rezepte/{rid}")


# --- Kategorien --------------------------------------------------------------------------------


def _kategorien(request: Request, fehler: str = "", bei: int = 0, werte: dict | None = None):
    """`bei`: die Kategorie, zu der die Meldung gehört, 0 ist die neue."""
    with request.app.state.db.lesen() as con:
        alle = kat.alle(con)
        rezepte = essen.rezepte(con, seiten.heute())
    anzahl = {k.id: sum(k in r.kategorien for r in rezepte) for k in alle}
    nur_hier = {k.id: sum(r.kategorien == (k,) for r in rezepte) for k in alle}
    ctx = {"kategorien": alle, "anzahl": anzahl, "nur_hier": nur_hier, "werte": werte or {}}
    ctx |= {"ohne": sum(not r.kategorien for r in rezepte), "fehler": fehler, "bei": bei}
    return _seite(request, "kategorien", 422 if fehler else 200, **ctx)


def _kategorie(con, kid: int) -> kat.Kategorie:
    if (k := next((k for k in kat.alle(con) if k.id == kid), None)) is None:
        raise HTTPException(404, "Diese Kategorie gibt es nicht mehr.")
    return k


@router.get("/essen/kategorien")
def kategorien(request: Request):
    return _kategorien(request)


@router.post("/essen/kategorien")
def kategorie_anlegen(request: Request, w: dict = Depends(eingaben)):
    try:
        with request.app.state.db.schreiben() as con:
            kat.anlegen(con, w.get("name", ""), w.get("woche") == "1", w.get("original") == "1")
    except EingabeFehler as f:
        return _kategorien(request, str(f), werte=w)
    hinweis(request, "Kategorie angelegt.")
    return _zu("/essen/kategorien")


@router.post("/essen/kategorien/{kid}")
def kategorie_aendern(request: Request, kid: int, w: dict = Depends(eingaben)):
    woche, original = w.get("woche") == "1", w.get("original") == "1"
    try:
        with request.app.state.db.schreiben() as con:
            _kategorie(con, kid)
            kat.aendern(con, kid, w.get("name", ""), woche, original)
    except EingabeFehler as f:
        return _kategorien(request, str(f), kid, w)
    hinweis(request, "Gespeichert.")
    return _zu("/essen/kategorien")


@router.post("/essen/kategorien/{kid}/stelle")
def kategorie_stelle(request: Request, kid: int, w: dict = Depends(eingaben)):
    with request.app.state.db.schreiben() as con:
        _kategorie(con, kid)
        kat.schieben(con, kid, w.get("richtung") == "vor")
    return _zu(f"/essen/kategorien#k-{kid}")


@router.post("/essen/kategorien/{kid}/entfernen")
def kategorie_entfernen(request: Request, kid: int):
    with request.app.state.db.schreiben() as con:
        _kategorie(con, kid)
        kat.entfernen(con, kid)
    hinweis(request, "Kategorie gelöscht. Die Rezepte sind noch da.")
    return _zu("/essen/kategorien")


# --- Einordnen ---------------------------------------------------------------------------------


@router.get("/essen/einordnen")
def einordnen(request: Request, ab: str = "", nach: str = "", einzeln: str = ""):
    """Ein Rezept ohne Kategorie nach dem anderen. `ab` nennt eines, `nach` das zuletzt gesehene,
    mit `einzeln` geht es danach zurück zum Rezept."""
    with request.app.state.db.lesen() as con:
        alle = kat.alle(con)
        rezepte = essen.rezepte(con, seiten.heute())
    offen = [r for r in rezepte if not r.kategorien]
    r, nummern = None, [x.id for x in rezepte]
    if (nr := _zahl(ab)) in nummern:
        r = rezepte[nummern.index(nr)]
    else:
        weiter = nummern.index(nr) + 1 if (nr := _zahl(nach)) in nummern else 0
        r = next((x for x in rezepte[weiter:] if not x.kategorien), None)
    return _seite(
        request,
        "einordnen",
        r=r,
        einzeln=einzeln == "1",
        offen=len(offen),
        kategorien=alle,
        vorschlag=kat.vorschlagen(r.name, alle) if r else [],
        werte={f"k-{k.id}": "1" for k in r.kategorien} if r else {},
    )


@router.post("/essen/einordnen/{rid}")
def einordnen_speichern(request: Request, rid: int, w: dict = Depends(eingaben)):
    einzeln, kids = w.get("einzeln") == "1", kat.aus_formular(w)
    if not kids and not einzeln:
        hinweis(request, "Bitte mindestens eine Kategorie antippen oder überspringen.", "warnung")
        return _zu(f"/essen/einordnen?ab={rid}")
    with request.app.state.db.schreiben() as con:
        _rezept(con, rid)
        kat.zuordnen(con, rid, kids)
    return _zu(f"/essen/rezepte/{rid}" if einzeln else f"/essen/einordnen?nach={rid}")


# --- Weitergeben -------------------------------------------------------------------------------


def _pdf(inhalt: bytes, name: str, zeigen: bool) -> Response:
    """Zum Speichern oder, mit `zeigen`, zum Ansehen und Drucken im Browser."""
    einfach = name.encode("ascii", "ignore").decode().replace('"', "").strip()
    if einfach == ".pdf":
        einfach = "Rezept.pdf"
    art = "inline" if zeigen else "attachment"
    kopf = {
        "Content-Disposition": f"{art}; filename=\"{einfach}\"; filename*=UTF-8''{quote(name)}",
        "Cache-Control": "private, no-cache",
        # Zum Drucken lädt die eigene Seite das PDF in einen Rahmen
        "Content-Security-Policy": "frame-ancestors 'self'",
    }
    return Response(inhalt, media_type="application/pdf", headers=kopf)


def _blatt(request: Request, con, r: essen.Rezept, menge: int, gruppe: str = "", bild=True):
    b = essen.bild(con, r.id) if bild and r.bild else None
    return rezeptpdf.Blatt(
        name=r.name,
        menge=r.menge(menge),
        zutaten=r.fuer(menge),
        schritte=r.schritte,
        minuten=r.minuten,
        vegetarisch=r.vegetarisch,
        link=rezeptpdf.quelle(r.link, request.url.hostname or ""),
        bild=b["inhalt"] if b else None,
        gruppe=gruppe,
    )


@router.get("/essen/rezepte/{rid}/pdf")
def rezept_pdf(request: Request, rid: int, p: str = "", zeigen: str = ""):
    with request.app.state.db.lesen() as con:
        r = _rezept(con, rid)
        b = _blatt(request, con, r, r.begrenzt(_zahl(p)))
    try:
        inhalt = rezeptpdf.einzeln(b)
    except EingabeFehler as f:
        raise HTTPException(422, str(f)) from None
    return _pdf(inhalt, rezeptpdf.dateiname(r.name), zeigen == "1")


def _heft(request: Request, q: str, filter: str, kategorie: str, fehler: str = "", **mehr):
    a = seiten.auswahl(request, q, filter, kategorie)
    ctx = {
        "titel_vorschlag": a["kat_name"] if a["kat"] not in ("", seiten.OHNE) else "Unsere Rezepte",
        "hoechstens": rezeptpdf.REZEPTE_MAX,
        "fehler": fehler,
        **a,
        **mehr,
    }
    return _seite(request, "heft", 422 if fehler else 200, **ctx)


@router.get("/essen/heft")
def heft(request: Request, q: str = "", filter: str = "", kategorie: str = ""):
    return _heft(request, q, filter, kategorie)


@router.get("/essen/heft.pdf")
def heft_pdf(
    request: Request,
    r: list[str] = Query([]),
    titel: str = "",
    kategorie: str = "",
    ohne_fotos: str = "",
    zeigen: str = "",
):
    """Mengen wie im Rezept. Im Verzeichnis steht jedes Rezept unter seiner ersten Kategorie, bei
    einem Heft zu einer Kategorie unter dieser."""
    titel = " ".join(titel.split())[:TITEL_MAX] or "Unsere Rezepte"
    ids = {_zahl(x) for x in r}
    with request.app.state.db.lesen() as con:
        gewaehlt = [x for x in essen.rezepte(con, seiten.heute()) if x.id in ids]

        def gruppe(x: essen.Rezept) -> tuple[int, str]:
            k = next((k for k in x.kategorien if str(k.id) == kategorie), None)
            k = k or next(iter(x.kategorien), None)
            return (k.stelle, k.name) if k else (1_000_000, "Weitere Rezepte")

        gewaehlt.sort(key=gruppe)
        try:
            if len(gewaehlt) > rezeptpdf.REZEPTE_MAX:
                raise EingabeFehler(
                    f"Bitte höchstens {rezeptpdf.REZEPTE_MAX} Rezepte auf einmal auswählen."
                )
            blaetter = [
                _blatt(request, con, x, x.portionen, gruppe(x)[1], ohne_fotos != "1")
                for x in gewaehlt
            ]
            inhalt = rezeptpdf.heft(titel, blaetter)
        except EingabeFehler as f:
            return _heft(request, "", "", kategorie, str(f), titel_vorschlag=titel)
    return _pdf(inhalt, rezeptpdf.dateiname(titel), zeigen == "1")
