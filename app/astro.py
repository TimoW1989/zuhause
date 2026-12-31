"""Lohnt sich die Nacht für ein kleines, selbst nachführendes Teleskop?

Reine Rechnung ohne Netz: Dunkelheit, Mond, Punkte je Stunde aus dem Wetter, passende Objekte.
Zeiten sind durchgehend UTC, erst die Seite rechnet in Ortszeit um.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

import astronomy

from app.config import TZ
from app.objekte import OBJEKTE, Objekt

STUNDE = timedelta(hours=1)
FENSTER_AB = 50  # so viele Punkte braucht eine Stunde, um zum Fenster zu gehören
LOHNT_AB = 60
VIELLEICHT_AB = 40
HOEHE_AB = 25  # tiefer stören Dunst und Häuser
TIEFSTENS = 12  # für Ziele, die hier nie höher kommen
HOEHE_BIS = 85  # im Zenit kommt die Nachführung nicht mit
ANZAHL = 6

# Bildfeld in Grad: lange und kurze Seite
TELESKOPE = {
    "seestar-s50": ("Seestar S50", 1.29, 0.73),
    "seestar-s50-pro": ("Seestar S50 Pro", 2.44, 1.37),
    "seestar-s30": ("Seestar S30", 2.13, 1.2),
    "seestar-s30-pro": ("Seestar S30 Pro", 4.0, 2.25),
    "dwarf-3": ("Dwarf 3", 2.93, 1.65),
    "dwarf-mini": ("Dwarf mini", 2.14, 1.2),
    "vespera-2": ("Vespera II", 2.5, 1.4),
}


@dataclass(frozen=True)
class Ort:
    breite: float
    laenge: float

    @property
    def beobachter(self) -> astronomy.Observer:
        return astronomy.Observer(self.breite, self.laenge, 0)


@dataclass(frozen=True)
class Wetter:
    wolken: float  # %
    feuchte: float  # %
    wind: float  # km/h
    regen: float  # mm in dieser Stunde


@dataclass(frozen=True)
class Stunde:
    beginn: datetime
    wetter: Wetter
    punkte: int
    vorbei: bool = False


@dataclass(frozen=True)
class Mond:
    anteil: int  # beleuchtet, %
    aufgang: datetime | None  # innerhalb der Dunkelheit
    untergang: datetime | None
    scheint: bool  # irgendwann während der Dunkelheit
    zunehmend: bool = True

    @property
    def form(self) -> str:
        """Beleuchteter Teil als SVG-Pfad um die Mitte, Radius 10; zunehmend ist rechts hell."""
        k = self.anteil / 100
        rechts = self.zunehmend
        rand = f"M0 -10A10 10 0 0 {int(rechts)} 0 10"
        return f"{rand}A{abs(1 - 2 * k) * 10:.1f} 10 0 0 {int((k >= 0.5) == rechts)} 0 -10Z"


@dataclass(frozen=True)
class Nacht:
    tag: date  # der Abend, an dem sie beginnt
    dunkel_ab: datetime
    dunkel_bis: datetime
    ganz_dunkel: bool
    mond: Mond
    stunden: tuple[Stunde, ...]
    punkte: int | None  # None: keine Vorhersage
    fenster: tuple[datetime, datetime] | None
    ab_jetzt: datetime | None = None  # der Rest einer schon laufenden Nacht beginnt hier

    def in_bester_zeit(self, s: Stunde) -> bool:
        return bool(self.fenster and s.beginn < self.fenster[1]) and (
            s.beginn + STUNDE > self.fenster[0]
        )

    @property
    def urteil(self) -> str:
        if self.punkte is None:
            return "unbekannt"
        if self.fenster and self.punkte >= LOHNT_AB:
            return "gut"
        return "mittel" if self.punkte >= VIELLEICHT_AB else "schlecht"


@dataclass(frozen=True)
class Vorschlag:
    objekt: Objekt
    passt: str  # füllt das Bild, passt gut, klein, nur als Mosaik
    von: datetime
    bis: datetime
    hoehe: int
    richtung: str
    tief: bool = False  # kommt hier nie hoch


def _zeit(t: datetime) -> astronomy.Time:
    t = t.astimezone(UTC)
    return astronomy.Time.Make(t.year, t.month, t.day, t.hour, t.minute, t.second)


def _utc(t: astronomy.Time) -> datetime:
    return t.Utc().replace(tzinfo=UTC, microsecond=0)


def _hoehe(koerper: astronomy.Body, ort: Ort, t: datetime) -> float:
    z = _zeit(t)
    eq = astronomy.Equator(koerper, z, ort.beobachter, True, True)
    return astronomy.Horizon(
        z, ort.beobachter, eq.ra, eq.dec, astronomy.Refraction.Airless
    ).altitude


def dunkelheit(ort: Ort, tag: date) -> tuple[datetime, datetime, bool]:
    """Von wann bis wann es dunkel ist. Um die Sommersonnenwende zählt die helle Dämmerung mit."""
    mittag = _zeit(datetime.combine(tag, time(12), TZ))
    for grad in (-18, -12, -6):
        ab = astronomy.SearchAltitude(
            astronomy.Body.Sun, ort.beobachter, astronomy.Direction.Set, mittag, 1, grad
        )
        bis = ab and astronomy.SearchAltitude(
            astronomy.Body.Sun, ort.beobachter, astronomy.Direction.Rise, ab, 1, grad
        )
        if ab and bis:
            return _utc(ab), _utc(bis), grad == -18
    # So weit im Norden bleibt es hell: eine kurze Spanne um Mitternacht
    mitte = datetime.combine(tag + timedelta(days=1), time(1), TZ).astimezone(UTC)
    return mitte - STUNDE, mitte + STUNDE, False


def mond(ort: Ort, ab: datetime, bis: datetime) -> Mond:
    mitte = _zeit(ab + (bis - ab) / 2)
    anteil = round(astronomy.Illumination(astronomy.Body.Moon, mitte).phase_fraction * 100)

    def suche(richtung) -> datetime | None:
        t = astronomy.SearchRiseSet(
            astronomy.Body.Moon, ort.beobachter, richtung, _zeit(ab), (bis - ab) / timedelta(days=1)
        )
        return _utc(t) if t else None

    auf, unter = suche(astronomy.Direction.Rise), suche(astronomy.Direction.Set)
    scheint = bool(auf or unter) or _hoehe(astronomy.Body.Moon, ort, ab) > 0
    return Mond(anteil, auf, unter, scheint, astronomy.MoonPhase(mitte) < 180)


def punkte(w: Wetter, mondlicht: float) -> int:
    """0 bis 100. Wolken entscheiden, alles andere zieht nur etwas ab.

    `mondlicht` ist 0 (unter dem Horizont oder Neumond) bis 1 (Vollmond hoch am Himmel).
    """
    if w.regen > 0:
        return 0
    wert = 100 * (1 - w.wolken / 100)
    wert *= 1 - 0.3 * mondlicht
    wert *= 1 - 0.3 * min(1, max(0, (w.wind - 12) / 28))
    wert *= 1 - 0.15 * min(1, max(0, (w.feuchte - 85) / 15))
    return round(wert)


def _bestes(stunden: list[Stunde]) -> tuple[int, tuple[Stunde, ...]]:
    """Punkte der besten drei Stunden und die Folge guter Stunden, in der sie liegen.

    Beides gehört zusammen: Sonst stünden die Punkte vom Morgen neben der Uhrzeit vom Abend.
    """
    n = min(3, len(stunden))
    bloecke = [
        (sum(s.punkte for s in stunden[i : i + n]) / n, set(range(i, i + n)))
        for i in range(len(stunden) - n + 1)
    ]
    folgen: list[list[int]] = [[]]
    for i, s in enumerate(stunden):
        if s.punkte >= FENSTER_AB:
            folgen[-1].append(i)
        elif folgen[-1]:
            folgen.append([])

    def wert(folge: list[int]) -> tuple[float, int]:
        drin = max(p for p, block in bloecke if len(block & set(folge)) >= 2)
        return drin, sum(stunden[i].punkte for i in folge)

    if not (lang := [f for f in folgen if len(f) >= 2]):
        return round(max(p for p, _ in bloecke)), ()
    beste = max(lang, key=wert)
    return round(wert(beste)[0]), tuple(stunden[i] for i in beste)


def mondlicht(anteil: int, ort: Ort, t: datetime) -> float:
    """0 (unter dem Horizont oder Neumond) bis 1 (Vollmond hoch am Himmel)."""
    hoehe = _hoehe(astronomy.Body.Moon, ort, t)
    return anteil / 100 * max(0.0, math.sin(math.radians(hoehe))) ** 0.5


def bewerten(ort: Ort, tag: date, wetter: dict[datetime, Wetter], jetzt: datetime) -> Nacht:
    ab, bis, ganz = dunkelheit(ort, tag)
    m = mond(ort, ab, bis)
    stunden = []
    t = ab.replace(minute=0, second=0)
    while t < bis:
        # Angebrochene Stunden zählen, wenn die Mitte dunkel ist
        if ab <= t + STUNDE / 2 <= bis and (w := wetter.get(t)):
            licht = mondlicht(m.anteil, ort, t + STUNDE / 2)
            stunden.append(Stunde(t, w, punkte(w, licht), t + STUNDE <= jetzt))
        t += STUNDE
    rest = min(max(ab, jetzt.replace(second=0, microsecond=0)), bis)
    offen = [s for s in stunden if not s.vorbei]
    if not offen:
        return Nacht(tag, ab, bis, ganz, m, tuple(stunden), None, None, rest)
    wert, f = _bestes(offen)
    fenster = (max(f[0].beginn, ab), min(f[-1].beginn + STUNDE, bis)) if f else None
    return Nacht(tag, ab, bis, ganz, m, tuple(stunden), wert, fenster, rest)


def naechste(
    ort: Ort, wetter: dict[datetime, Wetter], jetzt: datetime, anzahl: int = 7
) -> list[Nacht]:
    """Diese Nacht und die folgenden. Bis zum Morgen gehört die Zeit noch zum Vorabend."""
    tag = jetzt.astimezone(TZ).date()
    gestern = tag - timedelta(days=1)
    if jetzt + STUNDE < dunkelheit(ort, gestern)[1]:
        tag = gestern
    return [bewerten(ort, tag + timedelta(days=i), wetter, jetzt) for i in range(anzahl)]


# --- Objekte -----------------------------------------------------------------------------------


def stand(o: Objekt, ort: Ort, t: datetime) -> tuple[float, float]:
    """Höhe und Himmelsrichtung in Grad."""
    lst = astronomy.SiderealTime(_zeit(t)) * 15 + ort.laenge
    h, d, b = math.radians(lst - o.ra), math.radians(o.dek), math.radians(ort.breite)
    hoehe = math.asin(math.sin(b) * math.sin(d) + math.cos(b) * math.cos(d) * math.cos(h))
    azimut = math.atan2(
        -math.cos(d) * math.sin(h),
        math.sin(d) * math.cos(b) - math.cos(d) * math.cos(h) * math.sin(b),
    )
    return math.degrees(hoehe), math.degrees(azimut) % 360


def himmelsrichtung(azimut: float) -> str:
    namen = ("Norden", "Nordosten", "Osten", "Südosten", "Süden", "Südwesten", "Westen")
    return (*namen, "Nordwesten")[round(azimut / 45) % 8]


def passt(o: Objekt, lang: float, kurz: float) -> tuple[str, float]:
    """Wie das Objekt im Bild sitzt, und ein Faktor für die Reihenfolge."""
    anteil = max(o.gross / 60 / lang, o.klein / 60 / kurz)
    if anteil > 1.05:
        return "nur als Mosaik", 0.45 if anteil < 2.5 else 0.2
    if anteil >= 0.35:
        return "füllt das Bild", 1.0
    return ("passt gut", 0.85) if anteil >= 0.12 else ("klein", 0.4)


def mindesthoehe(o: Objekt, ort: Ort) -> float:
    """Tiefe Sommerziele kämen sonst nie vor: Bei ihnen zählt die Zeit nahe am Höchststand."""
    oben = 90 - abs(ort.breite - o.dek)
    return max(TIEFSTENS, min(HOEHE_AB, oben - 5))


def beste_monate(o: Objekt, ort: Ort) -> tuple[int, int] | None:
    """Erster und letzter Monat, in dem es am späten Abend hoch steht. Nichts: das ganze Jahr."""
    if abs(o.dek + ort.breite) - 90 >= HOEHE_AB:
        return None
    # Um Mitternacht zum 22. September steht Rektaszension 0 am höchsten, hier zählt 22 Uhr
    tage = (o.ra / 15 + 2) / 24 * 365.25
    mitte = (date(2001, 9, 22) + timedelta(days=tage)).month
    return (mitte - 2) % 12 + 1, mitte % 12 + 1


def _zeiten(nacht: Nacht) -> list[datetime]:
    """Alle halbe Stunde in der besten Zeit, sonst im Rest der dunklen. Nie, was vorbei ist."""
    ab, bis = nacht.fenster or (nacht.dunkel_ab, nacht.dunkel_bis)
    ab = max(ab, nacht.ab_jetzt or ab)
    halb = ab.replace(minute=30 if ab.minute >= 30 else 0, second=0, microsecond=0)
    schritt = timedelta(minutes=30)
    dazwischen = (halb + i * schritt for i in range(1, int((bis - halb) / schritt) + 1))
    return [ab, *(t for t in dazwischen if t < bis), bis]


def sichtbar(
    o: Objekt, zeiten: list[datetime], ort: Ort, lang: float, kurz: float
) -> tuple[Vorschlag, list[datetime]] | None:
    """Wann das Objekt am längsten am Stück hoch genug steht."""
    ab = mindesthoehe(o, ort)
    folgen: list[list[tuple[datetime, float, float]]] = [[]]
    for t in zeiten:
        lage = stand(o, ort, t)
        if ab <= lage[0] <= HOEHE_BIS:
            folgen[-1].append((t, *lage))
        elif folgen[-1]:  # zu tief oder im Zenit: Danach beginnt eine neue Folge
            folgen.append([])
    oben = max(folgen, key=len)
    if len(oben) < 3:
        return None
    _, hoehe, azimut = max(oben, key=lambda x: x[1])
    text, _ = passt(o, lang, kurz)
    von, bis = oben[0][0], oben[-1][0]
    v = Vorschlag(o, text, von, bis, round(hoehe), himmelsrichtung(azimut), ab < HOEHE_AB)
    return v, [t for t, *_ in oben]


def heute_nacht(o: Objekt, nacht: Nacht, ort: Ort, lang: float, kurz: float) -> Vorschlag | None:
    fund = sichtbar(o, _zeiten(nacht), ort, lang, kurz)
    return fund[0] if fund else None


def vorschlaege(
    nacht: Nacht, ort: Ort, lang: float, kurz: float, schon: frozenset[str] = frozenset()
) -> list[Vorschlag]:
    """Was in der besten Zeit hoch genug steht, von allem etwas. `schon` Aufgenommenes rückt
    etwas nach hinten."""
    zeiten = _zeiten(nacht)
    licht = {t: mondlicht(nacht.mond.anteil, ort, t) for t in zeiten}
    bewertet = []
    for o in OBJEKTE:
        fund = sichtbar(o, zeiten, ort, lang, kurz)
        if fund is None:
            continue
        v, oben = fund
        _, faktor = passt(o, lang, kurz)
        wert = faktor * o.reiz * (0.5 + 0.5 * min(1, v.hoehe / 60)) * min(1, len(oben) / 5)
        mondhell = sum(licht[t] for t in oben) / len(oben)
        # Der eingebaute Filter hilft bei Nebeln gegen Mondlicht, bei Galaxien nicht
        wert *= 1 - mondhell * {"nebel": 0.1, "haufen": 0.2}.get(o.art, 0.6)
        wert *= 0.8 if o.kennung in schon else 1
        bewertet.append((wert, v))
    out: list[Vorschlag] = []
    for _, v in sorted(bewertet, key=lambda x: -x[0]):
        if sum(x.objekt.art == v.objekt.art for x in out) < ANZAHL // 2:
            out.append(v)
    return out[:ANZAHL]
