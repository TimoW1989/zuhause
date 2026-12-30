"""Rechenregeln des Investitionsplans, ohne Datenbank. Alle Beträge in Cent.

Paare sind immer (günstiger Fall, teurer Fall). Bezahltes zählt nicht mehr, es ist vom Konto
abgegangen. Was fehlt, geht als Minus ins nächste Jahr mit.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from app.finanzen_rechnen import (
    Kredit,
    Posten,
    Ziel,
    annuitaet,
    normaler_monat,
    ruecklage_monatlich,
    sparrate,
    tilgungsplan,
    vorschau,
    zahlungen,
)
from app.finanzen_rechnen import Ruecklage as _Ruecklage
from app.geld import monatsanfang, monatsende, plus_monate

ANZAHL = 6  # so viele Jahre, das laufende eingeschlossen
NACHTRAG_MAX = 3  # so viele Monate seit dem Kontostand werden geschätzt, mehr wäre geraten
Paar = tuple[int, int]


@dataclass(frozen=True)
class Zahlung:
    betrag: int
    faellig: date | None = None
    geplant: bool = False  # es liegt noch keine Rechnung vor
    bezahlt: date | None = None
    name: str = ""


@dataclass(frozen=True)
class Finanzierung:
    betrag: int
    jahre: int
    zins: int  # Tausendstel Prozent
    da: date | None = None  # ausgezahlt, das Geld steckt im Kontostand
    kredit: bool = False  # als Kredit eingetragen, dort zählt die Rate

    @property
    def rate(self) -> int:
        return annuitaet(self.betrag, self.zins, self.jahre * 12)

    @property
    def zinsen(self) -> int:
        return max(self.rate * self.jahre * 12 - self.betrag, 0)


@dataclass(frozen=True)
class Vorhaben:
    id: int
    name: str
    stand: str = "idee"  # idee, geplant, laeuft, fertig, verworfen
    dringend: str = "kann"
    jahr: int | None = None
    schaetzung: Paar | None = None
    zusagen: int = 0  # das kostet es mindestens: Aufträge und was sonst schon feststeht
    auftrag: int = 0  # davon beauftragt, mit freigegebenen Nachträgen; nur zum Anzeigen
    risiko: int = 0  # angefragte Nachträge und Fehlendes, zählt nur im teuren Fall
    vergeben: bool = False  # für jedes Gewerk ist eines angenommen
    zahlungen: tuple[Zahlung, ...] = ()
    foerderung: int = 0
    foerderung_am: date | None = None
    foerderung_da: date | None = None
    fin: Finanzierung | None = None
    abschluss: date | None = None

    @property
    def beweglich(self) -> bool:
        """Lässt sich im Plan verschieben."""
        return self.stand in ("idee", "geplant")

    @property
    def verplant(self) -> int:
        """Rechnungen und geplante Zahlungen, bezahlt oder nicht."""
        return sum(z.betrag for z in self.zahlungen)

    @property
    def bezahlt(self) -> int:
        return sum(z.betrag for z in self.zahlungen if z.bezahlt)

    @property
    def gesamt(self) -> Paar:
        """Angebote schlagen die Schätzung, sobald alles vergeben ist. Was schon in Rechnungen und
        im Zahlungsplan steht, kostet es mindestens."""
        if self.stand in ("fertig", "verworfen"):
            return (self.verplant, self.verplant)
        von, bis = (0, 0) if self.vergeben else self.schaetzung or (0, 0)
        unten = max(self.zusagen, self.verplant)
        return (max(von, unten), max(bis, unten + self.risiko))

    @property
    def unbekannt(self) -> bool:
        """Niemand hat gesagt, was es kostet."""
        return (
            self.stand not in ("fertig", "verworfen") and not self.vergeben and not self.schaetzung
        )

    def planjahr(self, heute: date) -> int | None:
        """Wann zählt, was noch keinen Termin hat. Ein vergangenes Jahr rückt ins laufende."""
        if self.stand in ("fertig", "verworfen"):
            return None
        if self.jahr is None:
            return heute.year if self.stand == "laeuft" else None
        return max(self.jahr, heute.year)

    def offene(self, heute: date) -> list[tuple[int, date | None, Zahlung]]:
        """Offene Zahlungen mit Jahr und, wenn bekannt, Tag. Überfälliges ist heute dran."""
        jahr, ergebnis = self.planjahr(heute), []
        for z in self.zahlungen:
            if z.bezahlt:
                continue
            if z.geplant and (self.stand == "verworfen" or (self.beweglich and jahr is None)):
                continue
            # Eine Rechnung ohne Frist ist sofort fällig
            tag = z.faellig or (None if z.geplant else heute)
            if tag:
                tag = max(tag, heute)
                ergebnis.append((tag.year, tag, z))
            else:
                ergebnis.append((jahr or heute.year, None, z))
        return ergebnis

    def rest(self, heute: date) -> Paar:
        """Was über Rechnungen und Zahlungsplan hinaus noch kommt."""
        if self.planjahr(heute) is None:
            return (0, 0)
        return (self.gesamt[0] - self.verplant, self.gesamt[1] - self.verplant)

    def kosten(self, heute: date) -> dict[int, Paar]:
        je_jahr: dict[int, Paar] = {}
        posten = [(jahr, (z.betrag, z.betrag)) for jahr, _, z in self.offene(heute)]
        if (jahr := self.planjahr(heute)) is not None:
            posten.append((jahr, self.rest(heute)))
        for jahr, (a, b) in posten:
            vorher = je_jahr.get(jahr, (0, 0))
            je_jahr[jahr] = (vorher[0] + a, vorher[1] + b)
        return {jahr: k for jahr, k in je_jahr.items() if k[1]}

    def noch(self, heute: date) -> Paar:
        """Alles, was für dieses Vorhaben noch zu zahlen ist, ohne Förderung."""
        k = list(self.kosten(heute).values())
        if self.planjahr(heute) is None and self.beweglich:
            return (self.gesamt[0] - self.bezahlt, self.gesamt[1] - self.bezahlt)
        return (sum(a for a, _ in k), sum(b for _, b in k))

    # --- Förderung ---

    @property
    def foerderung_offen(self) -> bool:
        return bool(self.foerderung and not self.foerderung_da and self.stand != "verworfen")

    @property
    def foerderpaar(self) -> Paar:
        """Mehr als die Kosten gibt es nicht, auch wenn es günstiger wird als gedacht."""
        if self.stand == "fertig" and not self.verplant:
            return (self.foerderung, self.foerderung)
        return (min(self.foerderung, self.gesamt[0]), min(self.foerderung, self.gesamt[1]))

    def auszahlung(self, heute: date) -> date | None:
        """Wann die offene Förderung zählt: nie vor dem Vorhaben und nie in der Vergangenheit."""
        if not self.foerderung_offen or self.foerderung_am is None:
            return None
        jahr = self.planjahr(heute)
        if self.beweglich and jahr is None:
            return None
        tag = max(self.foerderung_am, heute)
        if self.beweglich and tag.year < jahr:
            tag = plus_monate(tag, 12 * (jahr - tag.year))
        return tag

    # --- Finanzierung ---

    def kreditjahr(self, heute: date) -> int | None:
        """In diesem Jahr kommt das geliehene Geld dazu. `None`: schon da oder nicht geplant."""
        if not self.fin or self.fin.da or self.fin.kredit:
            return None
        return self.planjahr(heute)

    def rate(self, jahr: int, heute: date) -> int:
        """Monatsrate der geplanten Finanzierung, ab dem Folgejahr."""
        if not self.fin or self.fin.kredit:
            return 0
        if self.fin.da:
            start = self.fin.da.year
        elif self.stand == "fertig":
            start = self.jahr or (self.abschluss or heute).year
        else:
            start = self.planjahr(heute)
        if start is None or not start < jahr <= start + self.fin.jahre:
            return 0
        return self.fin.rate


def verschoben(v: Vorhaben, jahr: int | None, heute: date) -> Vorhaben:
    """In ein anderes Jahr. Geplante Zahlungen und Förderung behalten ihren Abstand."""
    alt = v.planjahr(heute)
    um = 12 * (jahr - alt) if jahr and alt else 0
    if not um:
        return replace(v, jahr=jahr)

    def rueck(tag: date | None) -> date | None:
        return plus_monate(tag, um) if tag else None

    return replace(
        v,
        jahr=jahr,
        foerderung_am=v.foerderung_am if v.foerderung_da else rueck(v.foerderung_am),
        zahlungen=tuple(
            replace(z, faellig=rueck(z.faellig)) if z.geplant and not z.bezahlt else z
            for z in v.zahlungen
        ),
    )


# --- Was im Monat dazukommt ----------------------------------------------------------------------


@dataclass(frozen=True)
class Monat:
    beginn: date
    normal: int = 0  # frei in einem normalen Monat
    sparen: int = 0  # geht an andere Sparziele
    einmalig: tuple[tuple[str, int], ...] = ()  # geplante Ausgaben aus den Verträgen
    nachtrag: int = 0  # nur im laufenden Monat: so viele Monate seit dem Kontostand stecken darin

    @property
    def nachgeholt(self) -> list[date]:
        return [monatsanfang(self.beginn, -i) for i in range(self.nachtrag)]

    @property
    def ruecklage(self) -> int:
        return self.normal - self.sparen

    @property
    def bleibt(self) -> int:
        return self.ruecklage - sum(b for _, b in self.einmalig)


def seit_stand(stand: date | None, heute: date) -> int:
    """Volle Monate nach dem Kontostand, der laufende eingeschlossen, höchstens NACHTRAG_MAX."""
    if stand is None:
        return 0
    monate = (heute.year - stand.year) * 12 + heute.month - stand.month
    return min(max(monate, 0), NACHTRAG_MAX)


def monatsfolge(
    posten: list[Posten],
    kredite: list[Kredit],
    budget: int,
    ziele: list[Ziel],
    heute: date,
    stand: date | None = None,
    stand_bis: date | None = None,
) -> list[Monat]:
    """Vom laufenden Monat bis Dezember des letzten Planjahres. `stand` und `stand_bis` sind der
    älteste und der neueste Kontostand, mit dem der Plan anfängt.

    Leitregel: Ein Tag, an dem nichts passiert, ändert den Plan nicht. Ein Kontostand vom
    30. Dezember enthält vom Januar nichts, also zählt der Januar auch am 2. März noch, sonst
    fehlte seine Rücklage überall. Ist der Stand aus dem laufenden Monat, steckt dessen Geld ganz
    oder teilweise schon darin und der Monat zählt nicht.

    Damit nichts doppelt zählt und keine Ersparnis erfunden wird:
    - gezählt wird ab dem neuesten Stand, höchstens NACHTRAG_MAX Monate, mit den Verträgen von
      heute; das bleibt eine Schätzung und steht so auf der Seite
    - in „heute frei“ kommt sie nie, dort steht nur, was wirklich auf den Konten war
    - die Sparraten dieser Monate fehlen nicht: Was am Ziel noch offen ist, verteilt sich schon
      auf die Monate, die kommen
    - einmalige Ausgaben seit dem ältesten Stand zählen weiter, wie bezahlte Rechnungen

    Ohne Einnahmen ist nichts über die Rücklage bekannt, sie zählt dann nicht.
    """
    nachtrag = seit_stand(stand_bis, heute) if any(p.einnahme for p in posten) else 0
    anzahl = ANZAHL * 12 - heute.month + 1
    plaene = [(k, tilgungsplan(k)) for k in kredite]
    hat_einnahmen = any(p.einnahme for p in posten)
    offen = {i: z.offen for i, z in enumerate(ziele) if z.bis and not z.projekt_id}
    raten = {i: sparrate(ziele[i], heute) or 0 for i in offen}
    ergebnis = []
    for nr, m in enumerate(vorschau(posten, kredite, budget, heute, anzahl)):
        ab = min(stand + timedelta(days=1), heute) if nr == 0 and stand else max(m.beginn, heute)
        bis = monatsende(m.beginn)
        einmalig = tuple(
            (p.name, p.betrag)
            for p in posten
            if not p.einnahme and not p.monate and zahlungen(p, ab, bis)
        )
        if nr == 0 and not nachtrag:
            ergebnis.append(Monat(m.beginn, einmalig=einmalig))
            continue
        normal = 0
        if hat_einnahmen:
            r = _Ruecklage(ruecklage_monatlich(posten, plaene, m.beginn), 0)
            normal = normaler_monat(posten, m, r)
        if nr == 0:
            ergebnis.append(Monat(m.beginn, normal * nachtrag, 0, einmalig, nachtrag))
            continue
        sparen = 0
        for i in offen:
            teil = min(raten[i], offen[i])
            offen[i] -= teil
            sparen += teil
        ergebnis.append(Monat(m.beginn, normal, sparen, einmalig))
    return ergebnis


# --- Jahre -------------------------------------------------------------------------------------


@dataclass
class Jahr:
    jahr: int
    monate: int = 12  # so viele bringen Rücklage
    nachtrag: int = 0  # so viele davon liegen zwischen Kontostand und heute, geschätzt
    ruecklage: int = 0
    einmalig: list[tuple[str, int]] = field(default_factory=list)
    raten: int = 0
    kosten: list[tuple[Vorhaben, Paar]] = field(default_factory=list)
    foerderung: list[tuple[Vorhaben, Paar]] = field(default_factory=list)
    kredite: list[tuple[Vorhaben, int]] = field(default_factory=list)
    uebertrag: Paar = (0, 0)
    verfuegbar: Paar = (0, 0)
    saldo: Paar = (0, 0)
    zuerst: int | None = None  # dieses frühere Jahr ist der Grund für das Minus

    @property
    def summe(self) -> Paar:
        return (sum(k[0] for _, k in self.kosten), sum(k[1] for _, k in self.kosten))

    @property
    def fehlt(self) -> Paar:
        return (max(-self.saldo[0], 0), max(-self.saldo[1], 0))

    @property
    def stand(self) -> str:
        """ok, knapp (reicht nur im günstigen Fall) oder fehlt."""
        guenstig, teuer = self.fehlt
        return "fehlt" if guenstig and teuer else "knapp" if guenstig or teuer else "ok"


def jahre(heute: date) -> range:
    return range(heute.year, heute.year + ANZAHL)


def rechne(
    vorhaben: Sequence[Vorhaben], start: int, monate: Sequence[Monat], heute: date
) -> list[Jahr]:
    """`start`: heute frei für Vorhaben. Jedes Jahr nimmt mit, was das vorige übrig lässt."""
    kosten = [(v, v.kosten(heute)) for v in vorhaben]
    auszahlung = [(v, v.auszahlung(heute)) for v in vorhaben]
    uebertrag, ergebnis = (start, start), []
    for jahr in jahre(heute):
        eigene = [m for m in monate if m.beginn.year == jahr]
        volle = sum(m.beginn > heute for m in eigene)
        davor = [tag for m in eigene for tag in m.nachgeholt]
        j = Jahr(
            jahr,
            monate=volle + len(davor),
            nachtrag=len(davor),
            ruecklage=sum(m.ruecklage for m in eigene),
            einmalig=[e for m in eigene for e in m.einmalig],
            raten=sum(
                volle * v.rate(jahr, heute) + sum(v.rate(tag.year, heute) for tag in davor)
                for v in vorhaben
            ),
            kosten=[
                (v, k.get(jahr, (0, 0)))
                for v, k in kosten
                if jahr in k or v.planjahr(heute) == jahr
            ],
            foerderung=[(v, v.foerderpaar) for v, tag in auszahlung if tag and tag.year == jahr],
            kredite=[(v, v.fin.betrag) for v in vorhaben if v.kreditjahr(heute) == jahr],
            uebertrag=uebertrag,
        )
        fest = j.ruecklage - j.raten - sum(b for _, b in j.einmalig)
        fest += sum(b for _, b in j.kredite)
        j.verfuegbar = tuple(
            uebertrag[c] + fest + sum(f[c] for _, f in j.foerderung) for c in (0, 1)
        )
        uebertrag = j.saldo = tuple(j.verfuegbar[c] - j.summe[c] for c in (0, 1))
        if ergebnis and max(j.fehlt) and max(ergebnis[-1].fehlt):
            j.zuerst = ergebnis[-1].zuerst or ergebnis[-1].jahr
        ergebnis.append(j)
    return ergebnis


def danach(vorhaben: Sequence[Vorhaben], heute: date) -> Paar:
    """Kosten hinter dem letzten Planjahr."""
    letztes = jahre(heute)[-1]
    spaeter = [k for v in vorhaben for jahr, k in v.kosten(heute).items() if jahr > letztes]
    return (sum(a for a, _ in spaeter), sum(b for _, b in spaeter))


def zu_finanzieren(j: Jahr, heute: date) -> tuple[Vorhaben, int] | None:
    """Das teuerste Vorhaben des Jahres und wie viel davon ein Kredit decken müsste."""
    if j.zuerst or not j.fehlt[1]:
        return None
    wahl = []
    for v, k in j.kosten:
        if v.planjahr(heute) != j.jahr or (v.fin and (v.fin.da or v.fin.kredit)):
            continue
        offen = k[1] - (v.fin.betrag if v.fin else 0)
        if offen > 0:
            wahl.append((offen, v))
    if not wahl:
        return None
    offen, v = max(wahl, key=lambda x: x[0])
    return v, min(-(-j.fehlt[1] // 100) * 100, offen)


def vorschlag(
    vorhaben: Sequence[Vorhaben], start: int, monate: Sequence[Monat], heute: date
) -> list[tuple[Vorhaben, int, int | None]]:
    """Der Reihe nach jedes Vorhaben ins früheste Jahr ab seinem Wunschjahr, in dem es im teuren
    Fall kein Loch reißt oder vergrößert. Was läuft oder nur noch Rechnungen offen hat, steht fest.

    Liefert nur, was sich ändert oder nirgends passt (`None`).
    """

    def fehlt(liste: list[Vorhaben]) -> list[int]:
        return [j.fehlt[1] for j in rechne(liste, start, monate, heute)]

    def plan(v: Vorhaben) -> bool:
        return v.beweglich and v.planjahr(heute) is not None

    fest = [v for v in vorhaben if not plan(v)]
    ergebnis = []
    for v in filter(plan, vorhaben):
        vorher, wunsch = fehlt(fest), v.planjahr(heute)
        for jahr in range(wunsch, jahre(heute).stop):
            versuch = verschoben(v, jahr, heute)
            nachher = fehlt([*fest, versuch])
            if all(n <= a for n, a in zip(nachher, vorher, strict=True)):
                break
        else:
            ergebnis.append((v, wunsch, None))
            continue  # bleibt stehen, nimmt den anderen aber kein Geld weg
        fest.append(versuch)
        if jahr != wunsch:
            ergebnis.append((v, wunsch, jahr))
    return ergebnis


# --- Die nächsten Monate -------------------------------------------------------------------------


@dataclass(frozen=True)
class Monatsstand:
    beginn: date
    zugang: int  # Rücklage nach Raten
    ab: list[tuple[str, int]]
    zu: list[tuple[str, int]]
    frei: int  # am Monatsende, im teuren Fall


def monatsstaende(
    vorhaben: Sequence[Vorhaben],
    start: int,
    monate: Sequence[Monat],
    heute: date,
    anzahl: int = 12,
) -> list[Monatsstand]:
    """Nur, was einen Tag hat. Der Rest steht in `ohne_monat`."""
    ergebnis, frei = [], start
    for i, m in enumerate(monate[:anzahl]):
        bis = monatsende(m.beginn)
        tage = [m.beginn] if i else m.nachgeholt
        raten = sum(v.rate(tag.year, heute) for v in vorhaben for tag in tage)
        ab = [
            (f"{z.name}, {v.name}" if z.name else v.name, z.betrag)
            for v in vorhaben
            for _, tag, z in v.offene(heute)
            if tag and m.beginn <= tag <= bis
        ]
        ab += m.einmalig
        zu = [
            (f"Förderung, {v.name}", v.foerderpaar[1])
            for v in vorhaben
            if (tag := v.auszahlung(heute)) and m.beginn <= tag <= bis
        ]
        zugang = m.ruecklage - raten
        frei += zugang + sum(b for _, b in zu) - sum(b for _, b in ab)
        ergebnis.append(Monatsstand(m.beginn, zugang, ab, zu, frei))
    return ergebnis


def ohne_monat(vorhaben: Sequence[Vorhaben], heute: date) -> list[tuple[int, Vorhaben, Paar]]:
    """Kosten in den nächsten zwölf Monaten, für die nur das Jahr bekannt ist."""
    letztes = monatsanfang(heute, 11).year
    ergebnis = []
    for v in vorhaben:
        summen: dict[int, Paar] = {}
        for jahr, tag, z in v.offene(heute):
            if tag is None:
                a, b = summen.get(jahr, (0, 0))
                summen[jahr] = (a + z.betrag, b + z.betrag)
        if (jahr := v.planjahr(heute)) is not None:
            (a, b), rest = summen.get(jahr, (0, 0)), v.rest(heute)
            summen[jahr] = (a + rest[0], b + rest[1])
        ergebnis += [(jahr, v, k) for jahr, k in summen.items() if k[1] and jahr <= letztes]
    return sorted(ergebnis, key=lambda x: x[0])
