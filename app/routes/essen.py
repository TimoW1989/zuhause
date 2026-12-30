"""Essen: Wochenplan, Rezepte, Rezept holen, Kochansicht und Einkauf."""

from __future__ import annotations

import secrets
from datetime import date, timedelta
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, Response

from app import einstellungen, essen, essen_kategorien, nachkauf, rezeptauftrag, rezeptpdf
from app import zutaten as zt
from app.dienste.abruf import DienstFehler
from app.einstellungen import EingabeFehler
from app.routes import haushalt
from app.routes.start import MONATE, WOCHENTAGE
from app.web import angemeldet, heute, hinweis, render

FELD_MAX = 200_000
ZURUECK_TAGE, VORAUS_TAGE = 35, 366
SEITE = 40  # so viele Rezepte zeigt die Liste auf einmal
SOFORT = 4  # so viele Vorschläge stehen gleich da
OHNE = "ohne"  # statt der Nummer einer Kategorie
FILTER = {
    "": "Alle",
    "kurz": f"Bis {essen.KURZ_MINUTEN} Minuten",
    "lange": "Lange nicht gekocht",
    "vegetarisch": "Vegetarisch",
}


def _eingeschaltet(request: Request) -> None:
    state = request.app.state
    with state.db.lesen() as con:
        if "essen" not in einstellungen.aktive_bereiche(con, state.bereiche):
            raise HTTPException(404)


async def eingaben(request: Request) -> dict[str, str]:
    """Nichts wird still gekürzt: Eine lange Anleitung meldet `essen.pruefen`."""
    form = await request.form()
    return {k: w[:FELD_MAX] for k, w in form.items() if isinstance(w, str)}


router = APIRouter(dependencies=[Depends(angemeldet), Depends(_eingeschaltet)])


def _ctx() -> dict:
    tag = heute()
    return {
        "heute": tag,
        "zuletzt": lambda t: essen.zuletzt_text(t, tag),
        "tagname": lambda t: _tagname(t, tag),
        "quelle": lambda link: (urlsplit(link).hostname or "").removeprefix("www."),
    }


def _tagname(tag: date, jetzt: date) -> str:
    if tag == jetzt:
        return "Heute"
    if tag == jetzt + timedelta(days=1):
        return "Morgen"
    return f"{WOCHENTAGE[tag.weekday()]}, {tag.day}. {MONATE[tag.month - 1]}"


def _seite(request: Request, vorlage: str, status: int = 200, reiter: str = "rezepte", **ctx):
    ctx = _ctx() | {"reiter": reiter, "pfad": "/essen"} | ctx
    return render(request, f"essen/{vorlage}.html", status, **ctx)


def _teil(request: Request, vorlage: str, **ctx):
    return render(request, f"teile/{vorlage}.html", **_ctx(), **ctx)


def _zu(ziel: str) -> RedirectResponse:
    return RedirectResponse(ziel, status_code=303)


def _tag(roh: str) -> date:
    try:
        tag = date.fromisoformat(roh)
    except ValueError:
        raise HTTPException(404) from None
    if not -ZURUECK_TAGE <= (tag - heute()).days <= VORAUS_TAGE:
        raise HTTPException(404, "So weit reicht der Plan nicht.")
    return tag


def _woche(roh: str) -> date:
    """Der Montag dazu. Unsinn und zu weit Entferntes zeigt die laufende Woche."""
    try:
        return essen.montag(_tag(roh)) if roh else essen.montag(heute())
    except HTTPException:
        return essen.montag(heute())


def _zur_woche(montag: date, seite: str = "/essen") -> str:
    return seite if montag == essen.montag(heute()) else f"{seite}?ab={montag}"


def _zahl(roh: str) -> int | None:
    return int(roh) if roh.isascii() and roh.isdigit() and len(roh) < 5 else None


def _nummer(roh: str) -> int:
    if not (roh.isascii() and roh.isdigit() and len(roh) < 19):
        raise HTTPException(422)
    return int(roh)


def _rezept(con, rid: int) -> essen.Rezept:
    if (r := essen.rezept(con, rid, heute())) is None:
        raise HTTPException(404, "Dieses Rezept gibt es nicht mehr.")
    return r


# --- Woche -------------------------------------------------------------------------------------


@router.get("/essen")
def woche(request: Request, ab: str = ""):
    jetzt, montag = heute(), _woche(ab)
    diese = essen.montag(jetzt)
    with request.app.state.db.lesen() as con:
        plan = essen.plan(con, montag, montag + timedelta(days=6), jetzt)
        dazu = essen.dazu(con, montag, montag + timedelta(days=6), jetzt)
        artikel = [z for z in essen.einkauf(con, montag, jetzt) if z.an and not z.fertig]
        leer = not con.execute("SELECT 1 FROM essen_rezept LIMIT 1").fetchone()
    abstand = (montag - diese).days // 7
    return _seite(
        request,
        "woche",
        reiter="woche",
        titel={0: "Essen diese Woche", 1: "Essen nächste Woche", -1: "Essen letzte Woche"}.get(
            abstand, f"Essen ab {montag.day}. {MONATE[montag.month - 1]}"
        ),
        tage=[
            {"tag": t, "kurz": essen.TAGE[t.weekday()], "g": plan.get(t), "dazu": dazu.get(t, [])}
            for t in (montag + timedelta(days=i) for i in range(7))
        ],
        artikel=len(artikel),
        geplant=any(g.rezept and t >= jetzt for t, g in plan.items())
        or any(t >= jetzt for t in dazu),
        leer=leer,
        davor=montag - timedelta(days=7) if abstand > -ZURUECK_TAGE // 7 + 1 else None,
        danach=montag + timedelta(days=7) if abstand < 8 else None,
        diese=abstand == 0,
        einkauf=_zur_woche(montag, "/essen/einkauf"),
    )


def _tag_inhalt(request: Request, tag: date, fehler: str = "", q: str = "") -> dict:
    q = " ".join(q.split())[:100]
    with request.app.state.db.lesen() as con:
        g = essen.gericht(con, tag, heute())
        dazu = essen.dazu(con, tag, tag, heute()).get(tag, [])
        frei = [r for r in essen.vorschlaege(con, tag, heute()) if r.fuer_die_woche]
        geplant = essen.tage_im_plan(con, tag, heute())
        alle = essen.rezepte(con, heute())
    hier = {x.rezept.id for x in (*dazu, g) if x and x.rezept}
    andere = [r for r in alle if not r.fuer_die_woche and r.id not in hier]
    # Reste oder Lieblingsessen: Was die Woche schon einmal hat, steht weiter hinten mit dabei
    noch_einmal = [r for r in alle if r.fuer_die_woche and r.id in geplant and r.id not in hier]
    weitere = [*frei[SOFORT:], *noch_einmal]
    treffer = essen.filtern(alle, heute(), "", q) if q else []
    return {
        "q": q,
        "suchen": len(alle) > SOFORT,
        "treffer": treffer[:SEITE],
        "treffer_mehr": len(treffer) - SEITE,
        "hier": hier,
        "geplant": geplant,
        "wochentage": lambda ts: essen.aufzaehlen([WOCHENTAGE[t.weekday()] for t in ts]),
        "dazu": dazu,
        "andere": andere,
        "tag": tag,
        "gericht": g,
        "sofort": frei[:SOFORT],
        "weitere": sorted(weitere, key=lambda r: r.name.casefold()),
        "kein_kochen": essen.KEIN_KOCHEN,
        "fehler": fehler,
    }


@router.get("/essen/tag/{tag}")
def tag_seite(request: Request, tag: str, q: str = ""):
    return _seite(request, "tag", reiter="woche", **_tag_inhalt(request, _tag(tag), q=q))


@router.get("/teile/essen/tag/{tag}")
def tag_teil(request: Request, tag: str, q: str = ""):
    return _teil(request, "essen_tag", blatt=True, **_tag_inhalt(request, _tag(tag), q=q))


@router.post("/essen/tag/{tag}")
def tag_planen(request: Request, tag: str, w: dict = Depends(eingaben)):
    """Ein Rezept, ein eigener Eintrag, eine andere Menge oder wieder frei. Mit `dazu` kommt das
    Rezept neben das Gericht des Tages."""
    t, rezept = _tag(tag), w.get("rezept", "")
    try:
        with request.app.state.db.schreiben() as con:
            if "leer" in w:
                essen.leeren(con, t)
            elif rezept:
                r = _rezept(con, _nummer(rezept))
                menge = r.begrenzt(_zahl(w.get("portionen", "")))
                if w.get("dazu") == "1":
                    essen.dazu_planen(con, t, r.id, menge)
                else:
                    essen.planen(con, t, r.id, menge)
            elif w.get("dazu_leer"):
                essen.dazu_leeren(con, t, _nummer(w["dazu_leer"]))
            else:
                essen.planen(con, t, text=w.get("text", ""))
    except EingabeFehler as f:
        return _seite(request, "tag", 422, reiter="woche", **_tag_inhalt(request, t, str(f)))
    return _zu(_zur_woche(essen.montag(t)))


@router.get("/teile/essen")
def kachel(request: Request):
    tag = heute()
    with request.app.state.db.lesen() as con:
        plan = essen.plan(con, tag, tag + timedelta(days=1), tag)
        dazu = essen.dazu(con, tag, tag, tag).get(tag, [])
        leer = not con.execute("SELECT 1 FROM essen_rezept LIMIT 1").fetchone()
    morgen = plan.get(tag + timedelta(days=1))
    return _teil(request, "essen", g=plan.get(tag), dazu=dazu, morgen=morgen, leer=leer)


# --- Rezepte -----------------------------------------------------------------------------------


@router.get("/essen/rezepte")
def rezepte(request: Request, q: str = "", filter: str = "", kategorie: str = "", bis: str = ""):
    a = auswahl(request, q, filter, kategorie)
    with request.app.state.db.lesen() as con:
        entwuerfe = rezeptauftrag.offene(con)
    anzahl = max(_zahl(bis) or SEITE, SEITE)
    return _seite(
        request,
        "rezepte",
        entwuerfe=entwuerfe,
        filter=FILTER,
        zeigen=a["rezepte"][:anzahl],
        weitere=len(a["rezepte"]) - anzahl,
        bis=anzahl + SEITE,
        **a,
    )


def auswahl(request: Request, q: str, filter: str, kategorie: str) -> dict:
    """Suche, Filter und Kategorie zusammen, auch für das Rezeptheft. Die Anzahl je Kategorie
    zählt, was nach Suche und Filter übrig ist."""
    text, wahl = " ".join(q.split())[:100], filter if filter in FILTER else ""
    with request.app.state.db.lesen() as con:
        alle = essen.rezepte(con, heute())
        kategorien = essen_kategorien.alle(con)
    benutzt = {k.id for r in alle for k in r.kategorien}
    passend = essen.filtern(alle, heute(), wahl, text)
    ids = {str(k.id) for k in kategorien} | {OHNE}
    kat = kategorie if kategorie in ids else ""

    def drin(r: essen.Rezept, k: str) -> bool:
        return not r.kategorien if k == OHNE else k in {str(x.id) for x in r.kategorien}

    def adresse(pfad: str = "/essen/rezepte", **anders) -> str:
        werte = {"kategorie": kat, "filter": wahl, "q": text, **anders}
        teile = urlencode({k: w for k, w in werte.items() if w})
        return f"{pfad}?{teile}" if teile else pfad

    reihe = [(str(k.id), k.name) for k in kategorien if k.id in benutzt or str(k.id) == kat]
    if any(not r.kategorien for r in alle) or kat == OHNE:
        reihe.append((OHNE, "Ohne Kategorie"))
    return {
        "q": text,
        "wahl": wahl,
        "kat": kat,
        "kat_name": dict(reihe).get(kat, ""),
        "kategorien": [("", "Alle", len(passend))]
        + [(k, n, sum(drin(r, k) for r in passend)) for k, n in reihe],
        "rezepte": [r for r in passend if drin(r, kat)] if kat else passend,
        "ohne_kategorie": sum(not r.kategorien for r in alle),
        "leer": not alle,
        "adresse": adresse,
    }


def _formular(request: Request, r=None, x=None, werte=None, fehler: str = "", gleich=None):
    """Neu, ändern oder einen geholten Entwurf (`x`) von Hand fertig machen."""
    with request.app.state.db.lesen() as con:
        kategorien = essen_kategorien.alle(con)
    if werte is None and r:
        werte = {**vars(r), "vegetarisch": "1" if r.vegetarisch else ""}
        werte |= {f"k-{k.id}": "1" for k in r.kategorien}
    elif werte is None and x:
        f = x.fund
        werte = {"link": x.link, "portionen": "" if f else essen.NORMAL}
        if f:
            werte |= {
                "name": f.name,
                "minuten": f.minuten,
                "zutaten": "\n".join(f.zutaten),
                "anleitung": "\n".join(f.schritte),
                "vegetarisch": "1" if f.vegetarisch else "",
                **_menge_vorschlag(f),
                **{f"k-{k.id}": "1" for k in _kategorie_vorschlag(f, kategorien)},
            }
    werte = {"portionen": essen.NORMAL} if werte is None else werte
    status = 422 if fehler or gleich else 200
    mehr = {"kategorien": kategorien, "werte": werte, "fehler": fehler, "gleich": gleich}
    return _seite(request, "formular", status, r=r, x=x, **mehr)


def _menge_vorschlag(f) -> dict:
    """Portionen oder „1 Blech“, wie es dort steht."""
    if f.portionen:
        return {"portionen": f.portionen, "einheit": ""}
    zahl, einheit = essen.menge_lesen(f.portionen_text) or ("", "")
    return {"portionen": zahl, "einheit": einheit}


def _kategorie_vorschlag(f, kategorien) -> list[essen_kategorien.Kategorie]:
    return essen_kategorien.vorschlagen(f.name, kategorien, f.gattung, f.stichworte)


def _entwurf(con, roh: str) -> rezeptauftrag.Import | None:
    if not (roh.isascii() and roh.isdigit() and len(roh) < 19):
        return None
    return rezeptauftrag.holen(con, int(roh))


def _gleiches(con, werte: dict, w: dict):
    """Ein Rezept, das es schon gibt, solange niemand „Trotzdem speichern“ getippt hat."""
    return None if w.get("trotzdem") == "1" else essen.gibt_es(con, werte["name"], werte["link"])


def _speichern(con, werte: dict, w: dict, x: rezeptauftrag.Import | None) -> int:
    """Legt das Rezept an, nimmt das Bild des Entwurfs mit und räumt den Entwurf weg."""
    rid = essen.speichern(con, None, werte)
    essen_kategorien.zuordnen(con, rid, essen_kategorien.aus_formular(w))
    if x:
        if b := rezeptauftrag.bild(con, x.id):
            essen.bild_setzen(con, rid, secrets.token_hex(4), *b)
        rezeptauftrag.verwerfen(con, x.id)
    return rid


@router.get("/essen/rezepte/neu")
def neu(request: Request, entwurf: str = ""):
    with request.app.state.db.lesen() as con:
        x = _entwurf(con, entwurf)
    return _formular(request, x=x)


@router.post("/essen/rezepte/neu")
def anlegen(request: Request, w: dict = Depends(eingaben)):
    with request.app.state.db.schreiben() as con:
        x, fehler, gleich, rid = _entwurf(con, w.get("entwurf", "")), "", None, None
        if x or not w.get("entwurf"):  # sonst hat ihn ein zweiter Tipp schon gespeichert
            try:
                werte = essen.pruefen(w)
                gleich = _gleiches(con, werte, w)
                rid = None if gleich else _speichern(con, werte, w, x)
            except EingabeFehler as f:
                fehler = str(f)
    if fehler or gleich:
        return _formular(request, x=x, werte=w, fehler=fehler, gleich=gleich)
    if rid is None:
        return _zu("/essen/rezepte")
    hinweis(request, "Rezept gespeichert.")
    return _zu(f"/essen/rezepte/{rid}")


@router.get("/essen/rezepte/{rid}")
def rezept(request: Request, rid: int, p: str = ""):
    with request.app.state.db.lesen() as con:
        r = _rezept(con, rid)
    p = r.begrenzt(_zahl(p))
    weniger, mehr = (p - 1) // r.schritt * r.schritt, (p // r.schritt + 1) * r.schritt
    datei = rezeptpdf.dateiname(r.name)
    return _seite(
        request, "rezept", r=r, p=p, zutaten=r.fuer(p), weniger=weniger, mehr=mehr, datei=datei
    )


@router.get("/essen/rezepte/{rid}/bearbeiten")
def bearbeiten(request: Request, rid: int):
    with request.app.state.db.lesen() as con:
        return _formular(request, _rezept(con, rid))


@router.post("/essen/rezepte/{rid}/bearbeiten")
def aendern(request: Request, rid: int, w: dict = Depends(eingaben)):
    fehler = ""
    with request.app.state.db.schreiben() as con:
        r = _rezept(con, rid)
        try:
            essen.speichern(con, rid, essen.pruefen(w))
            essen_kategorien.zuordnen(con, rid, essen_kategorien.aus_formular(w))
            if w.get("ohne_bild") == "1":
                essen.bild_entfernen(con, rid)
        except EingabeFehler as f:
            fehler = str(f)
    if fehler:
        return _formular(request, r, werte=w, fehler=fehler)
    hinweis(request, "Gespeichert.")
    return _zu(f"/essen/rezepte/{rid}")


@router.post("/essen/rezepte/{rid}/entfernen")
def entfernen(request: Request, rid: int):
    with request.app.state.db.schreiben() as con:
        _rezept(con, rid)
        essen.loeschen(con, rid)
    hinweis(request, "Rezept gelöscht.")
    return _zu("/essen/rezepte")


@router.get("/essen/rezepte/{rid}/planen")
def planen_seite(request: Request, rid: int, p: str = ""):
    return _seite(request, "planen", **_planen(request, rid, p))


@router.get("/teile/essen/rezepte/{rid}/planen")
def planen_teil(request: Request, rid: int, p: str = ""):
    return _teil(request, "essen_planen", **_planen(request, rid, p))


def _planen(request: Request, rid: int, p: str) -> dict:
    """Diese und die nächste Woche, ab heute."""
    jetzt = heute()
    ende = essen.montag(jetzt) + timedelta(days=13)
    with request.app.state.db.lesen() as con:
        r, plan = _rezept(con, rid), essen.plan(con, jetzt, ende, jetzt)
        dazu = essen.dazu(con, jetzt, ende, jetzt)
    tage = [jetzt + timedelta(days=i) for i in range((ende - jetzt).days + 1)]
    return {
        "r": r,
        "p": r.begrenzt(_zahl(p)),
        "tage": [(t, plan.get(t), dazu.get(t, [])) for t in tage],
    }


@router.get("/essen/rezepte/{rid}/kochen")
def kochen(request: Request, rid: int, p: str = ""):
    with request.app.state.db.lesen() as con:
        r = _rezept(con, rid)
    p = r.begrenzt(_zahl(p))
    zutaten, schritte, titel = r.fuer(p), [], ""
    for s in r.schritte:
        if s.endswith(":") and len(s) < 80:  # Überschrift für die folgenden Schritte
            titel = s[:-1]
            continue
        schritte.append(
            {
                "titel": titel,
                "text": s,
                "dauern": zt.dauern(s)[:3],
                "zutaten": essen.gebraucht(s, zutaten),
            }
        )
    return _seite(request, "kochen", r=r, p=p, zutaten=zutaten, schritte=schritte, einrichtung=True)


def _bild(art: str, inhalt: bytes) -> Response:
    kopf = {
        "Cache-Control": "private, max-age=31536000, immutable",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    }
    return Response(inhalt, media_type=art, headers=kopf)


@router.get("/essen/rezepte/{rid}/bild")
def rezeptbild(request: Request, rid: int):
    with request.app.state.db.lesen() as con:
        b = essen.bild(con, rid)
    if b is None:
        raise HTTPException(404)
    return _bild(b["art"], b["inhalt"])


# --- Rezept holen --------------------------------------------------------------------------------


def _holen_seite(request: Request, status: int = 200, fehler: str = "", wo: str = "", eingabe=""):
    state = request.app.state
    with state.db.lesen() as con:
        verbunden, uebrig = rezeptauftrag.moeglich(con, state.settings.secret_key)
        entwuerfe = rezeptauftrag.offene(con)
    return _seite(
        request,
        "holen",
        status,
        entwuerfe=entwuerfe,
        modell=verbunden,
        uebrig=uebrig,
        fehler=fehler,
        wo=wo,
        eingabe=eingabe,
    )


@router.get("/essen/holen")
def holen(request: Request):
    return _holen_seite(request)


@router.post("/essen/holen")
def holen_link(request: Request, w: dict = Depends(eingaben)):
    link = w.get("link", "")
    try:
        iid = rezeptauftrag.von_seite(request.app.state, link)
    except EingabeFehler as f:
        return _holen_seite(request, 422, str(f), "link", link[:500])
    return _zu(f"/essen/holen/{iid}")


@router.post("/essen/holen/text")
def holen_text(request: Request, w: dict = Depends(eingaben)):
    text = w.get("text", "")
    try:
        iid = rezeptauftrag.aus_text(request.app.state, text)
    except EingabeFehler as f:
        return _holen_seite(request, 422, str(f), "text", text[:20_000])
    return _zu(f"/essen/holen/{iid}")


@router.post("/essen/holen/foto")
def holen_foto(request: Request, foto: UploadFile | None = File(None)):
    try:
        inhalt = foto.file.read(rezeptauftrag.FOTO_MAX + 1) if foto else b""
        if not inhalt:
            raise EingabeFehler("Bitte ein Foto auswählen.")
        iid = rezeptauftrag.vom_foto(request.app.state, inhalt)
    except EingabeFehler as f:
        return _holen_seite(request, 422, str(f), "foto")
    return _zu(f"/essen/holen/{iid}")


def _entwurf_inhalt(request: Request, iid: int, fehler: str = "") -> dict:
    state = request.app.state
    with state.db.lesen() as con:
        x = rezeptauftrag.holen(con, iid)
        if x is None:
            raise HTTPException(404, "Diesen Entwurf gibt es nicht mehr.")
        verbunden, uebrig = rezeptauftrag.moeglich(con, state.settings.secret_key)
        kategorien = essen_kategorien.alle(con)
        gleich = essen.gibt_es(con, x.fund.name, x.link) if x.fund else None
    ctx = {"x": x, "modell": verbunden, "uebrig": uebrig, "meldung": fehler, "gleich": gleich}
    if f := x.fund:
        passend = _kategorie_vorschlag(f, kategorien)
        original = any(k.original for k in passend)  # Gebackenes bleibt, wie es dort steht
        p = 0 if not f.portionen else f.portionen if original else essen.NORMAL
        faktor = p / f.portionen if f.portionen else 1
        gelesen = [zt.lesen(z) for z in f.zutaten]
        ctx |= {
            "fund": f,
            "p": p,
            "kategorien": kategorien,
            "werte": {f"k-{k.id}": "1" for k in passend} | _menge_vorschlag(f),
            "zutaten": [(z.mal(faktor), z) for z in gelesen],
            "befund": rezeptauftrag.vergleichen(f, x.text) if x.modell and x.text else None,
        }
    return ctx


@router.get("/essen/holen/{iid}")
def entwurf(request: Request, iid: int):
    return _seite(request, "entwurf", **_entwurf_inhalt(request, iid))


@router.get("/teile/essen/holen/{iid}")
def entwurf_teil(request: Request, iid: int):
    return _teil(request, "essen_entwurf", **_entwurf_inhalt(request, iid))


@router.post("/essen/holen/{iid}/lesen")
def entwurf_lesen(request: Request, iid: int):
    """Der Tipp, der eine Anfrage an das Sprachmodell auslöst."""
    try:
        rezeptauftrag.seite_lesen_lassen(request.app.state, iid)
    except EingabeFehler as f:
        return _seite(request, "entwurf", 422, **_entwurf_inhalt(request, iid, str(f)))
    return _zu(f"/essen/holen/{iid}")


@router.post("/essen/holen/{iid}/speichern")
def entwurf_speichern(request: Request, iid: int, w: dict = Depends(eingaben)):
    fehler, rid = "", None
    with request.app.state.db.schreiben() as con:
        x = rezeptauftrag.holen(con, iid)
        if x and (f := x.fund):
            felder = {
                "name": f.name,
                "portionen": str(f.portionen or w.get("portionen", "")),
                "einheit": "" if f.portionen else w.get("einheit", ""),
                "minuten": str(f.minuten or ""),
                "vegetarisch": w.get("vegetarisch", ""),
                "zutaten": "\n".join(f.zutaten),
                "anleitung": "\n".join(f.schritte),
                "link": x.link,
            }
            try:
                werte = essen.pruefen(felder)
                if gleich := _gleiches(con, werte, w):
                    raise EingabeFehler(f"„{gleich['name']}“ gibt es schon.")
                rid = _speichern(con, werte, w, x)
            except EingabeFehler as e:
                fehler = str(e)
    if fehler:
        return _seite(request, "entwurf", 422, **_entwurf_inhalt(request, iid, fehler))
    if rid is None:  # schon gespeichert oder verworfen
        return _zu("/essen/rezepte")
    hinweis(request, "Rezept gespeichert.")
    return _zu(f"/essen/rezepte/{rid}")


@router.post("/essen/holen/{iid}/verwerfen")
def entwurf_verwerfen(request: Request, iid: int, w: dict = Depends(eingaben)):
    with request.app.state.db.schreiben() as con:
        rezeptauftrag.verwerfen(con, iid)
    return _zu("/essen/rezepte" if w.get("von") == "rezepte" else "/essen/holen")


@router.get("/essen/holen/{iid}/bild")
def entwurf_bild(request: Request, iid: int):
    with request.app.state.db.lesen() as con:
        b = rezeptauftrag.bild(con, iid)
    if b is None:
        raise HTTPException(404)
    return _bild(*b)


# --- Einkauf -------------------------------------------------------------------------------------


def _einkauf(request: Request, montag: date) -> dict:
    state = request.app.state
    with state.db.lesen() as con:
        zeilen = essen.einkauf(con, montag, heute())
        aktive = einstellungen.aktive_bereiche(con, state.bereiche)
        ziel = einstellungen.lesen(con, "essen_liste", "")
    listen, zuletzt = haushalt._listen(request)
    offen = [z for z in zeilen if not z.fertig]
    return {
        "montag": montag,
        "diese": montag == essen.montag(heute()),
        "naechste": essen.montag(heute()) + timedelta(days=7),
        "gruppen": [
            (name, [z for z in offen if z.abteilung == k]) for k, name in zt.ABTEILUNGEN.items()
        ],
        "offen": offen,
        "fertig": [z for z in zeilen if z.fertig],
        "anzahl": sum(z.an for z in offen),
        "verbunden": haushalt._verbindung(request) is not None,
        "listen": sorted(listen, key=lambda x: x["kennung"] != (ziel or zuletzt)),
        "haushalt": "haushalt" in aktive,
    }


@router.get("/essen/einkauf")
def einkauf(request: Request, ab: str = ""):
    return _seite(request, "einkauf", reiter="einkauf", **_einkauf(request, _woche(ab)))


@router.post("/essen/einkauf/setzen")
def einkauf_setzen(request: Request, w: dict = Depends(eingaben)):
    """Abwählen, was schon da ist, wieder ankreuzen oder Verschicktes noch einmal anbieten."""
    montag, zutat = _woche(w.get("woche", "")), w.get("zutat", "")
    with request.app.state.db.schreiben() as con:
        if zutat in {z.schluessel for z in essen.einkauf(con, montag, heute())}:
            if w.get("wieder") == "1":
                essen.wieder_anbieten(con, montag, zutat)
            else:
                essen.auswaehlen(con, montag, zutat, w.get("an") == "1")
    if "hx-request" in request.headers:
        return _teil(request, "essen_einkauf", **_einkauf(request, montag))
    return _zu(_zur_woche(montag, "/essen/einkauf"))


@router.post("/essen/einkauf/schicken")
def einkauf_schicken(request: Request, w: dict = Depends(eingaben)):
    state, montag = request.app.state, _woche(w.get("woche", ""))
    zurueck = _zu(_zur_woche(montag, "/essen/einkauf"))
    v, listen = haushalt._verbindung(request), haushalt._listen(request)[0]
    ziel = next((x for x in listen if x["kennung"] == w.get("liste")), None)
    if v is None or ziel is None:
        hinweis(request, "Bitte zuerst eine Einkaufsliste auswählen.", "fehler")
        return zurueck
    liste, name = ziel["kennung"], ziel["name"]
    try:
        weg = nachkauf.Lieferung(state.db, v, liste, montag, state.transport)
        anzahl = essen.verschicken(state.db, montag, heute(), weg.schicken, weg.steht_schon)
        weg.abschliessen()
    except essen.Abgebrochen as e:
        weit = f" {e.geschafft} von {e.alle} Artikeln sind angekommen." if e.geschafft else ""
        text = f"{e}{weit} Der Rest steht noch hier, du kannst es gleich noch einmal versuchen."
        hinweis(request, text, "fehler")
    except DienstFehler as e:
        hinweis(request, f"{e} Es wurde nichts verschickt.", "fehler")
    else:
        with state.db.schreiben() as con:
            einstellungen.setzen(con, "essen_liste", liste)
        satz = "Ein Artikel steht" if anzahl == 1 else f"{anzahl} Artikel stehen"
        leer = f"Es war nichts mehr zu schicken, alles steht schon auf der Liste {name}."
        hinweis(request, f"{satz} jetzt auf der Liste {name}." if anzahl else leer)
    state.speicher.vergessen(("einkauf", v.adresse, *(x["kennung"] for x in listen)))
    return zurueck
