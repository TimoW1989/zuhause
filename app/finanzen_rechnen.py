"""Rechenregeln der Finanzen: Zahlungen, Monate, Rücklage, Sparziele, Kredit. Ohne Datenbank."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from app.geld import geteilt_auf, monate_zwischen, monatsanfang, monatsende, plus_monate

RHYTHMEN = {
    "monatlich": ("monatlich", 1),
    "quartal": ("alle 3 Monate", 3),
    "halbjahr": ("alle 6 Monate", 6),
    "jahr": ("jährlich", 12),
    "einmalig": ("einmalig", 0),
}
FRISTEN = {
    "": "keine Angabe",
    "14t": "2 Wochen",
    "1m": "1 Monat",
    "42t": "6 Wochen",
    "2m": "2 Monate",
    "3m": "3 Monate",
    "6m": "6 Monate",
}
VORLAUF = timedelta(weeks=6)


@dataclass(frozen=True)
class Posten:
    """Eine Einnahme oder Ausgabe, regelmäßig oder einmalig."""

    name: str
    betrag: int
    naechste: date
    rhythmus: str = "monatlich"
    einnahme: bool = False
    gruppe: str = "sonstiges"
    anbieter: str = ""
    ende: date | None = None
    frist: str = ""
    verlaengerung: int = 0  # Monate, 0: endet dann
    gekuendigt: bool = False
    behalten: date | None = None  # für dieses Vertragsende ist entschieden: läuft weiter
    notiz: str = ""
    dokument: str = ""
    stand: date | None = None  # an diesem Tag wurde `naechste` eingetragen
    id: int | None = None

    @property
    def monate(self) -> int:
        return RHYTHMEN[self.rhythmus][1]

    @property
    def schluss(self) -> date | None:
        """Danach wird nichts mehr gezahlt."""
        return self.ende if self.gekuendigt or not self.verlaengerung else None


def zahlungen(p: Posten, von: date, bis: date) -> list[date]:
    """Alle Zahlungstage von `von` bis `bis`, beide eingeschlossen.

    Eingetragen ist die nächste Zahlung. Die davor hat es auch gegeben, wenn sie nicht nach dem
    Tag der Eingabe liegt, sonst fehlte die Miete im laufenden Monat.
    """
    if p.schluss:
        bis = min(bis, p.schluss)
    if bis < von:
        return []
    if not p.monate:
        return [p.naechste] if von <= p.naechste <= bis else []
    frueher = p.stand is not None and plus_monate(p.naechste, -p.monate) <= p.stand
    k = max(monate_zwischen(p.naechste, von) // p.monate - 1, -1 if frueher else 0)
    tage = []
    while (tag := plus_monate(p.naechste, k * p.monate)) <= bis:
        if tag >= von:
            tage.append(tag)
        k += 1
    return tage


def naechste_zahlung(p: Posten, heute: date) -> date | None:
    if not p.monate:
        return p.naechste if p.naechste >= heute else None
    ab = max(heute, p.naechste)
    return next(iter(zahlungen(p, ab, plus_monate(ab, p.monate))), None)


# --- Verträge ----------------------------------------------------------------------------------


def vertragsende(p: Posten, heute: date) -> date | None:
    """Das laufende Ende. Verlängert sich der Vertrag, rückt es von selbst weiter."""
    if p.ende is None or p.schluss or p.ende >= heute:
        return p.ende
    k = max(monate_zwischen(p.ende, heute) // p.verlaengerung, 1)
    while (tag := plus_monate(p.ende, k * p.verlaengerung)) < heute:
        k += 1
    return tag


def kuendigen_bis(p: Posten, heute: date) -> date | None:
    ende = vertragsende(p, heute)
    if ende is None or p.gekuendigt or not p.frist or not p.verlaengerung:
        return None
    anzahl = int(p.frist[:-1])
    if p.frist[-1] == "m":
        return plus_monate(ende, -anzahl)
    return ende - timedelta(days=anzahl)


def pruefen_faellig(p: Posten, heute: date) -> tuple[date, str] | None:
    """Wofür jetzt eine Entscheidung ansteht: Tag und Anlass („kündigen“ oder „endet“)."""
    ende = vertragsende(p, heute)
    if p.einnahme or ende is None or p.gekuendigt or ende < heute or p.behalten == ende:
        return None
    if p.verlaengerung:
        tag, anlass = kuendigen_bis(p, heute), "kündigen"
        if ende != p.ende and p.verlaengerung < 3:
            return None  # läuft nur noch von Monat zu Monat, da drängt nichts
    else:
        tag, anlass = ende, "endet"
    if tag is None or not heute <= tag <= heute + VORLAUF:
        return None
    return tag, anlass


# --- Kredit ------------------------------------------------------------------------------------

MONATE_MAX = 1200


@dataclass(frozen=True)
class Kredit:
    name: str
    rest: int  # am Tag `stand`
    stand: date
    zins: int  # Tausendstel Prozent im Jahr
    rate: int  # im Monat
    bindung: date | None = None
    sonder: int = 0  # zusätzlich je Jahr
    geregelt: bool = False  # Anschluss steht
    id: int | None = None
    projekt_id: int | None = None  # ersetzt die geplante Finanzierung dieses Projekts


@dataclass(frozen=True)
class Rate:
    tag: date
    zins: int
    tilgung: int
    sonder: int
    rest: int

    @property
    def zahlung(self) -> int:
        return self.zins + self.tilgung + self.sonder


@dataclass(frozen=True)
class Plan:
    raten: tuple[Rate, ...]
    ok: bool  # der Kredit wird irgendwann fertig
    grund: str = ""

    @property
    def zinsen(self) -> int:
        return sum(r.zins for r in self.raten)

    @property
    def ende(self) -> date | None:
        return self.raten[-1].tag if self.ok and self.raten else None


def monatszins(rest: int, zins: int) -> int:
    """Kaufmännisch auf den Cent gerundet."""
    return (2 * rest * zins + 1_200_000) // 2_400_000


def tilgungsplan(k: Kredit, extra: int = 0, nach: int = 0, jaehrlich: bool = False) -> Plan:
    """Monat für Monat. `extra` kommt nach `nach` Raten dazu, einmal oder ab dann jedes Jahr."""
    einmal = 0 if jaehrlich else extra
    rest = max(k.rest - (einmal if nach == 0 else 0), 0)
    anfang, raten = rest, []
    while rest > 0:
        nr = len(raten) + 1
        zins = monatszins(rest, k.zins)
        tilgung = min(k.rate - zins, rest)
        rest -= tilgung
        sonder = k.sonder if nr % 12 == 0 else 0
        if nr == nach:
            sonder += einmal
        if jaehrlich and nr > nach and (nr - nach) % 12 == 0:
            sonder += extra
        sonder = min(sonder, rest)
        rest -= sonder
        raten.append(Rate(plus_monate(k.stand, nr), zins, tilgung, sonder, rest))
        if nr == 12 and rest >= anfang:
            return Plan((), False, "Die Rate deckt nicht einmal die Zinsen.")
        if nr == MONATE_MAX and rest > 0:
            return Plan((), False, "Mit dieser Rate dauert es länger als 100 Jahre.")
    return Plan(tuple(raten), True)


def rest_am(k: Kredit, plan: Plan, tag: date) -> int:
    """Rechnerische Restschuld. Geht der Kredit nicht auf, gilt der eingetragene Stand."""
    if not plan.ok:
        return k.rest
    bezahlt = [r for r in plan.raten if r.tag <= tag]
    return bezahlt[-1].rest if bezahlt else k.rest


@dataclass(frozen=True)
class Ersparnis:
    vorher: Plan
    nachher: Plan
    bezahlt: int  # so viele Raten sind heute schon weg

    @property
    def zinsen(self) -> int:
        return self.vorher.zinsen - self.nachher.zinsen

    @property
    def monate(self) -> int:
        return len(self.vorher.raten) - len(self.nachher.raten)


def bezahlte_raten(plan: Plan, heute: date) -> int:
    return sum(r.tag <= heute for r in plan.raten)


def sondertilgung(k: Kredit, heute: date, betrag: int, jaehrlich: bool) -> Ersparnis:
    """Vergleicht den Plan ohne und mit der zusätzlichen Zahlung ab heute."""
    vorher = tilgungsplan(k)
    if not vorher.ok:
        k = replace(k, stand=heute)
    nach = bezahlte_raten(vorher, heute)
    return Ersparnis(vorher, tilgungsplan(k, betrag, nach, jaehrlich), nach)


@dataclass(frozen=True)
class Jahr:
    jahr: int
    zins: int
    tilgung: int
    rest: int


def je_jahr(plan: Plan) -> list[Jahr]:
    jahre: dict[int, Jahr] = {}
    for r in plan.raten:
        j = jahre.get(r.tag.year, Jahr(r.tag.year, 0, 0, 0))
        jahre[r.tag.year] = Jahr(j.jahr, j.zins + r.zins, j.tilgung + r.tilgung + r.sonder, r.rest)
    return list(jahre.values())


def kreditrate(k: Kredit, plan: Plan, monat: date) -> int:
    """Was im Kalendermonat an Rate abgeht, ohne Sondertilgung."""
    nr = monate_zwischen(k.stand, monat)
    if nr < 0 or k.rest <= 0:
        return 0
    if nr == 0 or not plan.ok:
        return k.rate
    if nr > len(plan.raten):
        return 0
    r = plan.raten[nr - 1]
    return r.zins + r.tilgung


# --- Monate ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Zahlung:
    tag: date
    name: str
    betrag: int


@dataclass
class Monat:
    """Was in einem Kalendermonat tatsächlich kommt und geht."""

    beginn: date
    einnahmen: int = 0
    regelmaessig: int = 0  # monatliche Verträge und Kreditraten
    budget: int = 0
    besonders: list[Zahlung] = field(default_factory=list)  # nicht monatlich
    einmalig: list[Zahlung] = field(default_factory=list)
    vorhaben: list[Zahlung] = field(default_factory=list)  # aus den Projekten, nur gelesen
    foerderung: int = 0  # ebenso
    teuer: bool = False

    @property
    def extra(self) -> int:
        return sum(z.betrag for z in (*self.besonders, *self.einmalig, *self.vorhaben))

    @property
    def zugang(self) -> int:
        return self.einnahmen + self.foerderung

    @property
    def ausgaben(self) -> int:
        return self.regelmaessig + self.budget + self.extra

    @property
    def bleibt(self) -> int:
        return self.zugang - self.ausgaben


@dataclass(frozen=True)
class Ruecklage:
    monatlich: int  # so viel jeden Monat zurücklegen
    jetzt: int  # so viel sollte heute schon zurückliegen, damit es immer reicht


def vorschau(
    posten: list[Posten],
    kredite: list[Kredit],
    budget: int,
    heute: date,
    anzahl: int = 12,
    vorhaben: Sequence[Zahlung] = (),
    foerderung: Sequence[Zahlung] = (),
) -> list[Monat]:
    plaene = [(k, tilgungsplan(k)) for k in kredite]
    monate = []
    for i in range(anzahl):
        von = monatsanfang(heute, i)
        bis = monatsende(von)
        m = Monat(von, budget=budget)
        for p in posten:
            tage = zahlungen(p, von, bis)
            if p.einnahme:
                m.einnahmen += p.betrag * len(tage)
            elif p.monate == 1:
                m.regelmaessig += p.betrag * len(tage)
            else:
                ziel = m.besonders if p.monate else m.einmalig
                ziel += [Zahlung(t, p.name, p.betrag) for t in tage]
        for k, plan in plaene:
            m.regelmaessig += kreditrate(k, plan, von)
            m.besonders += [
                Zahlung(r.tag, f"Sondertilgung {k.name}", r.sonder)
                for r in plan.raten
                if r.sonder and von <= r.tag <= bis
            ]
        m.besonders.sort(key=lambda z: z.tag)
        m.vorhaben = [z for z in vorhaben if von <= z.tag <= bis]
        m.foerderung = sum(z.betrag for z in foerderung if von <= z.tag <= bis)
        monate.append(m)
    grenze = 1.5 * sum(m.extra for m in monate) / max(len(monate), 1)
    for m in monate:
        m.teuer = m.extra > 0 and m.extra >= grenze
    return monate


def ruecklage_monatlich(
    posten: list[Posten], plaene: list[tuple[Kredit, Plan]], heute: date
) -> int:
    """Für alles, was regelmäßig, aber nicht monatlich abgeht."""
    bis = plus_monate(heute, 12)  # wer heute schon gezahlt hat, spart für das nächste Mal
    anteile = [
        p.betrag * (12 // p.monate)
        for p in posten
        if not p.einnahme and p.monate > 1 and zahlungen(p, heute, bis)
    ]
    anteile += [
        k.sonder
        for k, plan in plaene
        if k.sonder and any(r.sonder and heute <= r.tag <= bis for r in plan.raten)
    ]
    return geteilt_auf(sum(anteile), 12)


def ruecklage(
    posten: list[Posten], kredite: list[Kredit], monate: list[Monat], heute: date
) -> Ruecklage:
    monatlich = ruecklage_monatlich(posten, [(k, tilgungsplan(k)) for k in kredite], heute)
    fehlt, stand = 0, 0
    for m in monate:
        stand += monatlich - sum(z.betrag for z in m.besonders if z.tag >= heute)
        fehlt = max(fehlt, -stand)
    return Ruecklage(monatlich, fehlt)


@dataclass(frozen=True)
class Diesmal:
    """Was in diesem Monat frei bleibt, mit Rücklagen statt der großen Zahlungen."""

    einnahmen: int
    fixkosten: int
    ruecklage: int
    geplant: int
    budget: int  # das Budget, oder was schon ausgegeben ist, wenn es mehr ist

    @property
    def verfuegbar(self) -> int:
        return self.einnahmen - self.fixkosten - self.ruecklage - self.geplant - self.budget


def normaler_monat(posten: list[Posten], monat: Monat, r: Ruecklage) -> int:
    """Verfügbar ohne Einmaliges und ohne jährliche Einnahmen: daran messen sich Sparziele."""
    bis = monatsende(monat.beginn)
    fest = sum(
        p.betrag * len(zahlungen(p, monat.beginn, bis))
        for p in posten
        if p.einnahme and p.monate == 1
    )
    return fest - monat.regelmaessig - r.monatlich - monat.budget


# --- Sparziele ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Ziel:
    name: str
    betrag: int
    vorhanden: int = 0
    bis: date | None = None
    foerderung: int = 0
    zins: int = 0  # Tausendstel Prozent, falls finanziert
    laufzeit: int = 0  # Monate, 0: keine Finanzierung
    notiz: str = ""
    id: int | None = None
    projekt_id: int | None = None  # dann kommen Betrag und Jahr vom Projekt

    @property
    def netto(self) -> int:
        return max(self.betrag - self.foerderung, 0)

    @property
    def offen(self) -> int:
        return max(self.netto - self.vorhanden, 0)

    @property
    def anteil(self) -> int:
        """Prozent, abgerundet: 100 erst, wenn nichts mehr fehlt."""
        return min(self.vorhanden * 100 // self.netto, 100) if self.netto else 100


def sparrate(z: Ziel, heute: date) -> int | None:
    """Nötig je Monat bis zum Termin. Im Zielmonat und danach ist alles sofort fällig."""
    if z.bis is None:
        return None
    return geteilt_auf(z.offen, max(monate_zwischen(heute, z.bis), 1))


def annuitaet(summe: int, zins: int, monate: int) -> int:
    """Gleichbleibende Monatsrate in Cent, aufgerundet."""
    if summe <= 0 or monate <= 0:
        return 0
    r = zins / 1_200_000
    if r == 0:
        return geteilt_auf(summe, monate)
    genau = summe * r / (1 - (1 + r) ** -monate)
    return int(genau) + (genau - int(genau) > 1e-6)


def finanzierung(z: Ziel) -> tuple[int, int] | None:
    """Monatsrate und Zinsen insgesamt, wenn der offene Betrag finanziert wird."""
    if not z.laufzeit or not z.offen:
        return None
    rate = annuitaet(z.offen, z.zins, z.laufzeit)
    return rate, max(rate * z.laufzeit - z.offen, 0)


@dataclass(frozen=True)
class Aussicht:
    ziel: Ziel
    rate: int | None
    reicht: bool | None  # None: kein Termin oder nichts zu rechnen
    fehlt: int = 0  # je Monat
    fertig: date | None = None  # so schnell ginge es mit allem, was noch frei ist
    vorbei: bool = False  # Termin verstrichen: Er zählt nicht mit, bis ein neuer gesetzt ist


def aussichten(ziele: list[Ziel], frei: int, heute: date) -> list[Aussicht]:
    """Das frühere Ziel geht vor: Was es braucht, fehlt den späteren."""
    fest = date.max
    ergebnis = []
    for z in sorted(ziele, key=lambda z: (z.offen == 0, z.bis or fest, z.name.casefold())):
        rate = sparrate(z, heute)
        fertig = None
        if z.offen and frei > 0 and (dauer := geteilt_auf(z.offen, frei)) <= MONATE_MAX:
            fertig = monatsanfang(heute, dauer)
        if z.offen and z.bis and z.bis < heute:
            ergebnis.append(Aussicht(z, None, None, fertig=fertig, vorbei=True))
            continue
        if rate is None or not z.offen:
            ergebnis.append(Aussicht(z, rate, None if z.offen else True, fertig=fertig))
            continue
        fehlt = max(rate - max(frei, 0), 0)
        ergebnis.append(Aussicht(z, rate, not fehlt, fehlt, fertig))
        frei -= rate
    return ergebnis
