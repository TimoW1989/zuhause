"""Investitionsplan: liest Projekte und Finanzen zusammen und verschiebt Vorhaben.

Kosten, Förderung und Termine gehören dem Projekt, Konten und Rücklage den Finanzen. Hier wird
nichts davon ein zweites Mal gespeichert. Was Konten oder Rücklage verrät, zeigen die Seiten erst
hinter dem zweiten Schloss (app/schutz.py).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date

from app import einstellungen, finanzen
from app import finanzen_rechnen as fr
from app import investition_rechnen as ir
from app import projekte as pr
from app.geld import euro, euro_rund, plus_monate
from app.investition_rechnen import Finanzierung, Jahr, Monat, Vorhaben, Zahlung
from app.projekte import Angebot, Kosten, Nachtrag, Projekt, Rechnung

FIN_JAHRE, FIN_ZINS = 5, 4000  # Annahme, wenn noch nichts eingetragen ist: 4 %
NOTGROSCHEN = "notgroschen"

# --- Lesen -------------------------------------------------------------------------------------


def _zahlung(r: Rechnung, laeuft: bool) -> Zahlung:
    # Bevor es losgeht, sagt ein Schritt noch nichts über den Termin
    return Zahlung(r.betrag, r.termin if laeuft else r.faellig, r.geplant, r.bezahlt, r.titel)


def _vorhaben(p: Projekt, angebote: list[Angebot], rechnungen: list[Rechnung], k: Kosten, kredit):
    gewerke = pr.gewerke(angebote)
    laeuft = p.lage not in ("idee", "geplant")
    return Vorhaben(
        id=p.id,
        name=p.name,
        stand=p.lage,
        dringend=p.dringend,
        jahr=p.jahr,
        schaetzung=p.schaetzung,
        zusagen=k.sicher,
        auftrag=k.beauftragt,
        risiko=k.risiko,
        vergeben=bool(gewerke) and all(liste[0].angenommen for _, liste in gewerke),
        zahlungen=tuple(_zahlung(r, laeuft) for r in rechnungen if not r.ruht),
        foerderung=p.foerderung,
        foerderung_am=p.foerderung_am,
        foerderung_da=p.foerderung_da,
        fin=Finanzierung(p.fin_betrag, p.fin_jahre, p.fin_zins, p.fin_da, kredit)
        if p.fin_betrag
        else None,
        abschluss=p.abschluss,
    )


def _projekte(con: sqlite3.Connection) -> list[Projekt]:
    return sorted(pr.alle(con, Projekt), key=lambda p: (p.reihe, p.id))


def vorhaben(con: sqlite3.Connection) -> list[Vorhaben]:
    """Alle Projekte in der Reihenfolge des Plans, auch fertige: Von ihnen kann Geld offen sein."""
    angebote, rechnungen = pr.alle(con, Angebot), pr.alle(con, Rechnung)
    nachtraege, wertungen = pr.alle(con, Nachtrag), pr.wertungen(con)
    mit_kredit = {k.projekt_id for k in finanzen.kredite(con)}
    return [
        _vorhaben(
            p,
            [a for a in angebote if a.projekt_id == p.id],
            [r for r in rechnungen if r.projekt_id == p.id],
            pr.kosten(p, angebote, rechnungen, nachtraege, wertungen),
            p.id in mit_kredit,
        )
        for p in _projekte(con)
    ]


def im_plan(v: Vorhaben) -> bool:
    return v.stand in ("idee", "geplant", "laeuft")


@dataclass(frozen=True)
class Geld:
    konten: list[str]  # die zählen
    summe: int = 0
    stand: date | None = None  # der älteste ihrer Stände
    stand_bis: date | None = None  # der neueste
    bezahlt: list[tuple[str, int]] = field(default_factory=list)  # seitdem, noch nicht im Stand
    erhalten: list[tuple[str, int]] = field(default_factory=list)
    notgroschen: int = 0
    reserviert: int = 0  # für andere Sparziele

    @property
    def abgegangen(self) -> int:
        return sum(b for _, b in self.bezahlt)

    @property
    def dazugekommen(self) -> int:
        return sum(b for _, b in self.erhalten)

    @property
    def frei(self) -> int:
        """Ohne Konto ist nichts bekannt, dann fehlt auch kein Notgroschen."""
        if not self.konten:
            return 0
        bestand = self.summe - self.abgegangen + self.dazugekommen
        return bestand - self.notgroschen - self.reserviert


def notgroschen(con: sqlite3.Connection) -> int:
    return einstellungen.lesen(con, NOTGROSCHEN, 0)


def geld(con: sqlite3.Connection, mit_projekten: bool = True) -> Geld:
    """Kontostände gelten ab ihrem Tag. Haben die Konten verschiedene Stände, gilt der älteste:
    Lieber zieht der Plan eine Rechnung zu lange ab als zu früh nicht mehr."""
    konten = [k for k in finanzen.konten(con) if k["zaehlt"] and k["tag"]]
    if not konten:
        return Geld([], notgroschen=notgroschen(con))
    seit = min((k["tag"], k["zeit"]) for k in konten)

    def danach(tag: date | None, zeit: str) -> bool:
        if not tag or tag < seit[0]:
            return False
        return tag > seit[0] or bool(zeit and seit[1] and zeit > seit[1])

    bezahlt, erhalten = [], []
    if mit_projekten:
        projekte = {p.id: p for p in pr.alle(con, Projekt)}
        bezahlt = [
            (f"{r.titel}, {projekte[r.projekt_id].name}", r.betrag)
            for r in pr.alle(con, Rechnung)
            if danach(r.bezahlt, r.bezahlt_zeit)
        ]
        for p in projekte.values():
            if p.foerderung and danach(p.foerderung_da, p.foerderung_zeit):
                erhalten.append((f"Förderung, {p.name}", p.foerderung))
            if p.fin_betrag and danach(p.fin_da, p.fin_zeit):
                erhalten.append((f"Kredit, {p.name}", p.fin_betrag))
    return Geld(
        [k["name"] for k in konten],
        sum(k["betrag"] for k in konten),
        seit[0],
        max(k["tag"] for k in konten),
        bezahlt,
        erhalten,
        notgroschen(con),
        sum(z.vorhanden for z in finanzen.ziele(con) if not z.projekt_id),
    )


@dataclass(frozen=True)
class Lage:
    geld: Geld
    vorhaben: list[Vorhaben]
    monate: list[Monat]
    jahre: list[Jahr]
    hat_einnahmen: bool
    gruende: dict[int, str]  # Jahr → warum die Rücklage anders ist als im Vorjahr
    heute: date

    @property
    def urteil(self) -> bool:
        """Ohne Konto und ohne Einnahmen lässt sich nicht sagen, ob etwas reicht."""
        return bool(self.geld.konten) or self.hat_einnahmen

    @property
    def veraltet(self) -> bool:
        return bool(self.geld.stand) and plus_monate(self.geld.stand, 1) <= self.heute

    def jahr(self, jahr: int | None) -> Jahr | None:
        return next((j for j in self.jahre if j.jahr == jahr), None)


def _gruende(posten, kredite, ziele, heute: date) -> dict[int, str]:
    """Was im Vorjahr oder in diesem Jahr endet, verändert die Rücklage."""
    enden = []
    for k in kredite:
        if ende := fr.tilgungsplan(k).ende:
            enden.append((ende, f"{k.name} ist im {finanzen.monat_text(ende)} abbezahlt"))
    enden += [
        (p.schluss, f"{p.name} endet im {finanzen.monat_text(p.schluss)}")
        for p in posten
        if p.schluss and p.monate
    ]
    enden += [
        (z.bis, f"das Sparziel {z.name} endet im {finanzen.monat_text(z.bis)}")
        for z in ziele
        if z.bis and z.offen and not z.projekt_id
    ]
    return {
        jahr: ", ".join(
            text
            for ende, text in sorted(enden)
            if ende >= heute and (ende.year == jahr or (ende.year == jahr - 1 and ende.month < 12))
        )
        for jahr in ir.jahre(heute)
    }


def lage(con: sqlite3.Connection, heute: date, mit_projekten: bool = True) -> Lage:
    posten, kredite, ziele = finanzen.posten(con), finanzen.kredite(con), finanzen.ziele(con)
    budget = sum(finanzen.budgets(con).values())
    g = geld(con, mit_projekten)
    monate = ir.monatsfolge(posten, kredite, budget, ziele, heute, g.stand, g.stand_bis)
    liste = vorhaben(con) if mit_projekten else []
    return Lage(
        g,
        liste,
        monate,
        ir.rechne(liste, g.frei, monate, heute),
        any(p.einnahme for p in posten),
        _gruende(posten, kredite, ziele, heute),
        heute,
    )


def zahlungen(liste: list[Vorhaben], heute: date) -> tuple[list[fr.Zahlung], list[fr.Zahlung]]:
    """Offene Projektzahlungen und Förderungen mit Tag, für die Vorschau der Finanzen."""
    ab, zu = [], []
    for v in liste:
        ab += [
            fr.Zahlung(tag, f"{z.name}, {v.name}", z.betrag) for _, tag, z in v.offene(heute) if tag
        ]
        if tag := v.auszahlung(heute):
            zu.append(fr.Zahlung(tag, f"Förderung, {v.name}", v.foerderpaar[1]))
    return sorted(ab, key=lambda z: z.tag), zu


# --- Ändern ------------------------------------------------------------------------------------


def platz(con: sqlite3.Connection, pid: int, um: int = 0, vor: int | None = None) -> None:
    """Eine Stelle nach oben oder unten, oder an die Stelle eines anderen Vorhabens."""
    ids = [p.id for p in _projekte(con) if p.lage in ("idee", "geplant", "laeuft")]
    if pid not in ids or (vor is not None and vor not in ids):
        return
    alt = ids.index(pid)
    neu = ids.index(vor) if vor is not None else max(alt + um, 0)
    ids.insert(neu, ids.pop(alt))
    for nr, i in enumerate(ids, 1):
        pr.speichern(con, Projekt, i, reihe=nr)


def in_jahr(con: sqlite3.Connection, pid: int, jahr: int | None, heute: date) -> bool:
    """Geplante Zahlungen und die Förderung rücken um gleich viele Jahre mit."""
    v = next((v for v in vorhaben(con) if v.id == pid), None)
    if v is None or not v.beweglich or v.jahr == jahr:
        return False
    if jahr is not None and jahr not in ir.jahre(heute):
        return False
    rechnungen = pr.alle(con, Rechnung, pid)  # auch, was nach einem Zuschlag wieder gälte
    v = replace(v, zahlungen=tuple(_zahlung(r, False) for r in rechnungen))
    neu = ir.verschoben(v, jahr, heute)
    pr.speichern(con, Projekt, pid, jahr=jahr, foerderung_am=neu.foerderung_am)
    for r, z in zip(rechnungen, neu.zahlungen, strict=True):
        if r.faellig != z.faellig:
            pr.speichern(con, Rechnung, r.id, faellig=z.faellig)
    return True


def finanzieren(con: sqlite3.Connection, jahr: int, heute: date) -> tuple[Vorhaben, int] | None:
    """Legt den Fehlbetrag des Jahres als geplante Finanzierung an das teuerste Vorhaben."""
    j = lage(con, heute).jahr(jahr)
    if j is None or (angebot := ir.zu_finanzieren(j, heute)) is None:
        return None
    v, summe = angebot
    fin = mit_finanzierung(v, summe).fin
    werte = {"fin_betrag": fin.betrag, "fin_jahre": fin.jahre, "fin_zins": fin.zins}
    pr.speichern(con, Projekt, v.id, **werte)
    return v, summe


def mit_finanzierung(v: Vorhaben, summe: int) -> Vorhaben:
    alt = v.fin or Finanzierung(0, FIN_JAHRE, FIN_ZINS)
    return replace(v, fin=replace(alt, betrag=alt.betrag + summe))


def vorschlag_uebernehmen(con: sqlite3.Connection, heute: date) -> list[tuple[Vorhaben, int, int]]:
    la = lage(con, heute)
    neu = [
        (v, von, nach)
        for v, von, nach in ir.vorschlag(la.vorhaben, la.geld.frei, la.monate, heute)
        if nach
    ]
    for v, _, nach in neu:
        in_jahr(con, v.id, nach, heute)
    return neu


def zuruecknehmen(con: sqlite3.Connection, merk: dict, heute: date) -> bool:
    """Macht nur rückgängig, was seitdem niemand anders geändert hat."""
    getan = False
    for pid, alt, neu in merk.get("jahre", ()):
        p = pr.holen(con, Projekt, pid)
        if p and p.jahr == neu:
            # Aus einem vergangenen Jahr ging es vom laufenden aus los
            in_jahr(con, pid, max(alt, heute.year) if alt else None, heute)
            pr.speichern(con, Projekt, pid, jahr=alt)
            getan = True
    for pid, alt, neu in merk.get("fin", ()):
        p = pr.holen(con, Projekt, pid)
        if p and [p.fin_betrag, p.fin_jahre, p.fin_zins] == list(neu):
            werte = dict(zip(("fin_betrag", "fin_jahre", "fin_zins"), alt, strict=True))
            pr.speichern(con, Projekt, pid, **werte)
            getan = True
    return getan


# --- Anzeigen ----------------------------------------------------------------------------------


def kurz(wert: int) -> str:
    """Ganze Euro, kleine Beträge genau: „Es fehlen 0 €“ wäre keine Auskunft."""
    return euro(wert) if 0 < abs(wert) < 100_00 and wert % 100 else euro_rund(wert)


def auf(wert: int) -> str:
    """Wie `kurz`, aber aufgerundet, für alles, was fehlt."""
    return kurz(wert) if wert < 100_00 else euro_rund(-(-wert // 100) * 100)


def spanne(paar: Iterable[int], text=kurz) -> str:
    """„4.000 bis 6.000 €“, der kleinere Wert zuerst."""
    a, b = (text(w) for w in sorted(paar))
    return a if a == b else f"{a.removesuffix(chr(160) + '€')} bis {b}"


def kosten_text(v: Vorhaben, heute: date) -> str:
    """Eine Zeile zu dem, was noch kommt, ohne Angaben aus den Finanzen."""
    if v.unbekannt and not v.verplant:
        text = "Kosten fehlen noch"
    elif v.stand == "laeuft":
        text = f"läuft, noch {spanne(v.noch(heute))} zu zahlen"
    elif v.vergeben:
        text = f"{kurz(v.auftrag)} beauftragt"
        if v.gesamt != (v.auftrag, v.auftrag):
            text += f", zusammen {spanne(v.gesamt)}"
    else:
        text = spanne(v.gesamt)
    if v.foerderung_offen:
        text += f", Förderung {kurz(v.foerderung)}"
    if v.fin:
        text += f", {kurz(v.fin.betrag)} finanziert"
    return text


def netto(v: Vorhaben, heute: date) -> tuple[int, int]:
    """Was noch zu zahlen ist, abzüglich der offenen Förderung."""
    noch, dazu = v.noch(heute), v.foerderpaar if v.foerderung_offen else (0, 0)
    return (max(noch[0] - dazu[0], 0), max(noch[1] - dazu[1], 0))


def jahrwahl(jahr: int | None, heute: date) -> list[tuple[int | str, str]]:
    """Für das Auswahlfeld. Ein vergangenes oder fernes Jahr bleibt wählbar, solange es dasteht."""
    wahl = [(j, str(j)) for j in ir.jahre(heute)]
    if jahr and jahr not in ir.jahre(heute):
        wahl.insert(0, (jahr, f"{jahr}, vorbei" if jahr < heute.year else str(jahr)))
    return [*wahl, ("", "ohne Jahr")]


def und(worte: list[str]) -> str:
    return worte[0] if len(worte) == 1 else f"{', '.join(worte[:-1])} und {worte[-1]}"


def satz(j: Jahr, urteil: bool = True) -> str:
    if not urteil:
        return ""
    fehlt = sorted(j.fehlt)
    if j.stand == "ok":
        text = "Passt" if j.kosten else "Nichts geplant"
        if j.kosten and j.saldo[0] != j.saldo[1]:
            text += " auch im teuren Fall"
        return f"{text}. Übrig bleiben {spanne(j.saldo)}."
    wo = "Noch im Minus aus dem Vorjahr" if j.zuerst else "Ohne Vorhaben im Minus"
    if j.stand == "knapp" and not j.kosten:
        return f"{wo}: Im teuren Fall fehlen {auf(fehlt[1])}."
    if j.stand == "knapp":
        return f"Passt nur im günstigen Fall. Im teuren fehlen {auf(fehlt[1])}."
    if j.kosten:
        return f"Passt nicht. Es fehlen {spanne(fehlt, auf)}."
    return f"{wo}: Es fehlen {spanne(fehlt, auf)}."
