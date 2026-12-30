"""Investitionsplan unter `/projekte/plan`.

Die Reihenfolge gehört zu den Projekten. Ob das Geld reicht, verrät Konten und Rücklage und
erscheint deshalb erst, wenn die Finanzen aufgeschlossen sind.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from app import finanzen, schutz
from app import investition as inv
from app import investition_rechnen as ir
from app import projekte as pr
from app.einstellungen import EingabeFehler
from app.investition_rechnen import Jahr, Vorhaben
from app.projekte import Projekt
from app.routes.haushalt import eingaben
from app.routes.projekte import _eingeschaltet, _holen, _seite
from app.schutz import offen
from app.web import angemeldet, heute, hinweis

router = APIRouter(
    prefix="/projekte/plan", dependencies=[Depends(angemeldet), Depends(_eingeschaltet)]
)
MERK = "plan_meldung"  # in der Sitzung: was zuletzt geschah und wie es sich zurücknehmen lässt


def _zurueck(w: dict, pid: int | None = None) -> RedirectResponse:
    teil = "jahre" if w.get("teil") == "jahre" else "liste"
    anker = f"#v-{pid}" if pid and teil == "liste" else ""
    return RedirectResponse(f"/projekte/plan?teil={teil}{anker}", status_code=303)


def _merken(request: Request, text: str, **zurueck) -> None:
    request.session[MERK] = {"text": text, **zurueck}


def _balken(j: Jahr) -> dict | None:
    """Kosten im günstigen Fall, Aufschlag im teuren und das verfügbare Geld, auf 100 gerechnet."""
    a, b = j.summe
    if not b:
        return None
    voll = max(b, j.verfuegbar[1], 1)
    return {
        "a": round(a * 100 / voll, 1),
        "b": round((b - a) * 100 / voll, 1),
        "strich": round(min(max(j.verfuegbar[1] * 100 / voll, 0.5), 99.5), 1),
    }


def _karte(j: Jahr, vorjahr: Jahr | None, la: inv.Lage, tag: date) -> dict:
    zeilen, summe = [], 0
    schon_eng = False
    for v, k in j.kosten:
        summe += k[1]
        eng = bool(k[1] and j.stand != "ok" and summe > j.verfuegbar[1] and not schon_eng)
        schon_eng |= eng
        zeilen.append(
            {
                "v": v,
                "k": k,
                # „Ab hier reicht es nicht“, in der Reihenfolge des Plans
                "eng": eng,
                "beweglich": v.beweglich and v.planjahr(tag) == j.jahr,
                "vorbei": v.jahr if v.beweglich and v.jahr and v.jahr < j.jahr else None,
                "spaeter": _foerderung_spaeter(v, j.jahr, tag),
            }
        )
    angebot = ir.zu_finanzieren(j, tag)
    if angebot:
        v, betrag = angebot
        alt, neu = v.fin.rate if v.fin else 0, inv.mit_finanzierung(v, betrag).fin
        angebot = {"v": v, "betrag": betrag, "fin": neu, "mehr": neu.rate - alt}
    anders = 0
    if vorjahr and vorjahr.monate == 12:
        anders = j.ruecklage - vorjahr.ruecklage
    return {
        "j": j,
        "zeilen": zeilen,
        "balken": _balken(j),
        "angebot": angebot,
        "anders": anders,
        "grund": la.gruende.get(j.jahr, "") if anders else "",
    }


def _foerderung_spaeter(v: Vorhaben, jahr: int, tag: date) -> int | str | None:
    """Jahr der Auszahlung, wenn bis dahin vorgestreckt werden muss; „offen“ ohne Termin."""
    if not v.foerderung_offen or v.planjahr(tag) != jahr:
        return None
    am = v.auszahlung(tag)
    return "offen" if am is None else am.year if am.year > jahr else None


def _lage(request: Request, con, zustand: str) -> inv.Lage:
    """Ist zugeschlossen, stehen in der Lage nur Angaben aus den Projekten."""
    tag = heute()
    if zustand == "offen":
        return inv.lage(con, tag)
    liste = inv.vorhaben(con)
    return inv.Lage(inv.Geld([]), liste, [], ir.rechne(liste, 0, [], tag), False, {}, tag)


def _meldung(request: Request, la: inv.Lage) -> dict | None:
    merk = request.session.pop(MERK, None)
    if not merk:
        return None
    text = merk["text"]
    if la.urteil:
        pid = merk.get("pid")
        v = next((v for v in la.vorhaben if v.id == pid), None)
        jahr = la.jahr(v.planjahr(la.heute)) if v else None
        eng = [str(j.jahr) for j in la.jahre if j.fehlt[1] and j is not jahr]
        if jahr:
            text += f" {inv.satz(jahr)}"
        if eng:
            text += f" Eng {'bleibt' if jahr else 'ist'} es {inv.und(eng)}."
        elif not jahr or jahr.stand == "ok":
            text += " Jetzt passt jedes Jahr auch im teuren Fall."
    zurueck = {k: merk[k] for k in ("jahre", "fin") if merk.get(k)}
    if zurueck:  # für den Knopf „Rückgängig“ auf dieser Seite
        request.session["plan_zurueck"] = zurueck
    return {"text": text, "zurueck": bool(zurueck)}


@router.get("")
def plan(request: Request, teil: str = "liste"):
    tag, zustand = heute(), schutz.einsehen(request)
    with request.app.state.db.lesen() as con:
        la = _lage(request, con, zustand)
        konten = bool(finanzen.konten(con)) if zustand == "offen" else False
        wuensche = {p.id: p.wunsch for p in pr.alle(con, Projekt)}
    im_plan = [v for v in la.vorhaben if inv.im_plan(v)]
    gruppen = []
    for k, name in pr.DRINGEND.items():
        eigene = [inv.netto(v, tag) for v in im_plan if v.dringend == k]
        summe = (sum(a for a, _ in eigene), sum(b for _, b in eigene))
        gruppen.append((name, len(eigene), summe))
    karten = [_karte(j, la.jahre[i - 1] if i else None, la, tag) for i, j in enumerate(la.jahre)]
    return _seite(
        request,
        "plan",
        reiter="plan",
        teil="jahre" if teil == "jahre" else "liste",
        zustand=zustand,
        la=la,
        im_plan=im_plan,
        ohne_jahr=[v for v in im_plan if v.planjahr(tag) is None],
        wuensche=wuensche,
        gruppen=gruppen,
        karten=karten,
        hat_konten=konten,
        danach=ir.danach(la.vorhaben, tag),
        meldung=_meldung(request, la),
        dringend=pr.DRINGEND,
        jahrwahl=lambda v: inv.jahrwahl(v.jahr, tag),
        entsperren=schutz.entsperren_fuer(schutz.PLAN),
        **ANZEIGE,
    )


ANZEIGE = {
    "kurz": inv.kurz,
    "auf": inv.auf,
    "spanne": inv.spanne,
    "satz": inv.satz,
    "kosten_text": inv.kosten_text,
    "netto": inv.netto,
    "monat_text": finanzen.monat_text,
}


@router.post("/neu")
def neu(request: Request, w: dict = Depends(eingaben)):
    try:
        with request.app.state.db.schreiben() as con:
            pid = pr.anlegen(con, w.get("name", ""))
    except EingabeFehler as f:
        hinweis(request, str(f), "fehler")
        return _zurueck(w)
    return RedirectResponse(f"/projekte/{pid}/bearbeiten?von=plan", status_code=303)


# --- Mit Angaben aus den Finanzen, deshalb hinter dem Schloss ------------------------------------


@router.get("/vorschlag", dependencies=[Depends(offen)])
def vorschlag(request: Request):
    with request.app.state.db.lesen() as con:
        la = inv.lage(con, heute())
    return _seite(
        request,
        "vorschlag",
        reiter="plan",
        liste=ir.vorschlag(la.vorhaben, la.geld.frei, la.monate, la.heute),
        urteil=la.urteil,
        letztes=la.jahre[-1].jahr,
        eng=[j.jahr for j in la.jahre if j.fehlt[1]],
    )


@router.post("/vorschlag", dependencies=[Depends(offen)])
def vorschlag_uebernehmen(request: Request):
    with request.app.state.db.schreiben() as con:
        vorher = {p.id: p.jahr for p in pr.alle(con, Projekt)}
        neu = inv.vorschlag_uebernehmen(con, heute())
    if neu:
        text = f"Vorschlag übernommen: {inv.und([f'„{v.name}“ nach {j}' for v, _, j in neu])}."
        _merken(request, text, jahre=[[v.id, vorher[v.id], j] for v, _, j in neu])
    return _zurueck({"teil": "jahre"})


@router.post("/finanzieren", dependencies=[Depends(offen)])
def finanzieren(request: Request, w: dict = Depends(eingaben)):
    jahr = w.get("jahr", "")
    if not (jahr.isascii() and jahr.isdecimal() and len(jahr) == 4):
        raise HTTPException(422)
    with request.app.state.db.schreiben() as con:
        ergebnis = inv.finanzieren(con, int(jahr), heute())
        if ergebnis:
            v, betrag = ergebnis
            p = pr.holen(con, Projekt, v.id)
    if ergebnis:
        fin = inv.mit_finanzierung(v, betrag).fin
        alt = [v.fin.betrag, v.fin.jahre, v.fin.zins] if v.fin else [0, 0, 0]
        text = (
            f"{inv.kurz(betrag)} für „{v.name}“ finanziert: jetzt {inv.auf(fin.rate)} im Monat ab"
            f" {int(jahr) + 1}, Zinsen zusammen {inv.kurz(fin.zinsen)}."
        )
        _merken(request, text, fin=[[v.id, alt, [p.fin_betrag, p.fin_jahre, p.fin_zins]]])
    return _zurueck({"teil": "jahre"})


# --- Verschieben -------------------------------------------------------------------------------


@router.post("/rueckgaengig")
def rueckgaengig(request: Request, w: dict = Depends(eingaben)):
    merk = request.session.pop("plan_zurueck", None) or {}
    with request.app.state.db.schreiben() as con:
        getan = inv.zuruecknehmen(con, merk, heute())
    _merken(request, "Zurückgenommen." if getan else "Das hat inzwischen jemand geändert.")
    return _zurueck(w)


@router.post("/{pid}/platz")
def platz(request: Request, pid: int, w: dict = Depends(eingaben)):
    vor = w.get("vor", "")
    if w.get("um", "0") not in ("-1", "0", "1") or (vor and not vor.isdecimal()):
        raise HTTPException(422)
    with request.app.state.db.schreiben() as con:
        _holen(con, Projekt, pid)
        inv.platz(con, pid, int(w.get("um", "0")), int(vor) if vor else None)
    return _zurueck(w, pid)


@router.post("/{pid}")
def aendern(request: Request, pid: int, w: dict = Depends(eingaben)):
    """Dringlichkeit und Jahr, oder mit `um` ein Jahr früher oder später."""
    tag = heute()
    try:
        with request.app.state.db.schreiben() as con:
            p = _holen(con, Projekt, pid)
            neu = p.jahr
            if w.get("um") in ("-1", "1") and p.jahr:
                neu = max(p.jahr, tag.year) + int(w["um"])
            elif "jahr" in w:
                neu = pr.jahr_pruefen(w["jahr"])
            verschoben = inv.in_jahr(con, pid, neu, tag)
            if "dringend" in w:
                werte = pr.planung(p, {"dringend": w["dringend"]}, tag)
                pr.speichern(con, Projekt, pid, **werte)
    except EingabeFehler as f:
        raise HTTPException(422, str(f)) from None
    if verschoben:
        text = f"„{p.name}“ steht jetzt {f'in {neu}' if neu else 'ohne Jahr'}"
        text += f", vorher {p.jahr}." if p.jahr else "."
        _merken(request, text, pid=pid, jahre=[[pid, p.jahr, neu]])
    return _zurueck(w, pid)
