"""Besondere Anlässe am Himmel: Finsternisse, enge Begegnungen und Sternschnuppen.

Reine Rechnung ohne Netz, gilt für den eingetragenen Standort. Zeiten sind UTC, die Texte nennen
Ortszeit.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from itertools import combinations

import astronomy
from astronomy import Body, EclipseKind

from app import astro
from app.astro import Ort
from app.config import TZ

FINSTERNIS_TAGE = 365
TAGE = 45
JE_LISTE = 5

PLANETEN = {
    Body.Venus: "Venus",
    Body.Mars: "Mars",
    Body.Jupiter: "Jupiter",
    Body.Saturn: "Saturn",
}
PLEJADEN = astronomy.VectorFromSphere(
    astronomy.Spherical(24.11, 56.6, 1), astronomy.Time.Make(2000, 1, 1, 12, 0, 0)
)

# Nacht des Höhepunkts (Monat, Tag des Abends) und Meteore je Stunde unter besten Bedingungen.
# Der Höhepunkt schwankt von Jahr zu Jahr um etwa einen Tag.
STERNSCHNUPPEN = (
    (1, 3, "Quadrantiden", 80),
    (4, 22, "Lyriden", 18),
    (8, 12, "Perseiden", 100),
    (10, 21, "Orioniden", 20),
    (11, 17, "Leoniden", 10),
    (12, 13, "Geminiden", 120),
)


@dataclass(frozen=True)
class Anlass:
    beginn: datetime
    titel: str
    text: str

    @property
    def abend(self) -> date:
        """Bis mittags gehört die Nacht zum Vorabend. Eine Sonnenfinsternis bleibt an ihrem Tag."""
        lokal = self.beginn.astimezone(TZ)
        nachts = lokal.hour < 12 and not self.titel.startswith("Sonnen")
        return lokal.date() - timedelta(days=nachts)


def _uhr(t: datetime) -> str:
    return f"{t.astimezone(TZ):%H:%M}"


def _minuten(wert: float) -> timedelta:
    return timedelta(minutes=wert)


def mondfinsternisse(ort: Ort, ab: datetime, bis: datetime) -> Iterator[Anlass]:
    f = astronomy.SearchLunarEclipse(astro._zeit(ab - timedelta(hours=6)))
    while (mitte := astro._utc(f.peak)) < bis:
        # Ein Halbschatten ist mit bloßem Auge kaum zu sehen
        if f.kind != EclipseKind.Penumbral:
            von, ende = mitte - _minuten(f.sd_partial), mitte + _minuten(f.sd_partial)
            zeiten = [von + i * (ende - von) / 24 for i in range(25)]
            sicht = [t for t in zeiten if _frei(Body.Moon, ort, t, 2)]
            if sicht and ende > ab:
                total = f.kind == EclipseKind.Total
                kern = (mitte - _minuten(f.sd_total), mitte + _minuten(f.sd_total))
                text = f"Hier zu sehen von {_uhr(sicht[0])} bis {_uhr(sicht[-1])} Uhr"
                if total and sicht[0] < kern[1] and sicht[-1] > kern[0]:
                    text += f", ganz im Schatten von {_uhr(kern[0])} bis {_uhr(kern[1])} Uhr"
                elif not total:
                    text += f", bis zu {round(f.obscuration * 100)}\u00a0% im Schatten"
                art = "Totale" if total else "Teilweise"
                yield Anlass(sicht[0], f"{art} Mondfinsternis", f"{text}.")
        f = astronomy.NextLunarEclipse(f.peak)


def sonnenfinsternisse(ort: Ort, ab: datetime, bis: datetime) -> Iterator[Anlass]:
    f = astronomy.SearchLocalSolarEclipse(astro._zeit(ab), ort.beobachter)
    while astro._utc(f.peak.time) < bis:
        von, ende = astro._utc(f.partial_begin.time), astro._utc(f.partial_end.time)
        zeiten = [von + i * (ende - von) / 24 for i in range(25)]
        sicht = [t for t in zeiten if _frei(Body.Sun, ort, t, 2)]
        if sicht:
            yield Anlass(
                sicht[0],
                "Sonnenfinsternis",
                f"Von {_uhr(sicht[0])} bis {_uhr(sicht[-1])} Uhr, bis zu "
                f"{round(f.obscuration * 100)}\u00a0% der Sonne verdeckt. Nur mit Sonnenfilter, "
                "für die Augen und das Teleskop.",
            )
        f = astronomy.NextLocalSolarEclipse(f.peak.time, ort.beobachter)


def sternschnuppen(ort: Ort, ab: datetime, bis: datetime) -> Iterator[Anlass]:
    tag = ab.astimezone(TZ).date()
    for jahr in (tag.year, tag.year + 1):
        for monat, t, name, zahl in STERNSCHNUPPEN:
            abend = date(jahr, monat, t)
            if not tag <= abend < bis.astimezone(TZ).date():
                continue
            dunkel, hell, _ = astro.dunkelheit(ort, abend)
            m = astro.mond(ort, dunkel, hell)
            stoert = m.scheint and m.anteil >= 40
            mond = f"Der Mond stört ({m.anteil}\u00a0%)" if stoert else "Der Mond stört kaum"
            yield Anlass(
                dunkel,
                f"Sternschnuppen: {name}",
                f"Höhepunkt um diese Nacht, unter besten Bedingungen bis {zahl} je Stunde, "
                f"am meisten nach Mitternacht. {mond}.",
            )


def _frei(koerper: Body, ort: Ort, t: datetime, mindestens: float) -> bool:
    hoehe, azimut = astro.lage(koerper, ort, t)
    return hoehe >= max(mindestens, ort.verdeckt_bis(azimut))


def _richtung(koerper: Body | None, z: astronomy.Time, ort: Ort) -> astronomy.Vector:
    """Von hier aus gesehen. Beim Mond macht der Standort bis zu ein Grad aus."""
    if koerper is None:
        return PLEJADEN
    return astronomy.Equator(koerper, z, ort.beobachter, False, True).vec


def _abstand(a: Body, b: Body | None, ort: Ort, t: datetime) -> float:
    z = astro._zeit(t)
    return astronomy.AngleBetween(_richtung(a, z, ort), _richtung(b, z, ort))


def begegnungen(ort: Ort, ab: datetime, bis: datetime, lang: float) -> Iterator[Anlass]:
    """Mond bei Planeten oder Plejaden und Planeten beieinander, wenn man es hier sehen kann."""
    paare = [(Body.Moon, p, 9.0, 3.5) for p in (*PLANETEN, None)]
    paare += [(a, b, 3.0, 2.0) for a, b in combinations(PLANETEN, 2)]
    tag = ab.astimezone(TZ).date()
    for a, b, grob, eng in paare:
        funde: list[tuple[datetime, float]] = []
        for i in range((bis - ab).days + 1):
            nacht = datetime.combine(tag + timedelta(days=i), time(16), TZ).astimezone(UTC)
            if _abstand(a, b, ort, nacht + timedelta(hours=8)) > grob:
                continue
            je = []
            for h in range(17):
                t = nacht + timedelta(hours=h)
                if t + timedelta(hours=1) < ab or (d := _abstand(a, b, ort, t)) > eng:
                    continue
                dunkel = astro._hoehe(Body.Sun, ort, t) < -6
                if dunkel and _frei(a, ort, t, 8) and (b is None or _frei(b, ort, t, 8)):
                    je.append((t, d))
            if not je:
                continue
            neu = min(je, key=lambda x: x[1])
            if funde and neu[0] - funde[-1][0] < timedelta(days=6):
                funde[-1] = min(funde[-1], neu, key=lambda x: x[1])
            else:
                funde.append(neu)
        wer = "Mond" if a == Body.Moon else PLANETEN[a]
        bei = PLANETEN[b] if b else "den Plejaden"
        for t, d in funde:
            hoehe, azimut = astro.lage(a, ort, t)
            weit = f"{d:.1f}".replace(".", ",")
            text = (
                f"Am engsten gegen {_uhr(t)} Uhr, {weit}° auseinander, "
                f"{round(hoehe)}° hoch im {astro.himmelsrichtung(azimut)}."
            )
            if d + 0.4 <= lang:
                text += " Beide passen zusammen ins Bild."
            yield Anlass(t, f"{wer} bei {bei}", text)


def anlaesse(ort: Ort, jetzt: datetime, lang: float) -> list[Anlass]:
    """Das Nächste zuerst. Finsternisse ein Jahr voraus, alles andere sechs Wochen."""
    nah, fern = (jetzt + timedelta(days=n) for n in (TAGE, FINSTERNIS_TAGE))
    gross = sorted(
        (*mondfinsternisse(ort, jetzt, fern), *sonnenfinsternisse(ort, jetzt, fern)),
        key=lambda x: x.beginn,
    )[:2]
    klein = sorted(
        (*sternschnuppen(ort, jetzt, nah), *begegnungen(ort, jetzt, nah, lang)),
        key=lambda x: x.beginn,
    )[: JE_LISTE - len(gross)]
    return sorted((*gross, *klein), key=lambda x: x.beginn)
