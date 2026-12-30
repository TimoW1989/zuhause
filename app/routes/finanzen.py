"""Finanzen: alles unter `/finanzen`, hinter dem zweiten Schloss aus app/schutz.py."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, Response

from app import dokumente, finanzen, geld
from app import finanzen_rechnen as rechnen
from app import finanzen_umsaetze as umsaetze
from app.einstellungen import EingabeFehler
from app.finanzen import MONATSNAMEN, monat_text, tag_text
from app.schutz import offen
from app.web import heute, hinweis, render, templates

router = APIRouter(prefix="/finanzen", dependencies=[Depends(offen)])
templates.env.filters |= {
    "euro": geld.euro,
    "euro_rund": geld.euro_rund,
    "eingabe": geld.eingabe,
    "prozent": geld.prozent_text,
    "tag": tag_text,
    "kurztag": finanzen.tag_kurz,
    "monat": monat_text,
}
SEITEN = (
    ("", "Übersicht"),
    ("budget", "Budget"),
    ("vertraege", "Verträge"),
    ("ziele", "Sparziele"),
    ("kredit", "Kredit"),
    ("vermoegen", "Vermögen"),
)
BREITE, HOEHE = 600, 200  # der Diagramme


async def _formular(request: Request) -> dict[str, str]:
    return {k: w for k, w in (await request.form()).items() if isinstance(w, str)}


Formular = Depends(_formular)


def _seite(request: Request, vorlage: str, seite: str, status: int = 200, **ctx):
    ctx.setdefault("fehler", None)
    ctx.setdefault("auffrischen", False)
    return render(
        request,
        f"finanzen/{vorlage}.html",
        status,
        pfad="/finanzen",
        seite=seite,
        seiten=SEITEN,
        heute=heute(),
        rhythmuswahl=[(k, name) for k, (name, _) in rechnen.RHYTHMEN.items()],
        **ctx,
    )


def _zurueck(seite: str = "") -> RedirectResponse:
    return RedirectResponse(f"/finanzen/{seite}".rstrip("/"), status_code=303)


def _lesen(request: Request):
    return request.app.state.db.lesen()


def _schreiben(request: Request):
    return request.app.state.db.schreiben()


def _finden(liste, nr: int):
    treffer = next((x for x in liste if x.id == nr), None)
    if treffer is None:
        raise HTTPException(404)
    return treffer


def _kurve(punkte: list[tuple[int, int]], xmax: int, ymin: int, ymax: int) -> str:
    """SVG-Pfad durch die Punkte, `y` wächst nach oben."""
    hoehe = max(ymax - ymin, 1)
    return "M" + "L".join(
        f"{x * BREITE / max(xmax, 1):.1f} {HOEHE - (y - ymin) * HOEHE / hoehe:.1f}"
        for x, y in punkte
    )


# --- Übersicht -----------------------------------------------------------------------------------


def _lage(con, tag: date) -> dict:
    """Alles, was Übersicht und Sparziele brauchen."""
    posten, kredite = finanzen.posten(con), finanzen.kredite(con)
    stand = finanzen.budgetstand(con, tag)
    budget = sum(g["budget"] for g in stand)
    monate = rechnen.vorschau(posten, kredite, budget, tag)
    r, m = rechnen.ruecklage(posten, kredite, monate, tag), monate[0]
    frei = rechnen.normaler_monat(posten, m, r)
    return {
        "posten": posten,
        "monate": monate,
        "ruecklage": r,
        "diesmal": rechnen.Diesmal(
            m.einnahmen,
            m.regelmaessig,
            r.monatlich,
            sum(z.betrag for z in m.einmalig),
            sum(max(g["budget"], g["aus"]) for g in stand),
        ),
        "frei": frei,
        "aussichten": rechnen.aussichten(finanzen.ziele(con), frei, tag),
        "hat_einnahmen": any(p.einnahme for p in posten),
        "leer": not posten and not kredite,
    }


def _saeulen(monate: list[rechnen.Monat]) -> list[dict]:
    """Zwei gestapelte Teile je Monat und die Höhe der Einnahmen, auf 100 gerechnet."""
    hoechster = max(1, *(max(m.ausgaben, m.einnahmen) for m in monate))
    ergebnis = []
    for m in monate:
        unten = (m.regelmaessig + m.budget) * 100 / hoechster
        ergebnis.append(
            {
                "m": m,
                "kurz": MONATSNAMEN[m.beginn.month - 1][:3],
                "unten": round(unten, 1),
                "extra": round(m.extra * 100 / hoechster, 1),
                "einnahmen": round(m.einnahmen * 100 / hoechster, 1),
            }
        )
    return ergebnis


@router.get("")
def uebersicht(request: Request):
    tag = heute()
    with _lesen(request) as con:
        lage = _lage(con, tag)
        steht_an = finanzen.steht_an(con, tag)
    raten = sum(a.rate or 0 for a in lage["aussichten"])
    return _seite(
        request,
        "uebersicht",
        "",
        auffrischen=True,
        saeulen=_saeulen(lage["monate"]),
        steht_an=steht_an,
        sparraten=raten,
        **lage,
    )


# --- Budget --------------------------------------------------------------------------------------


def _budgetseite(request: Request, monat: date, status: int = 200, **ctx):
    tag = heute()
    with _lesen(request) as con:
        stand = finanzen.budgetstand(con, monat)
        ausgaben = finanzen.ausgaben(con, monat)
    letzter = geld.monatsende(monat)
    return _seite(
        request,
        "budget",
        "budget",
        status,
        monat=monat,
        davor=f"{geld.monatsanfang(monat, -1):%Y-%m}",
        danach=f"{geld.monatsanfang(monat, 1):%Y-%m}" if letzter < tag else None,
        dieser=monat == geld.monatsanfang(tag),
        tage=(letzter - tag).days + 1,
        stand=stand,
        budget=sum(g["budget"] for g in stand),
        aus=sum(g["aus"] for g in stand),
        ausgaben=ausgaben,
        gruppen=finanzen.BUDGETGRUPPEN,
        **{"f": {}, "fehler_budget": None, **ctx},
    )


@router.get("/budget")
def budget(request: Request, monat: str = ""):
    try:
        gewaehlt = date.fromisoformat(f"{monat}-01") if monat else geld.monatsanfang(heute())
    except ValueError:
        raise HTTPException(404) from None
    if not 1990 <= gewaehlt.year <= 2100:
        raise HTTPException(404)
    return _budgetseite(request, gewaehlt, auffrischen=True)


@router.post("/budget/ausgabe")
def ausgabe_eintragen(request: Request, f: dict = Formular):
    tag = heute()
    try:
        with _schreiben(request) as con:
            a = finanzen.ausgabe_eintragen(con, f, tag)
            g = next(g for g in finanzen.budgetstand(con, a["tag"]) if g["kennung"] == a["gruppe"])
    except EingabeFehler as e:
        return _budgetseite(request, geld.monatsanfang(tag), 422, f=f, fehler=str(e))
    text = f"{geld.euro(a['betrag'])} bei {g['name']} eingetragen."
    if g["budget"]:
        rest = g["rest"]
        text += (
            f" Noch {geld.euro(rest)} übrig."
            if rest >= 0
            else f" Das Budget ist um {geld.euro(-rest)} überschritten."
        )
    hinweis(request, text, "ok" if g["rest"] >= 0 or not g["budget"] else "warnung")
    if f.get("von") == "start":
        return RedirectResponse("/", status_code=303)
    eigener = "" if a["tag"] >= geld.monatsanfang(tag) else f"?monat={a['tag']:%Y-%m}"
    return _zurueck(f"budget{eigener}")


@router.post("/budget/festlegen")
def budget_festlegen(request: Request, f: dict = Formular):
    try:
        werte = {
            g: geld.betrag(f.get(g, ""), name, leer=0, null=True)
            for g, name in finanzen.BUDGETGRUPPEN.items()
        }
    except EingabeFehler as e:
        monat = geld.monatsanfang(heute())
        return _budgetseite(request, monat, 422, f=f, fehler_budget=str(e))
    with _schreiben(request) as con:
        finanzen.budgets_setzen(con, werte)
    hinweis(request, "Budget gespeichert.")
    return _zurueck("budget")


@router.post("/budget/ausgabe/{nr}/entfernen")
def ausgabe_entfernen(request: Request, nr: int, f: dict = Formular):
    with _schreiben(request) as con:
        finanzen.ausgabe_entfernen(con, nr)
    hinweis(request, "Ausgabe entfernt.")
    monat = f.get("monat", "")
    gueltig = len(monat) == 7 and monat.replace("-", "").isdecimal()
    return _zurueck(f"budget?monat={monat}" if gueltig else "budget")


# --- Verträge ------------------------------------------------------------------------------------


@router.get("/vertraege")
def vertraege(request: Request):
    tag = heute()
    with _lesen(request) as con:
        posten, kredite = finanzen.posten(con), finanzen.kredite(con)

    def zeile(p: rechnen.Posten) -> dict:
        return {
            "p": p,
            "naechste": rechnen.naechste_zahlung(p, tag),
            "ende": rechnen.vertragsende(p, tag),
            "bis": rechnen.kuendigen_bis(p, tag),
            "faellig": rechnen.pruefen_faellig(p, tag),
        }

    zeilen = [zeile(p) for p in posten]
    laufend = [z for z in zeilen if z["naechste"] and z["p"].monate]
    gruppen = [("Einnahmen", [z for z in laufend if z["p"].einnahme])]
    gruppen += [
        (name, [z for z in laufend if z["p"].gruppe == g and not z["p"].einnahme])
        for g, name in finanzen.GRUPPEN.items()
    ]
    raten = [(k, rechnen.kreditrate(k, rechnen.tilgungsplan(k), tag)) for k in kredite]
    return _seite(
        request,
        "vertraege",
        "vertraege",
        auffrischen=True,
        gruppen=[
            (name, liste, sum(z["p"].betrag * 12 // z["p"].monate for z in liste) // 12)
            for name, liste in gruppen
            if liste
        ],
        geplant=sorted(
            (z for z in zeilen if z["naechste"] and not z["p"].monate), key=lambda z: z["naechste"]
        ),
        vorbei=[z for z in zeilen if not z["naechste"]],
        raten=[(k, r) for k, r in raten if r],
        rhythmen=rechnen.RHYTHMEN,
    )


def _vertragseite(request: Request, f: dict, p: rechnen.Posten | None = None, fehler=None):
    tag = heute()
    return _seite(
        request,
        "vertrag",
        "vertraege",
        422 if fehler else 200,
        f=f,
        p=p,
        fehler=fehler,
        ende=rechnen.vertragsende(p, tag) if p else None,
        bis=rechnen.kuendigen_bis(p, tag) if p else None,
        entscheiden=bool(p and rechnen.pruefen_faellig(p, tag)),
        rhythmen=rechnen.RHYTHMEN,
        fristen=rechnen.FRISTEN,
        gruppen=finanzen.GRUPPEN,
        verlaengerungen=finanzen.VERLAENGERUNGEN,
    )


@router.get("/vertraege/neu")
def vertrag_neu(
    request: Request, art: str = "ausgabe", rhythmus: str = "monatlich", dokument: int = 0
):
    f = {
        "art": "einnahme" if art == "einnahme" else "ausgabe",
        "rhythmus": rhythmus if rhythmus in rechnen.RHYTHMEN else "monatlich",
        "naechste": geld.monatsanfang(heute(), 1).isoformat(),
        "gruppe": "wohnen",
        "verlaengerung": "12",
    }
    with _lesen(request) as con:
        aus = dokumente.uebernahme(con, dokument)
    if aus:
        f |= {"name": aus["absender"] or aus["titel"], "betrag": aus["betrag"]}
        f |= {"dokument": aus["link"]}
    return _vertragseite(request, f)


@router.post("/vertraege/neu")
def vertrag_anlegen(request: Request, f: dict = Formular):
    try:
        p = finanzen.posten_pruefen(f, heute())
    except EingabeFehler as e:
        return _vertragseite(request, f, fehler=str(e))
    with _schreiben(request) as con:
        finanzen.posten_speichern(con, p)
    hinweis(request, f"„{p.name}“ gespeichert.")
    return _zurueck("vertraege")


def _vertrag(con, nr: int) -> rechnen.Posten:
    p = finanzen.posten_holen(con, nr)
    if p is None:
        raise HTTPException(404)
    return p


@router.get("/vertraege/{nr}")
def vertrag(request: Request, nr: int):
    with _lesen(request) as con:
        p = _vertrag(con, nr)
    return _vertragseite(request, finanzen.posten_formular(p, heute()), p)


@router.post("/vertraege/{nr}")
def vertrag_aendern(request: Request, nr: int, f: dict = Formular):
    with _schreiben(request) as con:
        alt = _vertrag(con, nr)
        try:
            neu = finanzen.posten_pruefen(f, heute(), alt)
        except EingabeFehler as e:
            return _vertragseite(request, f, alt, str(e))
        finanzen.posten_speichern(con, neu)
    hinweis(request, f"„{neu.name}“ gespeichert.")
    return _zurueck("vertraege")


@router.post("/vertraege/{nr}/{aktion}")
def vertrag_entscheiden(request: Request, nr: int, aktion: str):
    tag = heute()
    with _schreiben(request) as con:
        p = _vertrag(con, nr)
        ende = rechnen.vertragsende(p, tag)
        if aktion == "entfernen":
            finanzen.posten_entfernen(con, nr)
            hinweis(request, f"„{p.name}“ entfernt.")
        elif aktion == "behalten" and ende:
            finanzen.posten_speichern(con, rechnen.replace(p, behalten=ende))
            hinweis(request, f"„{p.name}“ läuft weiter. Vor dem nächsten Ende kommt es wieder.")
        elif aktion == "gekuendigt" and ende:
            # das laufende Ende festhalten, von selbst rückt es jetzt nicht mehr weiter
            finanzen.posten_speichern(con, rechnen.replace(p, gekuendigt=True, ende=ende))
            hinweis(request, f"„{p.name}“ endet am {tag_text(ende)}.")
        elif aktion == "weiter" and p.gekuendigt:
            finanzen.posten_speichern(con, rechnen.replace(p, gekuendigt=False))
            hinweis(request, f"„{p.name}“ gilt wieder als laufend.")
        else:
            raise HTTPException(404)
    return _zurueck("vertraege")


# --- Sparziele -----------------------------------------------------------------------------------


def _zieleseite(request: Request, status: int = 200, **ctx):
    with _lesen(request) as con:
        lage = _lage(con, heute())
    return _seite(
        request,
        "ziele",
        "ziele",
        status,
        frei=lage["frei"],
        aussichten=[(a, rechnen.finanzierung(a.ziel)) for a in lage["aussichten"]],
        sparraten=sum(a.rate or 0 for a in lage["aussichten"]),
        hat_einnahmen=lage["hat_einnahmen"],
        jaehrlich=any(p.einnahme and p.monate > 1 for p in lage["posten"]),
        **{"fehler_ziel": None, **ctx},
    )


@router.get("/ziele")
def ziele(request: Request):
    return _zieleseite(request, auffrischen=True)


def _zielseite(request: Request, f: dict, z: rechnen.Ziel | None = None, fehler=None):
    status = 422 if fehler else 200
    return _seite(request, "ziel", "ziele", status, f=f, z=z, fehler=fehler)


@router.get("/ziele/neu")
def ziel_neu(request: Request):
    return _zielseite(request, {})


@router.post("/ziele/neu")
def ziel_anlegen(request: Request, f: dict = Formular):
    try:
        z = finanzen.ziel_pruefen(f)
    except EingabeFehler as e:
        return _zielseite(request, f, fehler=str(e))
    with _schreiben(request) as con:
        finanzen.ziel_speichern(con, z)
    hinweis(request, f"„{z.name}“ gespeichert.")
    return _zurueck("ziele")


@router.get("/ziele/{nr}")
def ziel(request: Request, nr: int):
    with _lesen(request) as con:
        z = _finden(finanzen.ziele(con), nr)
    f = {
        "name": z.name,
        "betrag": geld.eingabe(z.betrag),
        "vorhanden": geld.eingabe(z.vorhanden),
        "bis": z.bis.isoformat() if z.bis else "",
        "foerderung": geld.eingabe(z.foerderung or None),
        "zins": geld.prozent_text(z.zins) if z.laufzeit else "",
        "laufzeit": z.laufzeit or "",
        "notiz": z.notiz,
    }
    return _zielseite(request, f, z)


@router.post("/ziele/{nr}")
def ziel_aendern(request: Request, nr: int, f: dict = Formular):
    with _schreiben(request) as con:
        alt = _finden(finanzen.ziele(con), nr)
        try:
            neu = finanzen.ziel_pruefen(f, alt)
        except EingabeFehler as e:
            return _zielseite(request, f, alt, str(e))
        finanzen.ziel_speichern(con, neu)
    hinweis(request, f"„{neu.name}“ gespeichert.")
    return _zurueck("ziele")


@router.post("/ziele/{nr}/einzahlen")
def ziel_einzahlen(request: Request, nr: int, f: dict = Formular):
    try:
        with _schreiben(request) as con:
            z = _finden(finanzen.ziele(con), nr)
            wert = geld.betrag(f.get("betrag", ""), minus=True)
            finanzen.ziel_einzahlen(con, z, wert)
    except EingabeFehler as e:
        return _zieleseite(request, 422, fehler=str(e), fehler_ziel=nr, eingabe=f.get("betrag", ""))
    hinweis(request, f"„{z.name}“: {geld.euro(z.vorhanden + wert)} gespart.")
    return _zurueck("ziele")


@router.post("/ziele/{nr}/entfernen")
def ziel_entfernen(request: Request, nr: int):
    with _schreiben(request) as con:
        z = _finden(finanzen.ziele(con), nr)
        finanzen.ziel_entfernen(con, nr)
    hinweis(request, f"„{z.name}“ entfernt.")
    return _zurueck("ziele")


# --- Kredit --------------------------------------------------------------------------------------


def _kreditkarte(k: rechnen.Kredit, tag: date, ersparnis: rechnen.Ersparnis | None) -> dict:
    plan = rechnen.tilgungsplan(k)
    karte = {
        "k": k,
        "plan": plan,
        "rest": rechnen.rest_am(k, plan, tag),
        "jahre": [j for j in rechnen.je_jahr(plan) if j.jahr >= tag.year],
        "dann": rechnen.rest_am(k, plan, k.bindung) if k.bindung and plan.ok else None,
        "ersparnis": ersparnis,
        "bald": bool(k.bindung and tag <= k.bindung <= geld.plus_monate(tag, 12)),
    }
    if karte["rest"] and plan.ok:
        nach, hoch = rechnen.bezahlte_raten(plan, tag), karte["rest"]
        lang = len(plan.raten) - nach

        def pfad(p: rechnen.Plan, start: int) -> str:
            raten = enumerate(p.raten[nach:], 1)
            punkte = [(nr, r.rest) for nr, r in raten if nr % 3 == 0 or not r.rest]
            return _kurve([(0, start), *punkte], lang, 0, hoch)

        karte["linie"] = pfad(plan, hoch)
        if ersparnis and ersparnis.nachher.ok and len(ersparnis.nachher.raten) > nach:
            r = ersparnis.nachher.raten[nach]
            karte["linie_neu"] = pfad(ersparnis.nachher, r.rest + r.tilgung + r.sonder)
        if k.bindung and tag < k.bindung <= plan.raten[-1].tag:
            karte["bindung_x"] = round(geld.monate_zwischen(tag, k.bindung) * BREITE / lang, 1)
    return karte


def _kreditseite(
    request: Request, status: int = 200, betrifft: int = 0, f=None, ersparnis=None, **ctx
):
    tag = heute()
    with _lesen(request) as con:
        karten = [
            _kreditkarte(k, tag, ersparnis if k.id == betrifft else None)
            for k in finanzen.kredite(con)
        ]
    return _seite(
        request, "kredit", "kredit", status, karten=karten, betrifft=betrifft, f=f or {}, **ctx
    )


@router.get("/kredit")
def kredit(request: Request):
    return _kreditseite(request, auffrischen=True)


def _kreditformular(request: Request, f: dict, k: rechnen.Kredit | None = None, fehler=None):
    status = 422 if fehler else 200
    return _seite(request, "kredit_formular", "kredit", status, f=f, k=k, fehler=fehler)


@router.get("/kredit/neu")
def kredit_neu(request: Request):
    return _kreditformular(request, {"stand": heute().isoformat()})


@router.post("/kredit/neu")
def kredit_anlegen(request: Request, f: dict = Formular):
    try:
        k = finanzen.kredit_pruefen(f, heute())
    except EingabeFehler as e:
        return _kreditformular(request, f, fehler=str(e))
    with _schreiben(request) as con:
        finanzen.kredit_speichern(con, k)
    hinweis(request, f"„{k.name}“ gespeichert.")
    return _zurueck("kredit")


@router.get("/kredit/{nr}")
def kredit_bearbeiten(request: Request, nr: int):
    with _lesen(request) as con:
        k = _finden(finanzen.kredite(con), nr)
    f = {
        "name": k.name,
        "rest": geld.eingabe(k.rest),
        "stand": k.stand.isoformat(),
        "zins": geld.prozent_text(k.zins),
        "rate": geld.eingabe(k.rate),
        "bindung": k.bindung.isoformat() if k.bindung else "",
        "sonder": geld.eingabe(k.sonder or None),
    }
    return _kreditformular(request, f, k)


@router.post("/kredit/{nr}")
def kredit_aendern(request: Request, nr: int, f: dict = Formular):
    with _schreiben(request) as con:
        alt = _finden(finanzen.kredite(con), nr)
        try:
            neu = finanzen.kredit_pruefen(f, heute(), alt)
        except EingabeFehler as e:
            return _kreditformular(request, f, alt, str(e))
        finanzen.kredit_speichern(con, neu)
    hinweis(request, f"„{neu.name}“ gespeichert.")
    return _zurueck("kredit")


@router.post("/kredit/{nr}/sonder")
def kredit_sonder(request: Request, nr: int, f: dict = Formular):
    """Rechnet nur, deshalb gleich die Seite. Als POST, damit kein Betrag in der Adresse steht."""
    with _lesen(request) as con:
        k = _finden(finanzen.kredite(con), nr)
    try:
        wert = geld.betrag(f.get("betrag", ""))
    except EingabeFehler as e:
        return _kreditseite(request, 422, nr, f, fehler=str(e))
    ersparnis = rechnen.sondertilgung(k, heute(), wert, f.get("wann") == "jaehrlich")
    return _kreditseite(request, betrifft=nr, f=f, ersparnis=ersparnis)


@router.post("/kredit/{nr}/geregelt")
def kredit_geregelt(request: Request, nr: int):
    with _schreiben(request) as con:
        k = _finden(finanzen.kredite(con), nr)
        finanzen.kredit_speichern(con, rechnen.replace(k, geregelt=not k.geregelt))
    text = "Die Erinnerung kommt wieder." if k.geregelt else "Gut, die Erinnerung ist aus."
    hinweis(request, text)
    return _zurueck("kredit")


@router.post("/kredit/{nr}/entfernen")
def kredit_entfernen(request: Request, nr: int):
    with _schreiben(request) as con:
        k = _finden(finanzen.kredite(con), nr)
        finanzen.kredit_entfernen(con, nr)
    hinweis(request, f"„{k.name}“ entfernt.")
    return _zurueck("kredit")


# --- Vermögen ------------------------------------------------------------------------------------


def _vermoegenseite(request: Request, status: int = 200, **ctx):
    tag = heute()
    with _lesen(request) as con:
        konten, verlauf = finanzen.konten(con), finanzen.verlauf(con)
        schulden = finanzen.restschuld(con, tag)
    summe = sum(k["betrag"] for k in konten)
    linie, null = "", None
    if len(verlauf) > 1:
        anfang, werte = verlauf[0][0], [w for _, w in verlauf]
        unten, oben = min(0, *werte), max(0, *werte)
        lang = (verlauf[-1][0] - anfang).days
        linie = _kurve([((t - anfang).days, w) for t, w in verlauf], lang, unten, oben)
        null = _kurve([(0, 0), (lang, 0)], lang, unten, oben)
    staende = [k["tag"] for k in konten if k["tag"]]
    return _seite(
        request,
        "vermoegen",
        "vermoegen",
        status,
        konten=konten,
        verlauf=verlauf,
        linie=linie,
        null=null,
        summe=summe,
        schulden=schulden,
        alt=bool(staende) and geld.plus_monate(max(staende), 3) <= tag,
        **{"f": {}, "fehler_konto": None, **ctx},
    )


@router.get("/vermoegen")
def vermoegen(request: Request):
    return _vermoegenseite(request, auffrischen=True)


def _stand_vom(f: dict) -> date:
    am = finanzen.tag(f.get("tag", ""), "Stand vom")
    if am > heute():
        raise EingabeFehler("Stand vom: Bitte heute oder früher.")
    return am


@router.post("/vermoegen/staende")
def staende(request: Request, f: dict = Formular):
    try:
        with _schreiben(request) as con:
            am = _stand_vom(f)
            werte = {
                k["id"]: geld.betrag(f[f"konto-{k['id']}"], k["name"], null=True, minus=True)
                for k in finanzen.konten(con)
                if f.get(f"konto-{k['id']}", "").strip()
            }
            finanzen.staende_setzen(con, am, werte)
    except EingabeFehler as e:
        return _vermoegenseite(request, 422, f=f, fehler=str(e))
    hinweis(request, "Kontostände gespeichert.")
    return _zurueck("vermoegen")


@router.post("/vermoegen/konto")
def konto_anlegen(request: Request, f: dict = Formular):
    try:
        wert = geld.betrag(f.get("betrag", ""), "Stand", null=True, minus=True)
        with _schreiben(request) as con:
            finanzen.konto_anlegen(con, f.get("name", ""), wert, heute())
    except EingabeFehler as e:
        return _vermoegenseite(request, 422, f=f, fehler_konto=str(e))
    hinweis(request, "Konto angelegt.")
    return _zurueck("vermoegen")


@router.post("/vermoegen/konto/{nr}/entfernen")
def konto_entfernen(request: Request, nr: int):
    with _schreiben(request) as con:
        finanzen.konto_entfernen(con, nr)
    hinweis(request, "Konto entfernt.")
    return _zurueck("vermoegen")


# --- Kontoauszug und Export ----------------------------------------------------------------------


@router.get("/import")
def import_seite(request: Request):
    return _seite(request, "import", "vertraege")


@router.post("/import")
def import_vorschau(request: Request, datei: UploadFile | None = File(None)):
    tag = heute()
    try:
        daten = datei.file.read(umsaetze.GROESSE_MAX + 1) if datei else b""
        gelesen = umsaetze.lesen(daten)
    except EingabeFehler as e:
        return _seite(request, "import", "vertraege", 422, fehler=str(e))
    vorschlaege = umsaetze.vorschlaege(gelesen, tag)
    with _lesen(request) as con:
        posten, kredite = finanzen.posten(con), finanzen.kredite(con)
    bekannt = {(n.casefold(), p.einnahme) for p in posten for n in (p.name, p.anbieter) if n}
    raten = {k.rate for k in kredite}
    zeilen = []
    for v in vorschlaege:
        schon = (v.name.casefold(), v.einnahme) in bekannt
        kredit = v.kredit or (not v.einnahme and v.betrag in raten)
        zeilen.append(
            {
                "an": not schon and not kredit,
                "schon": schon,
                "kredit": kredit,
                "anzahl": v.anzahl,
                "art": "einnahme" if v.einnahme else "ausgabe",
                "name": v.name,
                "betrag": geld.eingabe(v.betrag),
                "rhythmus": v.rhythmus,
                "naechste": v.naechste.isoformat(),
                "gruppe": v.gruppe,
            }
        )
    tage = [u.tag for u in gelesen]
    return _auswahl(request, zeilen, anzahl=len(gelesen), von=min(tage), bis=max(tage))


def _auswahl(request: Request, zeilen: list[dict], status: int = 200, **ctx):
    return _seite(
        request,
        "import_auswahl",
        "vertraege",
        status,
        zeilen=zeilen,
        rhythmen={k: r for k, r in rechnen.RHYTHMEN.items() if r[1]},
        gruppen=finanzen.GRUPPEN,
        **{"anzahl": 0, **ctx},
    )


@router.post("/import/uebernehmen")
def import_uebernehmen(request: Request, f: dict = Formular):
    felder = ("art", "name", "betrag", "rhythmus", "naechste", "gruppe")
    zeilen = [
        {**{k: f.get(f"{k}-{i}", "") for k in felder}, "an": f"an-{i}" in f}
        for i in range(umsaetze.VORSCHLAEGE_MAX)
        if f"name-{i}" in f
    ]
    if not zeilen:
        return _zurueck("import")
    gewaehlt = []
    for z in zeilen:
        if z["an"]:
            try:
                gewaehlt.append(finanzen.posten_pruefen(z, heute()))
            except EingabeFehler as e:
                name = z["name"].strip() or "Ohne Namen"
                return _auswahl(request, zeilen, 422, fehler=f"{name}: {e}")
    if not gewaehlt:
        return _auswahl(request, zeilen, 422, fehler="Bitte mindestens eine Zeile ankreuzen.")
    with _schreiben(request) as con:
        for p in gewaehlt:
            finanzen.posten_speichern(con, p)
    eintraege = "Ein Eintrag" if len(gewaehlt) == 1 else f"{len(gewaehlt)} Einträge"
    hinweis(request, f"{eintraege} übernommen.")
    return _zurueck("vertraege")


@router.get("/export/{was}.csv")
def export(request: Request, was: str):
    with _lesen(request) as con:
        inhalt = finanzen.export(con, was, heute())
    if inhalt is None:
        raise HTTPException(404)
    name = f"{was}-{heute():%Y-%m-%d}.csv"
    return Response(
        inhalt,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
