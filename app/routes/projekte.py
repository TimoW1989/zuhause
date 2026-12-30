"""Hausprojekte: Übersicht, ein Projekt mit Schritten, Angeboten und Kosten, Steuer."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from app import (
    dokumente,
    einstellungen,
    formstand,
    tagebuch,
    unterlagen,
    zahlungsbedingungen,
)
from app import investition as inv
from app import projekte as pr
from app.dienste.abruf import DienstFehler
from app.einstellungen import EingabeFehler
from app.fundstellen import betraege as dokumentbetraege
from app.fundstellen import lohn as dokumentlohn
from app.geld import eingabe, euro, euro_rund, prozent_text
from app.haushalt import datum, wann
from app.projekte import Angebot, Nachtrag, Projekt, Rechnung, Schritt, Unterlage
from app.routes import dokumente as post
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
    rechnungen, nachtraege = pr.alle(con, Rechnung), pr.alle(con, Nachtrag)
    gruppen = {k: [] for k in (*pr.STAENDE, "verworfen")}
    for p in pr.alle(con, Projekt):
        eigene = [s for s in schritte if s.projekt_id == p.id]
        gruppen[p.lage].append(
            {
                "p": p,
                "alle": len(eigene),
                "erledigt": sum(1 for s in eigene if s.erledigt),
                "naechster": next((s for s in eigene if not s.erledigt), None),
                "angebote": sum(1 for a in angebote if a.projekt_id == p.id),
                "kosten": pr.kosten(p, angebote, rechnungen, nachtraege),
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


STEUERJAHRE = 3  # so viele stehen als Knopf da, ältere klappen auf


def _je_projekt(rechnungen: list[Rechnung]) -> list[tuple[int, int, list[Rechnung]]]:
    """Nummer des Projekts, Summe und seine Rechnungen, der größte Lohnanteil zuerst."""
    gruppen: dict[int, list[Rechnung]] = {}
    for r in rechnungen:
        gruppen.setdefault(r.projekt_id, []).append(r)
    summen = [(pid, sum(r.lohn for r in liste), liste) for pid, liste in gruppen.items()]
    return sorted(summen, key=lambda x: -x[1])


@router.get("/projekte/steuer")
def steuer(request: Request, jahr: int = 0):
    tag = heute()
    jahr = jahr or tag.year
    with request.app.state.db.lesen() as con:
        jahre = pr.steuerjahre(con, tag)
        if jahr not in jahre:
            raise HTTPException(404)
        s = pr.steuer(con, jahr, tag)
        return _seite(
            request,
            "steuer",
            reiter="steuer",
            jahr=jahr,
            jahre=jahre,
            s=s,
            je_projekt=_je_projekt(s.zaehlt),
            # Das Gewählte bleibt immer zu sehen
            vorn=[j for i, j in enumerate(jahre) if i < STEUERJAHRE or j == jahr],
            namen={p.id: p.name for p in pr.alle(con, Projekt)},
            unsicher=jahr >= pr.STEUER_UNSICHER_AB,
        )


# --- Ein Projekt -------------------------------------------------------------------------------


def mit_dokumenten(request: Request, con) -> bool:
    return "dokumente" in einstellungen.aktive_bereiche(con, request.app.state.bereiche)


def _zu_klaeren(p: Projekt, k: pr.Kosten, maengel: list, tag) -> list[tuple[str, str]]:
    """Was oben auf der Seite steht: Text und Sprungziel. Nur, was jemand tun muss."""
    out = []
    for m in maengel:
        if m.frist and m.frist < tag:
            out.append((f"Mangel überfällig: {m.kurz}", f"/projekte/{p.id}/tagebuch#e-{m.id}"))
    offen = sum(1 for a in k.auftraege for n in a.nachtraege if n.stand == "angefragt")
    if offen:
        text = "Ein Nachtrag wartet" if offen == 1 else f"{offen} Nachträge warten"
        out.append((f"{text} auf eure Entscheidung", "#nachtraege"))
    for a in k.auftraege:
        if a.darueber and p.lage != "verworfen":
            text = f"{a.angebot.firma} liegt {euro_rund(a.darueber)} über dem Auftrag"
            out.append((text, "#kosten"))
    if p.lage == "laeuft" and pr.zu_verplanen(k):
        text = f"{euro_rund(k.unverplant)} sind beauftragt, aber noch in keiner Zahlung"
        out.append((text, f"/projekte/{p.id}/zahlungsplan"))
    return out


def _projekt(request: Request, con, pid: int, fehler: dict | None = None):
    """`fehler`: `wo` („neu“ oder die Nummer des Schritts), `text` und die Eingaben `werte`."""
    p = _holen(con, Projekt, pid)
    schritte, angebote = pr.alle(con, Schritt, pid), pr.alle(con, Angebot, pid)
    merkmale, wertungen = pr.alle(con, pr.Merkmal, pid), pr.wertungen(con, pid)
    kosten, tag = pr.kosten_von(con, p), heute()
    eintraege = pr.alle(con, tagebuch.Eintrag, pid)
    maengel = sorted((e for e in eintraege if e.offen), key=lambda e: e.frist or tag.max)
    # Erledigtes am Anfang klappt ein, das zuletzt Erledigte bleibt zum Zurücknehmen sichtbar
    vorn = next((i for i, s in enumerate(schritte) if not s.erledigt), 0)
    return _seite(
        request,
        "projekt",
        422 if fehler else 200,
        p=p,
        schritte=schritte,
        eingeklappt=vorn - 1 if vorn >= 4 else 0,
        offen=[s for s in schritte if not s.erledigt],
        gewerke=[
            (name, spalten, any(x.a.angenommen for x in spalten))
            for name, _, spalten in pr.vergleich(angebote, merkmale, wertungen)
        ],
        rechnungen=pr.alle(con, Rechnung, pid),
        kosten=kosten,
        klaeren=_zu_klaeren(p, kosten, maengel, tag),
        nachtraege=pr.alle(con, Nachtrag, pid),
        stand_nachtrag=pr.NACHTRAG,
        firmen={a.id: a.firma for a in angebote},
        eintraege=eintraege,
        maengel=maengel,
        unterlagen=unterlagen.je_art(pr.alle(con, Unterlage, pid)),
        mit_dokumenten=mit_dokumenten(request, con),
        benutzt=unterlagen.benutzt(con, pid),
        vorlagen=pr.VORLAGEN,
        fehler=fehler or {},
        v=next(v for v in inv.vorhaben(con) if v.id == pid),
        dringend=pr.DRINGEND,
        spanne=inv.spanne,
        eingabe=eingabe,
        ohne_plan=p.lage in ("idee", "geplant", "laeuft") and pr.zu_verplanen(kosten),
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


@router.post("/projekte/{pid}/verwerfen")
def verwerfen(request: Request, pid: int, w: dict = Depends(eingaben)):
    zurueck = w.get("wieder") == "1"
    with request.app.state.db.schreiben() as con:
        p = _holen(con, Projekt, pid)
        pr.verwerfen(con, p, None if zurueck else heute())
    text = "ist wieder da" if zurueck else "ist verworfen und zählt nicht mehr im Plan"
    hinweis(request, f"„{p.name}“ {text}.")
    return _zu(f"/projekte/{pid}")


@router.post("/projekte/{pid}/foerderung")
def foerderung(request: Request, pid: int, w: dict = Depends(eingaben)):
    db = request.app.state.db
    try:
        with db.schreiben() as con:
            p = _holen(con, Projekt, pid)
            if w.get("doch_nicht") == "1":
                pr.speichern(con, Projekt, pid, foerderung_da=None, foerderung_zeit="")
            else:
                pr.foerderung_da(con, p, w, heute())
    except EingabeFehler as f:
        with db.lesen() as con:
            return _projekt(request, con, pid, {"wo": "foerderung", "text": str(f), "werte": w})
    return _zu(f"/projekte/{pid}#foerderung")


def _zahlungsplan(request: Request, con, pid: int, nr: int, w=None, fehler: str = ""):
    p = _holen(con, Projekt, pid)
    offen = pr.zu_verplanen(pr.kosten_von(con, p))
    gewaehlt = next(((a, summe) for a, summe in offen if a.angebot.id == nr), None)
    if gewaehlt is None and offen:
        gewaehlt = offen[0]
    if gewaehlt is None:
        return _zu(f"/projekte/{pid}#kosten")
    a, summe = gewaehlt
    vorschlag = pr.ratenvorschlag(a)
    if w is None:
        w = {}
        for i, (satz, was) in enumerate(vorschlag, 1):
            w |= {f"prozent-{i}": prozent_text(satz), f"was-{i}": was}
    reihen = max(len(vorschlag) + 1, 4, *(i for i in range(1, 9) if w.get(f"was-{i}")))
    return _seite(
        request,
        "zahlungsplan",
        422 if fehler else 200,
        p=p,
        a=a,
        summe=summe,
        weitere=[x for x, _ in offen if x.angebot.id != a.angebot.id],
        w=w,
        reihen=range(1, min(reihen, pr.RATEN_MAX) + 1),
        gelesen=not a.zahlungen and bool(zahlungsbedingungen.raten(a.angebot.bedingungen)),
        schritte=[("", "kein Schritt")]
        + [(s.id, s.name) for s in pr.alle(con, Schritt, pid) if not s.erledigt],
        fehler=fehler,
    )


@router.get("/projekte/{pid}/zahlungsplan")
def zahlungsplan_seite(request: Request, pid: int, angebot: int = 0):
    with request.app.state.db.lesen() as con:
        return _zahlungsplan(request, con, pid, angebot)


@router.post("/projekte/{pid}/zahlungsplan")
def zahlungsplan(request: Request, pid: int, w: dict = Depends(eingaben)):
    """Ohne Zeilen im Formular entsteht der Vorschlag für alle Aufträge."""
    db, roh = request.app.state.db, w.get("angebot", "")
    nr = int(roh) if roh.isascii() and roh.isdecimal() else None
    try:
        with db.schreiben() as con:
            p = _holen(con, Projekt, pid)
            raten = pr.raten_lesen(con, pid, w) if nr is not None else None
            neu = pr.zahlungsplan(con, p, heute(), nr, raten)
    except EingabeFehler as f:
        with db.lesen() as con:
            return _zahlungsplan(request, con, pid, nr or 0, w, str(f))
    if neu:
        ohne = raten is None or any(not (x["faellig"] or x["schritt_id"]) for x in raten)
        mehr = " Trag die Termine aus dem Vertrag nach." if ohne else ""
        hinweis(request, f"Zahlungsplan angelegt.{mehr}")
    return _zu(f"/projekte/{pid}#kosten")


PROJEKTFELDER = {
    "name": "Name",
    "stand": ("Stand", formstand.aus(pr.STAENDE)),
    "wunsch": "Wann?",
    "dringend": ("Wie dringend?", formstand.aus(pr.DRINGEND)),
    "jahr": "In welchem Jahr?",
    "kosten_von": ("Kosten von", formstand.geld),
    "kosten_bis": ("Kosten bis", formstand.geld),
    "budget": ("Budget", formstand.geld),
    "foerderung": ("Förderung", formstand.geld),
    "foerderung_am": "Auszahlung erwartet",
    "foerderung_da": "Förderung angekommen am",
    "fin_betrag": ("Kreditbetrag", formstand.geld),
    "fin_jahre": "Laufzeit in Jahren",
    "fin_zins": "Zins in Prozent",
    "fin_da": "Kredit ausgezahlt am",
    "notiz": "Notiz",
    "verbaut": "Was verbaut wurde",
    "gefoerdert": ("Öffentlich gefördert", formstand.ja_nein),
    "abschluss": "Fertig seit",
    "gewaehr": "Gewährleistung bis",
}


def _projektwerte(p: Projekt) -> dict:
    tage = ("abschluss", "gewaehr", "foerderung_am", "foerderung_da", "fin_da")
    return {
        **vars(p),
        "budget": eingabe(p.budget),
        "gefoerdert": "1" if p.gefoerdert else "",
        **{k: eingabe(getattr(p, k)) for k in ("kosten_von", "kosten_bis")},
        **{k: eingabe(getattr(p, k) or None) for k in ("foerderung", "fin_betrag")},
        "fin_jahre": p.fin_jahre or "",
        "fin_zins": prozent_text(p.fin_zins) if p.fin_betrag else "",
        "jahr": p.jahr or "",
        **{k: getattr(p, k).isoformat() if getattr(p, k) else "" for k in tage},
    }


def _bearbeiten(request: Request, p: Projekt, werte=None, fehler="", von=""):
    werte = werte or formstand.mitgeben(_projektwerte(p), PROJEKTFELDER)
    status = 422 if fehler else 200
    staende = [(k, n) for k, n in pr.STAENDE.items() if k != "fertig"]
    return _seite(
        request,
        "bearbeiten",
        status,
        p=p,
        werte=werte,
        fehler=fehler,
        staende=staende,
        dringend=list(pr.DRINGEND.items()),
        jahre=inv.jahrwahl(p.jahr, heute()),
        von=von,
    )


@router.get("/projekte/{pid}/bearbeiten")
def bearbeiten(request: Request, pid: int, von: str = ""):
    with request.app.state.db.lesen() as con:
        p = _holen(con, Projekt, pid)
    return _bearbeiten(request, p, von="plan" if von == "plan" else "")


def _jahr_aendern(con, p: Projekt, w: dict) -> None:
    """Mit dem Jahr rücken geplante Zahlungen und die Förderung mit, außer jemand hat deren
    Termin im selben Formular geändert."""
    if "jahr" not in w or (jahr := pr.jahr_pruefen(w["jahr"])) == p.jahr:
        return
    alt = p.foerderung_am.isoformat() if p.foerderung_am else ""
    if inv.in_jahr(con, p.id, jahr, heute()) and w.get("foerderung_am") == alt:
        neu = pr.holen(con, Projekt, p.id).foerderung_am
        w["foerderung_am"] = neu.isoformat() if neu else ""


@router.post("/projekte/{pid}/bearbeiten")
def aendern(request: Request, pid: int, w: dict = Depends(eingaben)):
    try:
        with request.app.state.db.schreiben() as con:
            p = _holen(con, Projekt, pid)
            try:
                formstand.abgleichen(w, _projektwerte(p), PROJEKTFELDER, haken=("gefoerdert",))
            finally:
                eingegeben = dict(w)
            _jahr_aendern(con, p, w)
            pr.aendern(con, p, w, heute())
    except EingabeFehler as f:
        return _bearbeiten(request, p, eingegeben, str(f), w.get("von", ""))
    hinweis(request, "Gespeichert.")
    return _zu(f"/projekte/plan#v-{pid}" if w.get("von") == "plan" else f"/projekte/{pid}")


def _noch_offen(con, p: Projekt) -> list[str]:
    """Was beim Abschließen noch offen ist. Es hindert nicht, soll aber niemanden überraschen."""
    k, rechnungen = pr.kosten_von(con, p), pr.alle(con, Rechnung, p.id)
    out = []

    def zeile(anzahl: int, eins: str, viele: str, dahinter: str) -> None:
        if anzahl:
            out.append(f"{eins if anzahl == 1 else f'{anzahl} {viele}'} {dahinter}")

    maengel = sum(e.offen for e in pr.alle(con, tagebuch.Eintrag, p.id))
    zeile(maengel, "Ein Mangel", "Mängel", "noch offen.")
    if k.offen:
        out.append(f"{euro(k.offen)} aus Rechnungen noch nicht bezahlt.")
    angefragt = sum(n.stand == "angefragt" for a in k.auftraege for n in a.nachtraege)
    zeile(angefragt, "Ein Nachtrag", "Nachträge", "ohne eure Entscheidung.")
    if p.foerderung and not p.foerderung_da:
        out.append(f"{euro(p.foerderung)} Förderung noch nicht angekommen.")
    geplant = sum(r.geplant and not r.ruht for r in rechnungen)
    mehr = "Im Investitionsplan zählt sie weiter. Kommt keine Rechnung mehr, lösche sie."
    if geplant > 1:
        mehr = "Im Investitionsplan zählen sie weiter. Kommt keine Rechnung mehr, lösche sie."
    zeile(geplant, "Eine geplante Zahlung", "geplante Zahlungen", f"noch offen. {mehr}")
    schritte = sum(not s.erledigt for s in pr.alle(con, Schritt, p.id))
    zeile(schritte, "Ein Schritt", "Schritte", "nicht abgehakt. Die Liste bleibt stehen.")
    return out


def _abschluss(request: Request, con, pid: int, werte=None, fehler=""):
    p = _holen(con, Projekt, pid)
    je_auftrag = any(a.angenommen and a.gewaehr for a in pr.alle(con, Angebot, pid))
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
            "jahre": pr.BEI_AUFTRAEGEN if je_auftrag else "5" if firma else "0",
            "verbaut": p.verbaut,
        },
        fehler=fehler,
        gewaehr=(
            *pr.GEWAEHR.items(),
            *([(pr.BEI_AUFTRAEGEN, "steht bei den Aufträgen")] if je_auftrag else ()),
        ),
        offen=_noch_offen(con, p),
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


def _werte(con, x) -> dict:
    """Ein Eintrag als Formular. Eine Rechnung steht darin wie auf dem Papier, also mit dem, was
    einbehalten oder als Skonto abgezogen wurde."""
    werte = {
        k: ("1" if w else "") if isinstance(w, bool) else "" if w is None else w
        for k, w in vars(x).items()
    }
    if isinstance(x, Angebot):
        werte |= {"betrag": eingabe(x.betrag), "lohn": eingabe(x.lohn)}
        for g in pr.wertungen(con, x.projekt_id):
            if g.angebot_id == x.id:
                werte[f"stand-{g.merkmal_id}"] = g.stand
                werte[f"aufschlag-{g.merkmal_id}"] = eingabe(g.aufschlag or None)
                werte[f"merknotiz-{g.merkmal_id}"] = g.notiz
        return werte
    behalten = pr.einbehalt_zu(con, x)
    lohn = x.lohn + x.abzug_lohn + (behalten.lohn if behalten else 0)
    werte |= {
        "betrag": eingabe(x.brutto + (behalten.betrag if behalten else 0)),
        "lohn": eingabe(lohn or None),
        "skonto": prozent_text(x.skonto) if x.skonto else "",
        "skonto_gezogen": "1" if x.abzug else "",
        "schritt": x.schritt_id or "",
        "zu": f"a{x.angebot_id}" if x.angebot_id else "0" if x.zusatz else "",
    }
    if behalten:
        werte |= {"einbehalt": eingabe(behalten.betrag), "einbehalt_bis": behalten.faellig}
        werte["einbehalt_bezahlt"] = behalten.bezahlt or ""
    if x.geplant:
        werte["datum"] = heute().isoformat()
    return werte


RECHNUNGSHAKEN = ("ueberweisung", "skonto_gezogen", "schluss")


def _felder(con, x, geplant: bool) -> dict[str, formstand.Feld]:
    """Was sich im Formular eines Angebots, einer Rechnung oder geplanten Zahlung ändern lässt."""
    felder = {"firma": "Firma", "link": "Link", "notiz": "Notiz"}
    felder["betrag"] = ("Betrag", formstand.geld)
    if isinstance(x, Angebot):
        felder |= {"gueltig": "Gültig bis", "wofuer": "Wofür?", "lohn": ("Lohn", formstand.geld)}
        felder |= {"beginn": "Frühester Termin", "bedingungen": "Zahlungsbedingungen"}
        felder["grund"] = "Warum dieses?"
        for m in pr.merkmale(con, x.projekt_id, x.wofuer):
            felder |= {
                f"stand-{m.id}": (m.name, formstand.aus(pr.WERTUNGEN)),
                f"aufschlag-{m.id}": (f"Aufschlag {m.name}", formstand.geld),
                f"merknotiz-{m.id}": f"Anmerkung {m.name}",
            }
        return felder
    zu = dict(pr.gehoert_zu(con, x.projekt_id, False, x.angebot_id))
    felder["zu"] = ("Gehört zu", formstand.aus(zu | {"0": "kommt zusätzlich"}))
    felder["faellig"] = "Wann?" if geplant else "Zahlen bis"
    if geplant:
        namen = {s.id: s.name for s in pr.alle(con, Schritt, x.projekt_id)}
        return felder | {"was": "Wofür?", "schritt": ("Schritt", formstand.aus(namen))}
    if not x.geplant:  # sonst steht dort nur vorbelegt, was es noch gar nicht gibt
        felder["datum"] = "Rechnung vom"
    return felder | {
        "bezahlt": "Bezahlt am",
        "lohn": ("Lohn", formstand.geld),
        "ueberweisung": ("Per Überweisung", formstand.ja_nein),
        "skonto": "Skonto in Prozent",
        "skonto_bis": "Skonto bis",
        "skonto_gezogen": ("Skonto abgezogen", formstand.ja_nein),
        "einbehalt": ("Einbehalten", formstand.geld),
        "einbehalt_bis": "Einbehalt auszahlen am",
        "einbehalt_bezahlt": "Einbehalt ausgezahlt am",
        "schluss": ("Schlussrechnung", formstand.ja_nein),
    }


def _bedingungen(auftraege: list[Angebot]) -> list[tuple[str, str]]:
    """Was in den Aufträgen zur Zahlung steht, zum Danebenlegen."""
    out = []
    for a in auftraege:
        if a.bedingungen:
            text = a.bedingungen
            if fund := zahlungsbedingungen.skonto(text):
                text = f"{prozent_text(fund[0])} Prozent Skonto in {fund[1]} Tagen („{text}“)"
            out.append((a.firma, text))
    return out


def _formular(
    request: Request, con, art, pid: int, x=None, werte=None, fehler="", aus=None, planen=False
):
    """`planen`: eine Zahlung, zu der es noch keine Rechnung gibt."""
    p = _holen(con, Projekt, pid)
    auftraege = [a for a in pr.alle(con, Angebot, pid) if a.angenommen]
    wird_rechnung = werte is None and isinstance(x, Rechnung) and x.geplant and not planen
    if werte is None and x:
        werte = formstand.mitgeben(_werte(con, x), _felder(con, x, planen))
    elif werte is None and art is Rechnung:
        firma = auftraege[0].firma if len(auftraege) == 1 else ""
        werte = {"datum": heute().isoformat(), "ueberweisung": "1", "firma": firma}
    if x is None and aus:  # aus einem Dokument übernommen
        werte = {**(werte or {}), "firma": aus["absender"] or aus["titel"], "link": aus["link"]}
        werte |= {"betrag": aus["betrag"]} | ({"datum": aus["datum"]} if art is Rechnung else {})
        felder = ("lohn", "faellig", "bezahlt") if art is Rechnung else ("lohn",)
        werte |= {k: aus[k] for k in felder if aus.get(k)}
    dazu = pr.schlussrest(pr.kosten_von(con, p), x) if wird_rechnung else 0
    if dazu:
        werte["betrag"] = eingabe(x.betrag + dazu)
    vorlage = "angebot" if art is Angebot else "zahlung" if planen else "rechnung"
    geplant = isinstance(x, Rechnung) and x.geplant
    merkmale = pr.merkmale(con, pid, x.wofuer) if isinstance(x, Angebot) else []
    schritte = pr.alle(con, Schritt, pid)
    return _seite(
        request,
        vorlage,
        422 if fehler else 200,
        p=p,
        x=x,
        werte=werte or {},
        fehler=fehler,
        zu=pr.gehoert_zu(
            con, pid, x is None and not planen, x.angebot_id if isinstance(x, Rechnung) else None
        ),
        zu_leer="Bitte wählen" if x is None or geplant else "noch nicht zugeordnet",
        merkmale=merkmale,
        wertungen=list(pr.WERTUNGEN.items()),
        schritte=[("", "kein Schritt")]
        + [(s.id, s.name) for s in schritte if not s.erledigt]
        # Der eigene bleibt wählbar, auch wenn er erledigt ist
        + [(s.id, s.name) for s in schritte if s.erledigt and x and s.id == werte.get("schritt")],
        bedingungen=_bedingungen(auftraege) if art is Rechnung else [],
        fundstellen=(aus or {}).get("fundstellen", []),
        lohnstelle=(aus or {}).get("lohnstelle"),
        dazu=dazu,
    )


def _zugehoerige(con, pid: int, w: dict) -> Rechnung | None:
    """Die geplante Zahlung, zu der eine neue Rechnung gehört. Sie wird ersetzt, nicht ergänzt."""
    nr = w.get("zu", "")
    if nr in ("", "0") or nr[0] == "a":
        return None
    r = pr.holen(con, Rechnung, int(nr)) if nr.isascii() and nr.isdecimal() else None
    if r is None or r.projekt_id != pid or not r.geplant:
        raise EingabeFehler("Gehört zu: Diese Zahlung ist nicht mehr offen. Bitte neu wählen.")
    return r


def _formular_speichern(request: Request, art, pid: int, x, w: dict):
    db, planen = request.app.state.db, art is Rechnung and w.get("geplant") == "1"
    try:
        with db.schreiben() as con:
            _holen(con, Projekt, pid)
            if x:
                x = _holen(con, art, x.id)
                haken = RECHNUNGSHAKEN if art is Rechnung and not planen else ()
                formstand.abgleichen(w, _werte(con, x), _felder(con, x, planen), haken)
            if art is Angebot:
                pr.angebot_speichern(con, pid, x, w)
            elif planen:
                if x and not x.geplant:
                    raise EingabeFehler("Dazu gibt es inzwischen eine Rechnung.")
                pr.zahlung_planen(con, pid, x, w, heute())
            else:
                pr.rechnung_speichern(con, pid, x or _zugehoerige(con, pid, w), w, heute())
    except EingabeFehler as f:
        with db.lesen() as con:
            return _formular(request, con, art, pid, x, w, str(f), planen=planen)
    was = "Angebot" if art is Angebot else "Zahlung" if planen else "Rechnung"
    hinweis(request, f"{was} gespeichert.")
    return _zu(f"/projekte/{pid}")


ARTEN = {"angebote": Angebot, "rechnungen": Rechnung}


def _art(name: str):
    if name not in ARTEN:
        raise HTTPException(404)
    return ARTEN[name]


def _aus_dokument(request: Request, pid: int, nr: int, betrag: int, ziel: str) -> dict:
    """Bestätigte Angaben gelten, was nur im Text steht, wird zur Auswahl angeboten."""
    with request.app.state.db.lesen() as con:
        if not nr or not mit_dokumenten(request, con):
            return {}
        aus = dokumente.uebernahme(con, nr) or unterlagen.uebernahme(con, pid, nr)
    if not aus:
        return {}
    try:
        dok = post._dokument(request, nr)
    except DienstFehler:
        dok = None
    lohn = dokumentlohn(dok.text) if dok else None
    if lohn:
        aus |= {"lohn": eingabe(lohn.cent), "lohnstelle": lohn.stelle}
    if aus["betrag"]:
        return aus
    funde = dokumentbetraege(dok.text)[:5] if dok else []
    if betrag in [f.cent for f in funde]:
        return aus | {"betrag": eingabe(betrag)}
    texte = [(euro(f.cent), f.stelle, f"{ziel}?dokument={nr}&betrag={f.cent}") for f in funde]
    return aus | {"fundstellen": texte}


@router.get("/projekte/{pid}/{name}/neu")
def neu(
    request: Request, pid: int, name: str, dokument: int = 0, geplant: int = 0, betrag: int = 0
):
    art = _art(name)
    aus = _aus_dokument(request, pid, dokument, betrag, f"/projekte/{pid}/{name}/neu")
    with request.app.state.db.lesen() as con:
        return _formular(request, con, art, pid, aus=aus, planen=art is Rechnung and geplant == 1)


@router.post("/projekte/{pid}/{name}/neu")
def neu_speichern(request: Request, pid: int, name: str, w: dict = Depends(eingaben)):
    return _formular_speichern(request, _art(name), pid, None, w)


@router.get("/projekte/{name}/{nr}")
def ansehen(request: Request, name: str, nr: int, rechnung: int = 0):
    """`rechnung=1` macht aus einer geplanten Zahlung die Rechnung dazu."""
    with request.app.state.db.lesen() as con:
        x = _holen(con, _art(name), nr)
        if isinstance(x, Rechnung) and x.einbehalt_zu:  # gehört zum Formular der Rechnung
            return _zu(f"/projekte/rechnungen/{x.einbehalt_zu}")
        planen = isinstance(x, Rechnung) and x.geplant and not rechnung
        return _formular(request, con, type(x), x.projekt_id, x, planen=planen)


@router.post("/projekte/{name}/{nr}")
def ansehen_speichern(request: Request, name: str, nr: int, w: dict = Depends(eingaben)):
    with request.app.state.db.lesen() as con:
        x = _holen(con, _art(name), nr)
        if isinstance(x, Rechnung) and x.einbehalt_zu:
            raise HTTPException(404)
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
            pr.angebot_entfernen(con, a)
        else:
            raise HTTPException(404)
        getan = pr.vergleich_abhaken(con, a.projekt_id, heute()) if tun == "annehmen" else ""
    if tun in ("annehmen", "zuruecknehmen"):
        # Kosten und Investitionsplan rechnen aus dem Zuschlag, hier ist nichts nachzutragen
        abgehakt = f" „{getan}“ ist abgehakt." if getan else ""
        text = (
            f"{a.firma} hat den Zuschlag.{abgehakt}"
            if tun == "annehmen"
            else "Der Zuschlag ist zurück."
        )
        hinweis(request, text)
    return _zu(f"/projekte/{a.projekt_id}#angebote")


@router.post("/projekte/rechnungen/{nr}/{tun}")
def rechnung_tun(request: Request, nr: int, tun: str):
    with request.app.state.db.schreiben() as con:
        r = _holen(con, Rechnung, nr)
        if tun in ("bezahlt", "skonto"):
            pr.bezahlen(con, r, heute(), mit_skonto=tun == "skonto")
        elif tun == "entfernen":
            pr.entfernen(con, Rechnung, nr)
        else:
            raise HTTPException(404)
    if tun != "entfernen":
        mehr = " Skonto ist abgezogen." if tun == "skonto" else ""
        hinweis(request, f"Heute als Tag der Zahlung eingetragen.{mehr}")
        return _zu(f"/projekte/{r.projekt_id}")
    return _zu(f"/projekte/{r.projekt_id}#kosten")
