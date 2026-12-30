"""Was große Projekte zusätzlich brauchen: Vergleich, Nachträge, Abnahme, Unterlagen, Tagebuch.

Steht vor `routes/projekte.py`, dessen Adressen `/projekte/{name}/{nr}` sonst alles abfingen.
"""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response

from app import dokumente, formstand, foto, tagebuch, unterlagen
from app import projekte as pr
from app.dienste import paperless
from app.dienste.abruf import DienstFehler
from app.einstellungen import EingabeFehler
from app.geld import eingabe
from app.projekte import Angebot, Merkmal, Nachtrag, Projekt, Unterlage
from app.routes import dokumente as post
from app.routes.haushalt import eingaben
from app.routes.projekte import _eingeschaltet, _holen, _seite, _zu, mit_dokumenten
from app.tagebuch import Eintrag
from app.web import angemeldet, heute, hinweis

router = APIRouter(dependencies=[Depends(angemeldet), Depends(_eingeschaltet)])


def _erledigt(request: Request, ziel: str):
    """Von der Startseite aus abgehakt: Nur die Liste dort lädt neu."""
    if "hx-request" in request.headers:
        return Response(status_code=204, headers={"HX-Trigger": "anstehend"})
    return _zu(ziel)


# --- Angebote vergleichen ----------------------------------------------------------------------


def _vergleich(request: Request, con, pid: int, fehler: dict | None = None):
    p = _holen(con, Projekt, pid)
    gruppen = pr.vergleich(
        pr.alle(con, Angebot, pid), pr.alle(con, Merkmal, pid), pr.wertungen(con, pid)
    )
    return _seite(
        request,
        "vergleich",
        422 if fehler else 200,
        p=p,
        gruppen=[(*g, any(x.a.angenommen for x in g[2])) for g in gruppen],
        fehler=fehler or {},
    )


@router.get("/projekte/{pid:int}/vergleich")
def vergleich(request: Request, pid: int):
    with request.app.state.db.lesen() as con:
        return _vergleich(request, con, pid)


@router.post("/projekte/{pid:int}/merkmale")
def merkmal_neu(request: Request, pid: int, w: dict = Depends(eingaben)):
    db, gewerk = request.app.state.db, w.get("gewerk", "")
    try:
        with db.schreiben() as con:
            _holen(con, Projekt, pid)
            pr.merkmal_anlegen(con, pid, gewerk, w.get("name", ""))
    except EingabeFehler as f:
        with db.lesen() as con:
            return _vergleich(request, con, pid, {"gewerk": gewerk, "text": str(f)})
    return _zu(f"/projekte/{pid}/vergleich")


@router.post("/projekte/merkmale/{mid:int}")
def merkmal_aendern(request: Request, mid: int, w: dict = Depends(eingaben)):
    with request.app.state.db.schreiben() as con:
        m = _holen(con, Merkmal, mid)
        try:
            pr.merkmal_umbenennen(con, m, w.get("name", ""))
        except EingabeFehler as f:
            hinweis(request, str(f), "fehler")
    return _zu(f"/projekte/{m.projekt_id}/vergleich")


@router.post("/projekte/merkmale/{mid:int}/entfernen")
def merkmal_weg(request: Request, mid: int):
    with request.app.state.db.schreiben() as con:
        m = _holen(con, Merkmal, mid)
        pr.entfernen(con, Merkmal, mid)
    return _zu(f"/projekte/{m.projekt_id}/vergleich")


@router.get("/projekte/zuschlag/{aid:int}")
def zuschlag_seite(request: Request, aid: int):
    with request.app.state.db.lesen() as con:
        a = _holen(con, Angebot, aid)
        p = _holen(con, Projekt, a.projekt_id)
        eigene = [
            x for x in pr.alle(con, Angebot, p.id) if x.wofuer.casefold() == a.wofuer.casefold()
        ]
        spalten = pr.vergleich(eigene, pr.alle(con, Merkmal, p.id), pr.wertungen(con, p.id))[0][2]
    x = next(s for s in spalten if s.a.id == aid)
    return _seite(request, "zuschlag", p=p, x=x, andere=[s.a for s in spalten if s.a.id != aid])


@router.post("/projekte/zuschlag/{aid:int}")
def zuschlag(request: Request, aid: int, w: dict = Depends(eingaben)):
    with request.app.state.db.schreiben() as con:
        a = _holen(con, Angebot, aid)
        pr.annehmen(con, a)
        pr.speichern(con, Angebot, aid, grund=" ".join(w.get("grund", "").split())[:200])
        getan = pr.vergleich_abhaken(con, a.projekt_id, heute())
        p = _holen(con, Projekt, a.projekt_id)
        planen = any(x.angebot.id == aid for x, _ in pr.zu_verplanen(pr.kosten_von(con, p)))
    abgehakt = f" „{getan}“ ist abgehakt." if getan else ""
    hinweis(request, f"{a.firma} hat den Zuschlag.{abgehakt}")
    ziel = f"/zahlungsplan?angebot={aid}" if planen and w.get("weiter") == "1" else "#angebote"
    return _zu(f"/projekte/{p.id}{ziel}")


# --- Nachträge ---------------------------------------------------------------------------------


NACHTRAGFELDER = {
    "was": "Was kommt dazu?",
    "grund": "Warum?",
    "betrag": ("Betrag", formstand.geld),
    "datum": "Vom",
    "stand": ("Stand", formstand.aus(pr.NACHTRAG)),
}
ABNAHMEFELDER = {"abnahme": "Abnahme am", "gewaehr": "Gewährleistung bis"}


def _nachtragwerte(n: Nachtrag) -> dict:
    w = {k: x if x is not None else "" for k, x in vars(n).items()}
    return w | {
        "angebot": n.angebot_id,
        "merkmal": n.merkmal_id or "",
        "betrag": eingabe(n.betrag),
    }


def _nachtrag(request: Request, con, pid: int, n: Nachtrag | None, w=None, fehler=""):
    p = _holen(con, Projekt, pid)
    auftraege = [
        a for a in pr.alle(con, Angebot, pid) if a.angenommen or (n and n.angebot_id == a.id)
    ]
    if not auftraege:
        hinweis(
            request, "Ein Nachtrag gehört zu einem Auftrag. Erteile erst einen Zuschlag.", "fehler"
        )
        return _zu(f"/projekte/{pid}#angebote")
    if w is None and n:
        w = formstand.mitgeben(_nachtragwerte(n), NACHTRAGFELDER)
    elif w is None:
        w = {"datum": heute().isoformat(), "stand": "angefragt"}
        w["angebot"] = auftraege[0].id if len(auftraege) == 1 else ""
    fehlt = {(g.angebot_id, g.merkmal_id) for g in pr.wertungen(con, pid) if g.stand != "ja"}
    merkmale = [
        (m.id, f"{m.name} ({a.firma})" if len(auftraege) > 1 else m.name)
        for a in auftraege
        for m in pr.merkmale(con, pid, a.wofuer)
        if (a.id, m.id) in fehlt
    ]
    return _seite(
        request,
        "nachtrag",
        422 if fehler else 200,
        p=p,
        n=n,
        w=w,
        fehler=fehler,
        auftraege=[(a.id, f"{a.firma}{', ' + a.wofuer if a.wofuer else ''}") for a in auftraege],
        merkmale=merkmale,
        staende=list(pr.NACHTRAG.items()),
    )


def _nachtrag_speichern(request: Request, pid: int, n: Nachtrag | None, w: dict):
    db = request.app.state.db
    try:
        with db.schreiben() as con:
            _holen(con, Projekt, pid)
            if n:
                n = _holen(con, Nachtrag, n.id)
                formstand.abgleichen(w, _nachtragwerte(n), NACHTRAGFELDER)
            pr.nachtrag_speichern(con, pid, n, w, heute())
    except EingabeFehler as f:
        with db.lesen() as con:
            return _nachtrag(request, con, pid, n, w, str(f))
    hinweis(request, "Nachtrag gespeichert.")
    return _zu(f"/projekte/{pid}#nachtraege")


@router.get("/projekte/{pid:int}/nachtraege/neu")
def nachtrag_neu(request: Request, pid: int):
    with request.app.state.db.lesen() as con:
        return _nachtrag(request, con, pid, None)


@router.post("/projekte/{pid:int}/nachtraege/neu")
def nachtrag_anlegen(request: Request, pid: int, w: dict = Depends(eingaben)):
    return _nachtrag_speichern(request, pid, None, w)


@router.get("/projekte/nachtraege/{nr:int}")
def nachtrag(request: Request, nr: int):
    with request.app.state.db.lesen() as con:
        n = _holen(con, Nachtrag, nr)
        return _nachtrag(request, con, n.projekt_id, n)


@router.post("/projekte/nachtraege/{nr:int}")
def nachtrag_aendern(request: Request, nr: int, w: dict = Depends(eingaben)):
    with request.app.state.db.lesen() as con:
        n = _holen(con, Nachtrag, nr)
    return _nachtrag_speichern(request, n.projekt_id, n, w)


@router.post("/projekte/nachtraege/{nr:int}/{tun}")
def nachtrag_tun(request: Request, nr: int, tun: str):
    if tun != "entfernen" and tun not in pr.NACHTRAG:
        raise HTTPException(404)
    with request.app.state.db.schreiben() as con:
        n = _holen(con, Nachtrag, nr)
        if tun == "entfernen":
            pr.entfernen(con, Nachtrag, nr)
        else:
            pr.speichern(con, Nachtrag, nr, stand=tun)
    return _zu(f"/projekte/{n.projekt_id}#nachtraege")


# --- Abnahme und Gewährleistung ----------------------------------------------------------------


def _abnahme(request: Request, con, a: Angebot, w=None, fehler=""):
    w = w or formstand.mitgeben(vars(a), ABNAHMEFELDER)
    offen = [e for e in pr.alle(con, Eintrag, a.projekt_id) if e.offen]
    status, p = 422 if fehler else 200, _holen(con, Projekt, a.projekt_id)
    return _seite(request, "abnahme", status, p=p, a=a, w=w, fehler=fehler, maengel=offen)


@router.get("/projekte/abnahme/{aid:int}")
def abnahme(request: Request, aid: int):
    with request.app.state.db.lesen() as con:
        return _abnahme(request, con, _holen(con, Angebot, aid))


@router.post("/projekte/abnahme/{aid:int}")
def abnahme_speichern(request: Request, aid: int, w: dict = Depends(eingaben)):
    db = request.app.state.db
    try:
        with db.schreiben() as con:
            a = _holen(con, Angebot, aid)
            formstand.abgleichen(w, vars(a), ABNAHMEFELDER)
            pr.abnahme_speichern(con, a, w)
    except EingabeFehler as f:
        with db.lesen() as con:
            return _abnahme(request, con, a, w, str(f))
    hinweis(request, "Gespeichert.")
    return _zu(f"/projekte/{a.projekt_id}#abnahme")


@router.post("/projekte/abnahme/{aid:int}/gesehen")
def gewaehr_gesehen(request: Request, aid: int, w: dict = Depends(eingaben)):
    with request.app.state.db.schreiben() as con:
        a = _holen(con, Angebot, aid)
        pr.speichern(con, Angebot, aid, gewaehr_gesehen=w.get("wieder") != "1")
    return _erledigt(request, f"/projekte/{a.projekt_id}#abnahme")


# --- Unterlagen --------------------------------------------------------------------------------


def _mit_dokumenten(request: Request) -> None:
    with request.app.state.db.lesen() as con:
        if not mit_dokumenten(request, con):
            raise HTTPException(404)


akten = APIRouter(dependencies=[Depends(_mit_dokumenten)])


def _abgleich(request: Request, pid: int) -> str:
    """Nummern zu Hochgeladenem holen und Schlagwörter nachtragen. Liefert, was nicht ging."""
    state = request.app.state
    if (v := post._verbindung(request)) is None:
        return ""
    try:
        unterlagen.nachsehen(state, v, pid)
        unterlagen.kennzeichnen(state, v, pid)
    except DienstFehler as f:
        return str(f)
    return ""


def _unterlagen(request: Request, pid: int, q: str = "", fehler: str = "", w: dict | None = None):
    state, v = request.app.state, post._verbindung(request)
    with state.db.lesen() as con:
        _holen(con, Projekt, pid)
    stoerung = _abgleich(request, pid)
    q, treffer = " ".join(q.split())[:200], None
    if len(q) >= 2 and v:
        try:
            namen = post._namen(request, v)
            treffer = paperless.suchen(v, q, 1, namen, state.transport)
        except DienstFehler as f:
            stoerung = str(f)
    with state.db.lesen() as con:
        p, liste = _holen(con, Projekt, pid), pr.alle(con, Unterlage, pid)
        eingeordnet = {
            u.nr: e.betrag for u in liste if u.nr and (e := dokumente.eintrag(con, u.nr))
        }
        ctx = {
            "benutzt": unterlagen.benutzt(con, pid),
            "eingeordnet": eingeordnet,
            "basis": post._oeffnen(request, v),
        }
    return _seite(
        request,
        "unterlagen",
        422 if fehler else 200,
        p=p,
        q=q,
        treffer=treffer,
        gruppen=unterlagen.je_art(liste),
        eingang=[u for u in liste if u.nr is None],
        verknuepft={u.nr for u in liste},
        arten=list(unterlagen.ARTEN.items()),
        verbunden=v is not None,
        stoerung=stoerung,
        fehler=fehler,
        w=w or {},
        **ctx,
    )


@akten.get("/projekte/{pid:int}/unterlagen")
def unterlagen_seite(request: Request, pid: int, q: str = ""):
    return _unterlagen(request, pid, q)


@akten.post("/projekte/unterlagen")
def anhaengen(request: Request, w: dict = Depends(eingaben)):
    """Ein Dokument aus Paperless ans Projekt, von der Suche oder vom Dokument aus."""
    db = request.app.state.db
    zahlen = [w.get(k, "") for k in ("projekt", "nr")]
    if not all(z.isascii() and z.isdecimal() and int(z) < 2**31 for z in zahlen):
        raise HTTPException(422)
    pid, nr = map(int, zahlen)
    zurueck = f"/dokumente/{nr}" if w.get("von") == "dokument" else f"/projekte/{pid}/unterlagen"
    if w.get("q"):
        zurueck += "?" + urlencode({"q": w["q"][:200]})
    try:
        with db.lesen() as con:
            _holen(con, Projekt, pid)
        dok = post._dokument(request, nr)
        if dok is None:
            raise EingabeFehler("Dieses Dokument gibt es in Paperless nicht mehr.")
        with db.schreiben() as con:
            name = _holen(con, Projekt, pid).name
            unterlagen.anhaengen(con, pid, dok, w.get("art", ""))
    except (EingabeFehler, DienstFehler) as f:
        hinweis(request, str(f), "fehler")
        return _zu(zurueck)
    if stoerung := _abgleich(request, pid):
        hinweis(request, f"Verknüpft. Das Schlagwort fehlt noch: {stoerung}", "fehler")
    else:
        hinweis(request, f"„{dok.titel}“ gehört jetzt zu „{name}“.")
    return _zu(zurueck)


@akten.post("/projekte/hochladen/{pid:int}")
def hochladen(
    request: Request, pid: int, datei: UploadFile | None = File(None), w: dict = Depends(eingaben)
):
    state = request.app.state
    with state.db.lesen() as con:
        _holen(con, Projekt, pid)
    try:
        art = unterlagen.art_pruefen(w.get("art", ""))
        if datei is None or not datei.filename:
            raise EingabeFehler("Bitte eine Datei auswählen.")
        roh = datei.file.read(post.DATEI_MAX + 1)
        name, typ, inhalt = post._datei_pruefen(datei.filename, roh)
        titel = " ".join(w.get("titel", "").split())[:120]
        v = post._noetig(request)
        k = paperless.hochladen(v, name, typ, inhalt, titel, state.transport)
    except (EingabeFehler, DienstFehler) as f:
        return _unterlagen(request, pid, fehler=str(f), w=w)
    with state.db.schreiben() as con:
        _holen(con, Projekt, pid)
        unterlagen.geschickt(con, pid, k, art, titel or name.rsplit(".", 1)[0], heute())
    hinweis(request, "An Paperless geschickt.")
    return _zu(f"/projekte/{pid}/unterlagen")


@akten.post("/projekte/unterlagen/{uid:int}/{tun}")
def unterlage_tun(request: Request, uid: int, tun: str, w: dict = Depends(eingaben)):
    state = request.app.state
    if tun not in ("art", "loesen"):
        raise HTTPException(404)
    with state.db.lesen() as con:
        u = _holen(con, Unterlage, uid)
        p = _holen(con, Projekt, u.projekt_id)
    ziel = f"/projekte/{p.id}/unterlagen"
    if tun == "art":
        if w.get("art") not in unterlagen.ARTEN:
            raise HTTPException(422)
        with state.db.schreiben() as con:
            pr.speichern(con, Unterlage, uid, art=w["art"])
        return _zu(ziel)
    text, art = "Gelöst. In Paperless liegt das Dokument weiter.", "ok"
    if v := post._verbindung(request):
        try:
            unterlagen.kennzeichen_weg(state, v, p, u)
        except DienstFehler as f:
            text, art = f"Gelöst. Das Schlagwort hängt in Paperless noch daran: {f}", "fehler"
    with state.db.schreiben() as con:
        unterlagen.loesen(con, u)
    hinweis(request, text, art)
    return _zu(ziel)


@akten.post("/projekte/{pid:int}/kennzeichen")
def kennzeichen(request: Request, pid: int, w: dict = Depends(eingaben)):
    """Nur hier lässt sich einschalten, dass „Zuhause“ in Paperless etwas ergänzt."""
    name = "" if w.get("aus") == "1" else w.get("schlagwort", "")
    try:
        if w.get("aus") != "1" and not name.strip():
            raise EingabeFehler("Schlagwort: Bitte einen Namen eingeben.")
        with request.app.state.db.schreiben() as con:
            _holen(con, Projekt, pid)
            unterlagen.kennzeichnung_setzen(con, pid, name)
    except EingabeFehler as f:
        return _unterlagen(request, pid, fehler=str(f))
    if not name:
        hinweis(request, "Neue Unterlagen bekommen kein Schlagwort mehr. Vorhandene bleiben.")
    return _zu(f"/projekte/{pid}/unterlagen")


router.include_router(akten)


# --- Tagebuch ----------------------------------------------------------------------------------


def _tagebuch(request: Request, con, pid: int, w=None, fehler: str = ""):
    p, eintraege = _holen(con, Projekt, pid), pr.alle(con, Eintrag, pid)
    return _seite(
        request,
        "tagebuch",
        422 if fehler else 200,
        p=p,
        eintraege=eintraege,
        maengel=sorted((e for e in eintraege if e.offen), key=lambda e: e.frist or heute().max),
        fotos=tagebuch.fotos(con, pid),
        fotos_max=tagebuch.FOTOS_JE_EINTRAG,
        w=w or {"datum": heute().isoformat()},
        fehler=fehler,
    )


def _eintrag(request: Request, con, e: Eintrag, w=None, fehler: str = ""):
    w = w or {
        "datum": e.datum,
        "text": e.text,
        "mangel": "1" if e.mangel else "",
        "frist": e.frist or "",
    }
    return _seite(
        request,
        "eintrag",
        422 if fehler else 200,
        p=_holen(con, Projekt, e.projekt_id),
        e=e,
        fotos=tagebuch.fotos(con, e.projekt_id).get(e.id, []),
        fotos_max=tagebuch.FOTOS_JE_EINTRAG,
        w=w,
        fehler=fehler,
    )


@router.get("/projekte/{pid:int}/tagebuch")
def tagebuch_seite(request: Request, pid: int):
    with request.app.state.db.lesen() as con:
        return _tagebuch(request, con, pid)


@router.get("/projekte/eintraege/{eid:int}")
def eintrag(request: Request, eid: int):
    with request.app.state.db.lesen() as con:
        return _eintrag(request, con, _holen(con, Eintrag, eid))


def _bilder(dateien: list[UploadFile]) -> list[tuple[str, bytes]]:
    """Verkleinert und ohne Aufnahmeort, vor dem Schreiben, damit nichts halb gespeichert wird."""
    dateien = [d for d in dateien if d.size]
    if len(dateien) > tagebuch.FOTOS_JE_EINTRAG:
        raise EingabeFehler(f"Höchstens {tagebuch.FOTOS_JE_EINTRAG} Fotos je Eintrag.")
    try:
        return [foto.vom_handy(d.file.read(foto.DATEI_MAX + 1)) for d in dateien]
    except foto.KeinFoto as f:
        raise EingabeFehler(str(f)) from None


def _eintragen(con, pid: int, e: Eintrag | None, w: dict, bilder: list) -> None:
    hat = bool(bilder) or bool(e and tagebuch.fotos(con, pid).get(e.id))
    tagebuch.foto_platz(con, pid, e.id if e else None, len(bilder))
    nr = tagebuch.speichern(con, pid, e, w, heute(), mit_foto=hat)
    for art, inhalt in bilder:
        tagebuch.foto_dazu(con, nr, art, inhalt)


@router.post("/projekte/tagebuch/{pid:int}")
def eintrag_neu(
    request: Request,
    pid: int,
    fotos: list[UploadFile] = File([]),
    w: dict = Depends(eingaben),
):
    db = request.app.state.db
    with db.lesen() as con:
        _holen(con, Projekt, pid)
    try:
        bilder = _bilder(fotos)
        with db.schreiben() as con:
            _holen(con, Projekt, pid)
            _eintragen(con, pid, None, w, bilder)
    except EingabeFehler as f:
        with db.lesen() as con:
            return _tagebuch(request, con, pid, w, str(f))
    hinweis(request, "Mangel gemerkt." if w.get("mangel") == "1" else "Eintrag gespeichert.")
    return _zu(f"/projekte/{pid}/tagebuch")


@router.post("/projekte/tagebuch/eintrag/{eid:int}")
def eintrag_aendern(
    request: Request,
    eid: int,
    fotos: list[UploadFile] = File([]),
    w: dict = Depends(eingaben),
):
    db = request.app.state.db
    with db.lesen() as con:
        e = _holen(con, Eintrag, eid)
    try:
        bilder = _bilder(fotos)
        with db.schreiben() as con:
            _eintragen(con, e.projekt_id, _holen(con, Eintrag, eid), w, bilder)
    except EingabeFehler as f:
        with db.lesen() as con:
            return _eintrag(request, con, e, w, str(f))
    hinweis(request, "Gespeichert.")
    return _zu(f"/projekte/{e.projekt_id}/tagebuch#e-{eid}")


@router.post("/projekte/eintraege/{eid:int}/{tun}")
def eintrag_tun(request: Request, eid: int, tun: str):
    if tun not in ("erledigt", "offen", "entfernen"):
        raise HTTPException(404)
    with request.app.state.db.schreiben() as con:
        e = _holen(con, Eintrag, eid)
        if tun == "entfernen":
            pr.entfernen(con, Eintrag, eid)
        else:
            tagebuch.abhaken(con, e, tun == "erledigt", heute())
    anker = "" if tun == "entfernen" else f"#e-{eid}"
    return _erledigt(request, f"/projekte/{e.projekt_id}/tagebuch{anker}")


@router.get("/projekte/fotos/{fid:int}")
def bild(request: Request, fid: int):
    with request.app.state.db.lesen() as con:
        f = tagebuch.foto(con, fid)
    if f is None:
        raise HTTPException(404)
    kopf = {
        "Cache-Control": "private, max-age=31536000, immutable",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    }
    return Response(f["inhalt"], media_type=f["art"], headers=kopf)


@router.post("/projekte/fotos/{fid:int}/entfernen")
def bild_entfernen(request: Request, fid: int):
    with request.app.state.db.schreiben() as con:
        if (f := tagebuch.foto(con, fid)) is None:
            raise HTTPException(404)
        tagebuch.foto_entfernen(con, fid)
    hinweis(request, "Foto entfernt.")
    return _zu(f"/projekte/eintraege/{f['eintrag_id']}")
