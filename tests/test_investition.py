"""Investitionsplan: von Hand durchgerechnete Beispiele, Randfälle und die Seiten dazu.

Beträge stehen in Cent, `100_00` sind hundert Euro. Alle Beispiele sind erfunden.
"""

import re
import time
from dataclasses import replace
from datetime import date, timedelta

import pytest

from app import anstehend, einstellungen, finanzen, schutz
from app import db as modul
from app import finanzen_rechnen as fr
from app import investition as inv
from app import investition_rechnen as ir
from app import projekte as pr
from app.db import MIGRATIONEN, Datenbank
from app.geld import plus_monate
from app.investition_rechnen import Finanzierung, Monat, Vorhaben, Zahlung
from app.projekte import Projekt, Rechnung
from app.web import heute
from tests.conftest import PASSWORT

HTMX = {"hx-request": "true", "hx-target": "plan"}
TAG = date(2027, 3, 10)


def monate(tag=TAG, normal=0, **kw):
    """Jeden Monat gleich viel, der laufende bringt nichts mehr."""
    erste = [Monat(tag.replace(day=1))]
    anzahl = ir.ANZAHL * 12 - tag.month
    return erste + [
        Monat(plus_monate(erste[0].beginn, i), normal, **kw) for i in range(1, anzahl + 1)
    ]


def v(nr=1, jahr=2027, von=0, bis=None, stand="geplant", **kw):
    schaetzung = (von, von if bis is None else bis) if von or bis else None
    return Vorhaben(nr, f"V{nr}", stand, jahr=jahr, schaetzung=schaetzung, **kw)


def saldo(liste, start=0, folge=None, tag=TAG):
    return [j.saldo for j in ir.rechne(liste, start, folge or monate(tag), tag)]


# --- Ein ganzes Beispiel -------------------------------------------------------------------------


def _beispiel():
    """Stand 30.12.2026: 33.000 auf Konten, 12.000 Notgroschen, 3.000 für das Auto zurückgelegt."""
    tag = date(2026, 12, 30)
    posten = [
        fr.Posten("Gehalt", 3000_00, date(2027, 1, 1), einnahme=True, stand=tag),
        fr.Posten("Miete", 1450_00, date(2027, 1, 3), stand=tag),
    ]
    kredite = [fr.Kredit("Autokredit", 7500_00, tag, 0, 250_00)]  # 30 Raten bis Juni 2029
    ziele = [fr.Ziel("Auto", 7800_00, 3000_00, date(2030, 12, 31))]  # 48 Raten zu 100
    folge = ir.monatsfolge(posten, kredite, 400_00, ziele, tag)
    bad = tuple(
        Zahlung(b * 100, faellig, bezahlt=bezahlt)
        for b, faellig, bezahlt in (
            (5040, date(2026, 11, 2), date(2026, 11, 2)),
            (1920, date(2026, 11, 16), date(2026, 11, 20)),
            (6720, date(2027, 1, 15), None),
            (4480, date(2027, 2, 12), None),
            (5040, date(2027, 2, 26), None),
            (950, date(2027, 2, 26), None),
        )
    )
    liste = [
        v(1, 2027, stand="laeuft", zusagen=24150_00, vergeben=True, zahlungen=bad),
        v(2, 2027, 4000_00, 6000_00),
        v(3, 2028, 29000_00, 35000_00, foerderung=9000_00, foerderung_am=date(2028, 11, 1)),
        v(4, 2029, 10000_00, 13500_00, foerderung=1500_00, foerderung_am=date(2029, 11, 1)),
        v(5, 2030, 7000_00, 9000_00, stand="idee"),
        v(6, 2031, 6000_00, 9000_00, stand="idee"),
        v(7, None, 25000_00, 40000_00, stand="idee"),
    ]
    return tag, folge, liste


def test_beispiel_von_hand_gerechnet():
    tag, folge, liste = _beispiel()
    plan = ir.rechne(liste, 18000_00, folge, tag)
    assert [j.jahr for j in plan] == [2026, 2027, 2028, 2029, 2030, 2031]
    # 3.000 − 1.450 − 250 − 400 = 900 im Monat, minus 100 für das Auto
    assert [j.ruecklage // 100 for j in plan] == [0, 9600, 9600, 11100, 12600, 13800]
    assert [j.monate for j in plan] == [0, 12, 12, 12, 12, 12]
    assert [(a // 100, b // 100) for a, b in (j.saldo for j in plan)] == [
        (18000, 18000),
        (6410, 4410),  # 18.000 + 9.600 − 17.190 fürs Bad − 4.000 bis 6.000
        (-3990, -11990),  # + 9.600 + 9.000 Förderung − 29.000 bis 35.000
        (-1390, -12890),
        (4210, -9290),
        (12010, -4490),
    ]
    assert [j.stand for j in plan] == ["ok", "ok", "fehlt", "fehlt", "knapp", "knapp"]
    assert [j.zuerst for j in plan] == [None, None, None, 2028, 2028, 2028]


def test_vorschlag_nach_reihenfolge():
    tag, folge, liste = _beispiel()
    # Teurer Fall ohne 3 bis 6: 2028 14.010, 2029 25.110, 2030 37.710, 2031 51.510.
    # 3 kostet nach Förderung 26.000: 2029 fehlen 890, 2030 bleiben 11.710 und 2031 25.510.
    # 4 kostet 12.000: Schon 2029 bezahlt, fehlten 2030 noch 290, also 2031.
    # 5 passt 2030 (2.710 bleiben), für 6 sind 2031 nur 4.510 übrig statt 9.000.
    ergebnis = [(x.id, von, nach) for x, von, nach in ir.vorschlag(liste, 18000_00, folge, tag)]
    assert ergebnis == [(3, 2028, 2030), (4, 2029, 2031), (6, 2031, None)]
    neu = {x.id: nach for x, _, nach in ir.vorschlag(liste, 18000_00, folge, tag) if nach}
    fertig = [ir.verschoben(x, neu[x.id], tag) if x.id in neu else x for x in liste]
    offen = [x.id for x, _, nach in ir.vorschlag(liste, 18000_00, folge, tag) if not nach]
    passt = [x for x in fertig if x.id not in offen]
    assert all(j.stand == "ok" for j in ir.rechne(passt, 18000_00, folge, tag))


def test_finanzieren_senkt_die_ruecklage_ab_dem_folgejahr():
    tag, folge, liste = _beispiel()
    j = ir.rechne(liste, 18000_00, folge, tag)[2]
    x, betrag = ir.zu_finanzieren(j, tag)
    assert (x.id, betrag) == (3, 11990_00)
    liste[2] = inv.mit_finanzierung(x, betrag)
    fin = liste[2].fin
    # Formel für gleichbleibende Raten: 11.990 · r / (1 − (1 + r)^−60), r = 4 % / 12
    assert fin.rate == 220_82 and fin.zinsen == 220_82 * 60 - 11990_00
    plan = ir.rechne(liste, 18000_00, folge, tag)
    assert plan[2].raten == 0 and plan[2].saldo[1] == 0 and plan[2].stand == "ok"
    assert [j.raten for j in plan[3:]] == [12 * 220_82] * 3
    # der Rest des Beispiels: −12.890 ohne Kredit, 11.990 mehr, eine Jahresrate weniger
    assert plan[3].saldo[1] == -12890_00 + 11990_00 - 12 * 220_82


# --- Jahre und Monate ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tag", "volle"),
    [(date(2027, 1, 1), 11), (date(2027, 3, 10), 9), (date(2027, 12, 31), 0)],
)
def test_laufendes_jahr_zaehlt_nur_anteilig(tag, volle):
    posten = [fr.Posten("Gehalt", 100_00, date(2026, 1, 5), einnahme=True, stand=date(2026, 1, 1))]
    folge = ir.monatsfolge(posten, [], 0, [], tag)
    plan = ir.rechne([], 0, folge, tag)
    assert len(plan) == 6 and folge[-1].beginn == date(2032, 12, 1)
    assert plan[0].monate == volle and plan[0].ruecklage == volle * 100_00
    assert all(j.monate == 12 and j.ruecklage == 1200_00 for j in plan[1:])
    assert plan[-1].saldo == (volle * 100_00 + 5 * 1200_00,) * 2


def test_jahreswechsel_rechnet_mit_dem_neuen_jahr():
    x = v(jahr=2026, von=1000_00)
    assert x.kosten(date(2026, 12, 31)) == {2026: (1000_00, 1000_00)}
    assert x.kosten(date(2027, 1, 1)) == {2027: (1000_00, 1000_00)}  # verschwindet nicht
    assert saldo([x], 500_00) == [(-500_00, -500_00)] * 6


def test_nichts_eingetragen():
    folge = ir.monatsfolge([], [], 0, [], TAG)
    assert all(m.bleibt == 0 for m in folge)
    assert saldo([], 0, folge) == [(0, 0)] * 6
    # Nur Ausgaben: Über die Rücklage ist nichts bekannt, sie wird nicht erfunden
    nur_ausgaben = [fr.Posten("Miete", 900_00, date(2027, 4, 1), stand=TAG)]
    assert all(m.normal == 0 for m in ir.monatsfolge(nur_ausgaben, [], 400_00, [], TAG))


def test_einmalige_ausgaben_und_vertragsende():
    gehalt = fr.Posten("Gehalt", 1000_00, date(2027, 4, 1), einnahme=True, stand=TAG)
    posten = [
        gehalt,
        fr.Posten("Kurs", 100_00, date(2027, 4, 1), ende=date(2028, 6, 30), stand=TAG),
        fr.Posten("Versicherung", 120_00, date(2027, 9, 1), "jahr", stand=TAG),
        fr.Posten("Sofa", 700_00, date(2027, 3, 20), "einmalig", stand=TAG),
        fr.Posten("Schrank", 300_00, date(2028, 5, 1), "einmalig", stand=TAG),
        fr.Posten("Schon weg", 999_00, date(2027, 3, 1), "einmalig", stand=TAG),
        fr.Posten("Erbe", 5000_00, date(2027, 5, 1), "einmalig", einnahme=True, stand=TAG),
    ]
    plan = ir.rechne([], 0, ir.monatsfolge(posten, [], 0, [], TAG), TAG)
    assert plan[0].ruecklage == 9 * 890_00 and plan[0].einmalig == [("Sofa", 700_00)]
    assert plan[1].ruecklage == 6 * 890_00 + 6 * 990_00
    assert plan[1].saldo[0] == 9 * 890_00 - 700_00 + 6 * 890_00 + 6 * 990_00 - 300_00


def test_sparziele_auf_den_cent():
    posten = [fr.Posten("Gehalt", 1000_00, date(2027, 4, 1), einnahme=True, stand=TAG)]
    ziele = [
        fr.Ziel("Rad", 100_00, 0, date(2027, 6, 30)),  # 33,34 + 33,34 + 33,32
        fr.Ziel("Zu spät", 50_00, 0, date(2027, 1, 1)),  # sofort
        fr.Ziel("Irgendwann", 900_00, 100_00),
        fr.Ziel("Bad", 1, 0, projekt_id=3),
    ]
    folge = ir.monatsfolge(posten, [], 0, ziele, TAG)
    assert [m.sparen for m in folge[:5]] == [0, 83_34, 33_34, 33_32, 0]
    assert sum(m.sparen for m in folge) == 150_00


# --- Kontostand von früher -----------------------------------------------------------------------

STAND = date(2026, 12, 30)
GEHALT = fr.Posten("Gehalt", 2000_00, date(2027, 1, 1), einnahme=True, stand=STAND)
MIETE = fr.Posten("Miete", 1200_00, date(2027, 1, 3), stand=STAND)


def _folge(tag, *mehr, stand=STAND, bis=None, ziele=()):
    """Gehalt 2.000, Miete 1.200, Budget 300: 500 im Monat bleiben."""
    return ir.monatsfolge([GEHALT, MIETE, *mehr], [], 300_00, list(ziele), tag, stand, bis or stand)


def test_ein_tag_ohne_ereignis_aendert_den_plan_nicht():
    # 2027: 10.000 + 12 · 500 = 16.000, danach je 6.000 mehr
    vorher = saldo([], 10000_00, _folge(STAND), STAND)
    assert vorher[:3] == [(10000_00,) * 2, (16000_00,) * 2, (22000_00,) * 2]
    for tag in (date(2027, 1, 1), date(2027, 1, 31), date(2027, 2, 1), date(2027, 3, 2)):
        plan = ir.rechne([], 10000_00, _folge(tag), tag)
        assert [j.saldo for j in plan][:2] == vorher[1:3], tag
        assert (plan[0].monate, plan[0].nachtrag) == (12, tag.month)


def test_bezahlte_rechnung_seit_dem_stand_zaehlt_genau_einmal():
    """10.000 am 30.12., 4.000 im Februar bezahlt: Ende 2027 sind es 12.000."""
    tag, offen = date(2027, 3, 2), Zahlung(4000_00, date(2027, 2, 10))
    x = v(1, 2027, stand="laeuft", zusagen=4000_00, vergeben=True, zahlungen=(offen,))
    assert saldo([x], 10000_00, _folge(STAND), STAND)[1] == (12000_00,) * 2
    bezahlt = replace(x, zahlungen=(replace(offen, bezahlt=date(2027, 2, 10)),))
    assert saldo([bezahlt], 6000_00, _folge(tag), tag)[0] == (12000_00,) * 2


def test_stand_aus_dem_laufenden_monat_bringt_keinen_zusaetzlichen():
    tag = date(2027, 3, 20)
    folge = _folge(tag, stand=date(2027, 3, 2))
    assert folge[0].normal == 0 and folge[0].nachtrag == 0
    assert ir.rechne([], 0, folge, tag)[0].monate == 9
    # Ein Konto von Dezember, eines von März: Im neuen steckt die Ersparnis vielleicht schon
    assert _folge(tag, bis=date(2027, 3, 2))[0].nachtrag == 0
    assert _folge(tag, bis=date(2027, 2, 2))[0].normal == 500_00


def test_hoechstens_drei_monate_werden_geschaetzt():
    folge = _folge(date(2027, 9, 5))
    assert (folge[0].nachtrag, folge[0].normal) == (3, 1500_00)
    assert ir.monatsfolge([MIETE], [], 0, [], date(2027, 3, 2), STAND, STAND)[0].nachtrag == 0


def test_sparziel_und_einmaliges_seit_dem_stand():
    """1.200 bis Dezember, 100 im Monat: Mit jedem Monat ohne Eintrag wird die Rate höher, die
    Summe bleibt. Das Sofa vom Februar fehlt auf dem Konto, bis ein neuer Stand da ist."""
    ziel = fr.Ziel("Rad", 1200_00, 0, date(2027, 12, 31))
    sofa = fr.Posten("Sofa", 700_00, date(2027, 2, 5), "einmalig", stand=STAND)
    for tag in (STAND, date(2027, 1, 1), date(2027, 2, 20), date(2027, 3, 2)):
        plan = ir.rechne([], 10000_00, _folge(tag, sofa, ziele=[ziel]), tag)
        j = next(j for j in plan if j.jahr == 2027)
        # 10.000 + 6.000 − 1.200 − 700
        assert j.saldo == (14100_00,) * 2, tag
        assert j.einmalig == [("Sofa", 700_00)]
    # Der Stand vom 5. Februar kennt das Sofa schon
    folge = _folge(date(2027, 2, 20), sofa, stand=date(2027, 2, 5))
    assert folge[0].einmalig == ()


def test_raten_der_finanzierung_gehen_auch_von_den_geschaetzten_monaten_ab():
    tag, fin = date(2027, 2, 10), Finanzierung(6000_00, 5, 0, da=date(2026, 5, 1))
    x = v(1, 2026, stand="fertig", fin=fin)
    folge = _folge(tag, stand=date(2026, 11, 20))  # Dezember, Januar, Februar
    assert folge[0].nachtrag == 3
    plan = ir.rechne([x], 0, folge, tag)
    # Im Dezember 2026 gab es noch keine Rate: 2 + 10 Monate zu 100
    assert plan[0].raten == 1200_00 and plan[0].ruecklage == 13 * 500_00
    assert ir.monatsstaende([x], 0, folge, tag)[0].zugang == 1500_00 - 200_00


# --- Kosten eines Vorhabens ----------------------------------------------------------------------


def test_teilweise_bezahlt():
    """10.000 bis 12.000 geschätzt, 3.000 bezahlt, 2.000 stehen offen."""
    x = v(
        von=10000_00,
        bis=12000_00,
        stand="laeuft",
        zahlungen=(
            Zahlung(3000_00, bezahlt=date(2027, 2, 1)),
            Zahlung(2000_00, date(2028, 1, 15)),
        ),
    )
    assert x.kosten(TAG) == {2028: (2000_00, 2000_00), 2027: (5000_00, 7000_00)}
    assert x.noch(TAG) == (7000_00, 9000_00)
    # Wird die Rechnung bezahlt, sinkt genau ihr Anteil, der Rest bleibt
    bezahlt = replace(x, zahlungen=(x.zahlungen[0], replace(x.zahlungen[1], bezahlt=TAG)))
    assert bezahlt.kosten(TAG) == {2027: (5000_00, 7000_00)}


def test_teurer_als_geschaetzt():
    x = v(von=1000_00, bis=2000_00, stand="laeuft", zahlungen=(Zahlung(2500_00, bezahlt=TAG),))
    assert x.gesamt == (2500_00, 2500_00) and x.kosten(TAG) == {}


def test_geplante_zahlung_und_schaetzung_zaehlen_nicht_doppelt():
    ohne = v(von=9000_00)
    mit = replace(ohne, zahlungen=(Zahlung(4000_00, date(2027, 8, 1), geplant=True),))
    assert ohne.kosten(TAG) == mit.kosten(TAG) == {2027: (9000_00, 9000_00)}


def test_angebote_schlagen_die_schaetzung_erst_wenn_alles_vergeben_ist():
    x = v(von=8000_00, bis=12000_00, zusagen=9000_00)
    assert x.gesamt == (9000_00, 12000_00)
    assert replace(x, vergeben=True).gesamt == (9000_00, 9000_00)


def test_fertig_verworfen_und_ohne_jahr():
    offen = (Zahlung(700_00), Zahlung(300_00, date(2028, 2, 1), geplant=True))
    x = v(von=5000_00, zahlungen=offen, foerderung=100_00, foerderung_am=date(2027, 9, 1))
    fertig, weg = replace(x, stand="fertig"), replace(x, stand="verworfen")
    assert fertig.kosten(TAG) == {2027: (700_00, 700_00), 2028: (300_00, 300_00)}
    assert fertig.auszahlung(TAG) == date(2027, 9, 1)
    assert weg.kosten(TAG) == {2027: (700_00, 700_00)}  # die Rechnung bleibt fällig
    assert weg.auszahlung(TAG) is None
    ohne = replace(x, jahr=None)
    assert ohne.kosten(TAG) == {2027: (700_00, 700_00)}
    assert ohne.auszahlung(TAG) is None and ohne.noch(TAG) == (5000_00, 5000_00)
    laeuft = replace(ohne, stand="laeuft")
    assert laeuft.kosten(TAG) == {2027: (4700_00, 4700_00), 2028: (300_00, 300_00)}


def test_ueberfaelliges_und_weit_entferntes():
    x = v(
        stand="laeuft",
        zahlungen=(Zahlung(100_00, date(2025, 5, 1)), Zahlung(200_00, date(2035, 1, 1))),
    )
    assert x.offene(TAG)[0][:2] == (2027, TAG)
    assert saldo([x])[-1] == (-100_00, -100_00)
    assert ir.danach([x], TAG) == (200_00, 200_00)


# --- Förderung -----------------------------------------------------------------------------------


def test_foerderung_zaehlt_erst_im_jahr_der_auszahlung():
    x = v(von=10000_00, foerderung=3000_00, foerderung_am=date(2028, 4, 1))
    assert saldo([x], 8000_00)[:3] == [(-2000_00,) * 2, (1000_00,) * 2, (1000_00,) * 2]
    spaeter = replace(x, foerderung_am=date(2029, 1, 1))
    assert saldo([spaeter], 8000_00)[:3] == [(-2000_00,) * 2, (-2000_00,) * 2, (1000_00,) * 2]
    ohne_termin = replace(x, foerderung_am=None)
    assert saldo([ohne_termin], 8000_00)[-1] == (-2000_00,) * 2


def test_foerderung_kommt_nie_vor_dem_vorhaben_und_nie_gestern():
    x = v(jahr=2029, von=10000_00, foerderung=3000_00, foerderung_am=date(2028, 4, 1))
    assert x.auszahlung(TAG) == date(2029, 4, 1)
    ueberfaellig = replace(x, jahr=2027, foerderung_am=date(2027, 1, 1))
    assert ueberfaellig.auszahlung(TAG) == TAG


def test_foerderung_hoechstens_so_hoch_wie_die_kosten():
    x = v(von=2000_00, bis=4000_00, foerderung=3000_00, foerderung_am=date(2027, 9, 1))
    assert x.foerderpaar == (2000_00, 3000_00)
    assert saldo([x])[0] == (0, -1000_00)
    unbekannt = v(foerderung=3000_00, foerderung_am=date(2027, 9, 1))
    assert unbekannt.unbekannt and saldo([unbekannt])[0] == (0, 0)


# --- Finanzierung, Übertrag, Verschieben ---------------------------------------------------------


def test_finanzierung_in_allen_lagen():
    fin = Finanzierung(6000_00, 5, 0)  # 100 im Monat
    x = v(jahr=2028, von=6000_00, fin=fin)
    plan = ir.rechne([x], 0, monate(), TAG)
    assert [j.raten for j in plan] == [0, 0, 1200_00, 1200_00, 1200_00, 1200_00]
    assert plan[1].saldo == (0, 0)
    ausgezahlt = replace(x, fin=replace(fin, da=date(2027, 2, 1)))
    plan = ir.rechne([ausgezahlt], 6000_00, monate(), TAG)  # steckt im Kontostand
    assert not any(j.kredite for j in plan) and plan[1].raten == 1200_00
    als_kredit = replace(x, fin=replace(fin, da=date(2027, 2, 1), kredit=True))
    assert not any(j.raten for j in ir.rechne([als_kredit], 0, monate(), TAG))
    for ohne in (replace(x, jahr=None), replace(x, stand="verworfen")):
        plan = ir.rechne([ohne], 0, monate(), TAG)
        assert not any(j.raten or j.kredite for j in plan)
    fertig = replace(x, jahr=2026, stand="fertig", abschluss=date(2026, 9, 1))
    assert fertig.rate(2027, TAG) == 100_00 and fertig.rate(2032, TAG) == 0
    # im laufenden Jahr nur die Raten der vollen Monate, passend zur Rücklage
    assert ir.rechne([fertig], 0, monate(), TAG)[0].raten == 9 * 100_00


def test_rate_mit_rundung_auf_cent():
    fin = Finanzierung(1000_00, 3, 0)
    assert fin.rate == 27_78 and fin.zinsen == 8  # 36 · 27,78 = 1.000,08


def test_minus_verschwindet_nie_und_nennt_das_erste_jahr():
    liste = [v(1, 2028, 5000_00), v(2, 2030, 9000_00)]
    plan = ir.rechne(liste, 1000_00, monate(normal=100_00), TAG)
    #       2027: 1.900, 2028: −1.900, 2029: −700, 2030: −8.500 …
    assert [j.saldo[1] // 100 for j in plan] == [1900, -1900, -700, -8500, -7300, -6100]
    assert [j.zuerst for j in plan] == [None, None, 2028, 2028, 2028, 2028]
    assert ir.zu_finanzieren(plan[3], TAG) is None  # erst das frühere Jahr lösen
    # Ist 2028 gelöst, ist 2030 selbst das erste
    plan = ir.rechne([liste[1]], 1000_00, monate(normal=100_00), TAG)
    assert [j.zuerst for j in plan] == [None, None, None, None, 2030, 2030]


def test_notgroschen_schon_heute_angebrochen():
    plan = ir.rechne([], -500_00, monate(normal=100_00), TAG)
    assert plan[0].stand == "ok"  # 9 · 100 gleichen es aus
    plan = ir.rechne([], -5000_00, monate(normal=100_00), TAG)
    assert plan[0].fehlt == (4100_00, 4100_00) and plan[0].zuerst is None


def test_finanzieren_rundet_auf_und_nimmt_hoechstens_die_kosten():
    x = v(von=1000_50)
    assert ir.zu_finanzieren(ir.rechne([x], 600_25, monate(), TAG)[0], TAG) == (x, 401_00)
    assert ir.zu_finanzieren(ir.rechne([x], -900_00, monate(), TAG)[0], TAG) == (x, 1000_50)
    assert ir.zu_finanzieren(ir.rechne([x], 2000_00, monate(), TAG)[0], TAG) is None


def test_verschieben_nimmt_termine_mit():
    x = v(
        jahr=2028,
        von=1000_00,
        foerderung=100_00,
        foerderung_am=date(2029, 2, 28),
        zahlungen=(
            Zahlung(10_00, date(2028, 2, 29), geplant=True),
            Zahlung(20_00, date(2028, 5, 1)),
            Zahlung(30_00, geplant=True),
        ),
    )
    neu = ir.verschoben(x, 2030, TAG)
    assert (neu.jahr, neu.foerderung_am) == (2030, date(2031, 2, 28))
    assert [z.faellig for z in neu.zahlungen] == [date(2030, 2, 28), date(2028, 5, 1), None]
    # aus einem vergangenen Jahr geht es vom laufenden aus weiter
    alt = ir.verschoben(v(jahr=2025, von=1, foerderung_am=date(2025, 6, 1)), 2028, TAG)
    assert alt.foerderung_am == date(2026, 6, 1)
    assert ir.verschoben(x, None, TAG).foerderung_am == x.foerderung_am


def test_vorschlag_laesst_laufendes_stehen_und_verschlimmert_nichts():
    laeuft = v(1, 2027, 3000_00, stand="laeuft")
    klein, riesig = v(2, 2027, 500_00), v(3, 2027, 99999_00)
    folge = monate(normal=100_00)  # 2027: 900, dann 1.200 im Jahr
    # läuft reißt 2027 ein Loch bis 2028 (−2.100, −900), 2029 bleiben 300, 2030 dann 1.500
    ergebnis = ir.vorschlag([riesig, laeuft, klein], 0, folge, TAG)
    assert ergebnis == [(riesig, 2027, None), (klein, 2027, 2030)]


# --- Monate --------------------------------------------------------------------------------------


def test_monate_und_jahre_passen_zusammen():
    tag, folge, liste = _beispiel()
    tag = date(2026, 12, 30)
    x = ir.monatsstaende(liste, 18000_00, folge, tag, 13)
    plan = ir.rechne(liste, 18000_00, folge, tag)
    ohne = sum(k[1] for jahr, _, k in ir.ohne_monat(liste, tag) if jahr == 2027)
    assert ohne == 6000_00
    assert x[-1].beginn == date(2027, 12, 1) and x[-1].frei - ohne == plan[1].saldo[1]
    assert x[1].frei == 18000_00 + 800_00 - 6720_00
    assert [b for _, b in x[2].ab] == [4480_00, 5040_00, 950_00]


def test_monate_mit_foerderung_raten_und_einmaligem():
    x = v(
        von=1000_00,
        foerderung=200_00,
        foerderung_am=date(2027, 5, 3),
        fin=Finanzierung(1200_00, 1, 0),
        zahlungen=(Zahlung(400_00, date(2027, 1, 1)), Zahlung(600_00, geplant=True)),
    )
    folge = monate(normal=50_00)
    folge[1] = replace(folge[1], einmalig=(("Sofa", 70_00),))
    m = ir.monatsstaende([x], 0, folge, TAG)
    assert m[0].frei == -400_00  # überfällig ist heute dran
    assert m[1].frei == -400_00 + 50_00 - 70_00 and m[2].zu == [("Förderung, V1", 200_00)]
    assert m[9].zugang == 50_00 and m[10].zugang == -50_00  # ab Januar mit Rate
    assert ir.ohne_monat([x], TAG) == [(2027, x, (600_00, 600_00))]


def test_texte():
    n = "\u00a0"
    assert inv.spanne((4000_00, 6000_00)) == f"4.000 bis 6.000{n}€"
    assert inv.spanne((100_00, 100_00)) == f"100{n}€" and inv.kurz(40) == f"0,40{n}€"
    assert inv.auf(1234_01) == f"1.235{n}€" and inv.auf(40) == f"0,40{n}€"
    [j, *_] = ir.rechne([v(von=1000_00, bis=1000_40)], 1000_00, monate(), TAG)
    assert inv.satz(j) == f"Passt nur im günstigen Fall. Im teuren fehlen 0,40{n}€."


# --- Datenbank -----------------------------------------------------------------------------------


@pytest.fixture
def an(c):
    c.post("/einstellungen/bereiche", data={"bereich": ["projekte", "finanzen"]})
    return c


@pytest.fixture
def con(an):
    with an.app.state.db.schreiben() as con:
        yield con


def _projekt(con, name="Dach", **w):
    pid = pr.anlegen(con, name)
    pr.speichern(con, Projekt, pid, **{"stand": "geplant", "jahr": heute().year, **w})
    return pid


def _rechnung(con, pid, betrag="1000", **w):
    felder = {"firma": "Muster", "betrag": betrag, "datum": "2026-01-10", **w}
    return pr.rechnung_speichern(con, pid, None, felder, heute())


def test_migration_laesst_alles_gelten(tmp_path, monkeypatch):
    d = Datenbank(tmp_path / "alt.sqlite3")
    monkeypatch.setattr(modul, "MIGRATIONEN", MIGRATIONEN[:9])
    d.migrieren()
    with d.schreiben() as con:
        for name, stand in (("Zaun", "fertig"), ("Bad", "laeuft")):
            con.execute(
                "INSERT INTO projekte_projekt (name, stand, budget, abschluss) VALUES (?, ?, ?, ?)",
                (name, stand, 900_00, "2025-01-01" if stand == "fertig" else None),
            )
        con.execute(
            "INSERT INTO projekte_rechnung (projekt_id, firma, datum, betrag, lohn, ueberweisung,"
            " bezahlt, link, notiz) VALUES (2, 'A', '2026-01-02', 40000, 0, 1, NULL, '', '')"
        )
        con.execute("INSERT INTO finanz_konto (name) VALUES ('Giro')")
        con.execute("INSERT INTO finanz_kontostand VALUES (1, '2026-01-01', 12300)")
        con.execute(
            "INSERT INTO finanz_ziel (name, betrag, vorhanden, foerderung, zins, laufzeit, notiz)"
            " VALUES ('Rad', 50000, 100, 0, 0, 0, '')"
        )
    monkeypatch.setattr(modul, "MIGRATIONEN", MIGRATIONEN)
    d.migrieren()
    with d.lesen() as con:
        zaun, bad = inv.vorhaben(con)
        assert [p.reihe for p in pr.alle(con, Projekt)] == [2, 1]
        assert zaun.kosten(TAG) == {}
        # 900 Budget, davon 400 als Rechnung offen
        assert bad.kosten(TAG) == {2027: (900_00, 900_00)} and bad.jahr is None
        [r] = pr.alle(con, Rechnung)
        assert (r.geplant, r.faellig, r.was, r.titel) == (False, None, "", "A")
        [k] = finanzen.konten(con)
        assert k["betrag"] == 123_00 and not k["zaehlt"]
        [z] = finanzen.ziele(con)
        assert (z.betrag, z.vorhanden, z.projekt_id) == (500_00, 1_00, None)
        assert inv.geld(con).frei == 0


def test_bezahltes_zaehlt_bis_zum_neuen_kontostand(con):
    tag = heute()
    finanzen.konto_anlegen(con, "Tagesgeld", 10000_00, tag - timedelta(days=20), True)
    finanzen.konto_anlegen(con, "Giro", 777_00, tag, False)
    pid = _projekt(con, kosten_von=5000_00, kosten_bis=5000_00)
    davor = (tag - timedelta(days=30)).isoformat()
    _rechnung(con, pid, "300", bezahlt=davor)  # steckt schon im Stand
    rid = _rechnung(con, pid, "1000")

    def stand():
        la = inv.lage(con, tag)
        return la.geld.frei, la.jahre[0].saldo[1]

    assert stand() == (10000_00, 10000_00 - 4700_00)
    pr.bezahlen(con, pr.holen(con, Rechnung, rid), tag)
    assert stand() == (9000_00, 10000_00 - 4700_00)  # unterm Strich ändert Bezahlen nichts
    assert inv.geld(con).bezahlt == [("Muster, Dach", 1000_00)]
    finanzen.staende_setzen(con, tag, {1: 8990_00})  # am selben Tag, aber danach
    assert inv.geld(con).bezahlt == [] and stand()[0] == 8990_00
    time.sleep(0.03)  # die Uhr unter Windows tickt grob
    zweite = _rechnung(con, pid, "50")
    pr.bezahlen(con, pr.holen(con, Rechnung, zweite), tag)  # am selben Tag nach dem Stand
    assert stand()[0] == 8940_00
    # wieder offen: Der Abzug verschwindet, die Rechnung steht wieder an
    werte = {"firma": "Muster", "betrag": "50", "datum": "2026-01-10", "bezahlt": ""}
    pr.rechnung_speichern(con, pid, pr.holen(con, Rechnung, zweite), werte, tag)
    assert stand() == (8990_00, 8990_00 - 3700_00)


def test_aeltester_stand_gilt(con):
    tag = heute()
    finanzen.konto_anlegen(con, "A", 1000_00, tag - timedelta(days=20), True)
    pid = _projekt(con)
    _rechnung(con, pid, "100", bezahlt=(tag - timedelta(days=5)).isoformat())
    assert inv.geld(con).frei == 900_00
    finanzen.konto_anlegen(con, "B", 500_00, tag, True)  # ein neues Konto macht A nicht neuer
    g = inv.geld(con)
    assert g.frei == 1400_00 and (g.stand, g.stand_bis) == (tag - timedelta(days=20), tag)


def test_notgroschen_und_andere_ziele_bleiben_liegen(con):
    tag = heute()
    einstellungen.setzen(con, inv.NOTGROSCHEN, 3000_00)
    assert inv.geld(con).frei == 0  # ohne Konto ist nichts bekannt
    finanzen.konto_anlegen(con, "A", 10000_00, tag, True)
    pid = _projekt(con)
    finanzen.ziel_speichern(con, fr.Ziel("Auto", 5000_00, 1500_00))
    ziel = finanzen.ziel_pruefen(
        {"name": "Neues Dach", "projekt": str(pid), "vorhanden": "900"}, None, {str(pid): "Dach"}
    )
    assert ziel.vorhanden == 0
    finanzen.ziel_speichern(con, ziel)
    assert inv.geld(con).frei == 5500_00
    pr.entfernen(con, Projekt, pid)
    assert [z.name for z in finanzen.ziele(con)] == ["Auto"]


def test_foerderung_kommt_an_und_ist_hoeher(con):
    tag = heute()
    finanzen.konto_anlegen(con, "A", 5000_00, tag - timedelta(days=3), True)
    pid = _projekt(con, kosten_von=4000_00, foerderung=1000_00, foerderung_am=tag, stand="laeuft")
    assert inv.lage(con, tag).jahre[0].saldo[1] == 2000_00
    p = pr.holen(con, Projekt, pid)
    pr.foerderung_da(con, p, {"foerderung": "1.250", "foerderung_da": tag.isoformat()}, tag)
    la = inv.lage(con, tag)
    assert la.geld.frei == 6250_00 and la.jahre[0].saldo[1] == 2250_00
    assert not la.jahre[0].foerderung
    finanzen.staende_setzen(con, tag, {1: 6250_00})
    assert inv.lage(con, tag).jahre[0].saldo[1] == 2250_00


def test_kredit_ersetzt_die_geplante_finanzierung(an):
    tag = heute()
    an.post("/finanzen/vermoegen/konto", data={"name": "A", "betrag": "1000", "zaehlt": "1"})
    with an.app.state.db.schreiben() as con:
        fin = {"fin_betrag": 6000_00, "fin_jahre": 5, "fin_zins": 0}
        pid = _projekt(con, kosten_von=6000_00, **fin)
        la = inv.lage(con, tag)
        assert la.jahre[0].saldo[1] == 1000_00 and la.jahre[1].raten == 1200_00
    kredit = {"name": "Dachkredit", "rest": "6000", "stand": tag.isoformat(), "zins": "0"}
    kredit |= {"rate": "100", "projekt": str(pid)}
    assert "Finanziert ein Vorhaben?" in an.get("/finanzen/kredit/neu").text
    assert an.post("/finanzen/kredit/neu", data=kredit | {"projekt": "99"}).status_code == 422
    assert an.post("/finanzen/kredit/neu", data=kredit).status_code == 303
    with an.app.state.db.lesen() as con:
        la = inv.lage(con, tag)
        assert pr.holen(con, Projekt, pid).fin_da == tag
        assert la.geld.erhalten == [("Kredit, Dach", 6000_00)]
        assert la.jahre[0].saldo[1] == 1000_00  # das Geld zählt genau einmal
        assert not any(j.raten for j in la.jahre)
    an.post("/finanzen/kredit/1/entfernen")
    with an.app.state.db.lesen() as con:
        assert inv.lage(con, tag).jahre[1].raten == 1200_00


def test_platz_und_neue_vorhaben(con):
    a, b, c_, d = (_projekt(con, n) for n in "ABCD")
    pr.speichern(con, Projekt, b, stand="fertig", abschluss=TAG)

    def namen():
        return "".join(x.name for x in inv.vorhaben(con) if inv.im_plan(x))

    assert namen() == "ACD"
    inv.platz(con, d, -1)
    assert namen() == "ADC"
    inv.platz(con, a, -1)  # schon oben
    inv.platz(con, c_, 1)  # schon unten
    assert namen() == "ADC"
    inv.platz(con, a, vor=c_)
    assert namen() == "DCA"
    inv.platz(con, a, vor=d)
    assert namen() == "ADC"
    _projekt(con, "E")
    assert namen() == "ADCE"


def test_steht_an(con):
    tag = heute()
    pid = _projekt(con, stand="laeuft")
    for tage, was in ((-2, "Anzahlung"), (7, "Abschlag"), (8, "Schluss")):
        faellig = (tag + timedelta(days=tage)).isoformat()
        werte = {"was": was, "firma": "Muster", "betrag": "4321", "faellig": faellig}
        pr.zahlung_planen(con, pid, None, werte, tag)
    gestern = tag - timedelta(days=1)
    pr.speichern(con, Projekt, pid, foerderung=9_00, foerderung_am=gestern)
    alt = _projekt(con, "Zaun", jahr=tag.year - 1)
    punkte = anstehend.alle(con, tag, ["projekte"])
    assert {p.titel for p in punkte} == {
        "Zahlung: Anzahlung",
        "Zahlung: Abschlag",
        "Ist die Förderung angekommen?",
        "Neues Jahr wählen: Zaun",
    }
    assert "4321" not in str(punkte) and "€" not in str(punkte)
    for nr in (pid, alt):
        pr.verwerfen(con, pr.holen(con, Projekt, nr), tag)
    assert anstehend.alle(con, tag, ["projekte"]) == []


# --- Seiten --------------------------------------------------------------------------------------


def _plan(c, **w):
    """Tagesgeld 10.000, Notgroschen 2.000, 500 im Monat, ein Dach für 30.000."""
    tag = heute()
    c.post("/finanzen/vermoegen/konto", data={"name": "Tagesgeld", "betrag": "10000"})
    r = c.post("/finanzen/vorhaben", data={"notgroschen": "2.000", "konto-1": "1"})
    assert r.status_code == 303
    gehalt = {"art": "einnahme", "name": "Gehalt", "betrag": "500", "rhythmus": "monatlich"}
    gehalt |= {"naechste": plus_monate(tag, 1).isoformat()}
    assert c.post("/finanzen/vertraege/neu", data=gehalt).status_code == 303
    r = c.post("/projekte/plan/neu", data={"name": "Dach"})
    assert r.headers["location"] == "/projekte/1/bearbeiten?von=plan"
    assert 'name="von" value="plan"' in c.get(r.headers["location"]).text
    werte = {"name": "Dach", "stand": "geplant", "jahr": str(tag.year + 1), "dringend": "muss"}
    werte |= {"kosten_von": "28.000", "kosten_bis": "30.000", "von": "plan", **w}
    r = c.post("/projekte/1/bearbeiten", data=werte)
    assert r.headers["location"] == "/projekte/plan#v-1", r.text
    return tag


def _p(c, pid=1):
    with c.app.state.db.lesen() as con:
        return pr.holen(con, Projekt, pid)


def test_leerer_plan_fuehrt_zum_naechsten_schritt(an):
    seite = an.get("/projekte/plan").text
    assert "Was habt ihr am Haus vor?" in seite and 'href="/finanzen/vermoegen"' in seite
    assert "Tragt Einnahmen" in seite and "marke-" not in seite
    leer = an.get("/finanzen/vorhaben").text
    assert "Erstes Vorhaben eintragen" in leer and "Noch gibt es kein Konto" in leer
    an.post("/finanzen/vermoegen/konto", data={"name": "Giro", "betrag": "100"})
    assert "Wählt die Konten aus" in an.get("/projekte/plan").text
    an.post("/projekte/plan/neu", data={"name": "Zaun"})
    seite = an.get("/projekte/plan?teil=jahre").text
    assert "Noch ohne Jahr" in seite and "Kosten schätzen" in seite
    assert an.post("/projekte/plan/neu", data={"name": " "}).status_code == 303
    assert "alert" in an.get("/projekte/plan").text


def test_plan_mit_vorschlag_finanzieren_und_rueckgaengig(an):
    tag = _plan(an, kosten_bis="40.000")
    seite = an.get("/projekte/plan?teil=jahre").text
    assert "Passt nicht. Es fehlen" in seite and "Löst zuerst" in seite
    assert "style=" not in seite and "<script>" not in seite
    assert "passt bis" in an.get("/projekte/plan/vorschlag").text  # bis dahin sind es 38.000
    an.post("/projekte/plan/finanzieren", data={"jahr": str(tag.year + 1)})
    fin = _p(an)
    assert fin.fin_betrag == 40000_00 - 8000_00 - (24 - tag.month) * 500_00
    seite = an.get("/projekte/plan?teil=jahre").text
    assert "finanziert: jetzt" in seite and "Rückgängig" in seite
    assert "Geplante Finanzierung" in an.get("/finanzen/vorhaben").text
    an.post("/projekte/plan/rueckgaengig", data={"teil": "jahre"})
    assert _p(an).fin_betrag == 0
    assert "Zurückgenommen" in an.get("/projekte/plan").text
    # günstiger geworden: Jetzt gibt es ein Jahr, in dem es passt
    werte = {"name": "Dach", "stand": "geplant", "kosten_von": "26000", "kosten_bis": "26000"}
    an.post("/projekte/1/bearbeiten", data=werte)
    assert _p(an).jahr == tag.year + 1  # nicht mitgeschickt, bleibt
    assert "nach " in an.get("/projekte/plan/vorschlag").text
    assert an.post("/projekte/plan/vorschlag").status_code == 303
    neu = _p(an).jahr
    # 8.000 heute, 18.000 fehlen: 36 volle Monate
    assert neu == plus_monate(tag, 36).year
    assert "Jetzt passt jedes Jahr" in an.get("/projekte/plan?teil=jahre").text
    an.post("/projekte/plan/rueckgaengig")
    assert _p(an).jahr == tag.year + 1


def test_verschieben_ohne_ziehen(an):
    am = date(heute().year + 1, 6, 1)
    tag = _plan(an, foerderung="1000", foerderung_am=am.isoformat())
    geplant = {"geplant": "1", "was": "Anzahlung", "firma": "Dach AG", "betrag": "5000"}
    r = an.post("/projekte/1/rechnungen/neu", data={**geplant, "faellig": am.isoformat()})
    assert r.status_code == 303
    r = an.post("/projekte/plan/1", data={"um": "1", "teil": "jahre"}, headers=HTMX)
    assert r.headers["location"] == "/projekte/plan?teil=jahre"
    assert _p(an).jahr == tag.year + 2 and _p(an).foerderung_am.year == tag.year + 2
    with an.app.state.db.lesen() as con:
        assert pr.alle(con, Rechnung)[0].faellig.year == tag.year + 2
    assert "steht jetzt in" in an.get("/projekte/plan").text
    an.post("/projekte/plan/rueckgaengig")
    assert _p(an).foerderung_am == am
    # über das Formular rückt der Rest ebenso mit
    werte = {"name": "Dach", "stand": "geplant", "jahr": str(tag.year + 3)}
    werte |= {"foerderung": "1000", "foerderung_am": am.isoformat()}
    an.post("/projekte/1/bearbeiten", data=werte)
    assert _p(an).foerderung_am.year == tag.year + 3
    eigener = date(tag.year + 4, 1, 1)
    werte |= {"jahr": str(tag.year + 2), "foerderung_am": eigener.isoformat()}
    an.post("/projekte/1/bearbeiten", data=werte)
    assert _p(an).foerderung_am == eigener
    an.post("/projekte/plan/1", data={"dringend": "soll", "jahr": ""})
    assert _p(an).jahr is None and _p(an).dringend == "soll"
    for falsch in ({"dringend": "sofort"}, {"jahr": "bald"}):
        assert an.post("/projekte/plan/1", data=falsch).status_code == 422
    assert an.post("/projekte/plan/9", data={"um": "1"}).status_code == 404
    assert an.post("/projekte/plan/1/platz", data={"um": "5"}).status_code == 422
    assert an.post("/projekte/plan/1/platz", data={"um": "-1"}).status_code == 303
    an.post("/projekte/plan/1", data={"jahr": str(tag.year + 60)})
    assert _p(an).jahr is None  # so weit reicht der Plan nicht


def test_fehler_im_formular_aendert_nichts(an):
    tag = _plan(an)
    werte = {"name": "Dach", "stand": "geplant", "jahr": str(tag.year + 2), "kosten_von": "5"}
    for falsch in (
        {"kosten_bis": "4"},
        {"foerderung": "x"},
        {"fin_betrag": "100", "fin_jahre": "31"},
        {"fin_betrag": "100", "fin_jahre": "5", "fin_zins": "99"},
        {"foerderung": "5", "foerderung_da": (tag + timedelta(days=1)).isoformat()},
    ):
        r = an.post("/projekte/1/bearbeiten", data=werte | falsch)
        assert r.status_code == 422 and 'role="alert"' in r.text, falsch
        assert _p(an).jahr == tag.year + 1


def test_zahlungsplan_wird_zur_rechnung(an):
    tag = _plan(an)
    angebot = {"firma": "Dach AG", "betrag": "1000,01"}
    an.post("/projekte/1/angebote/neu", data=angebot)
    an.post("/projekte/angebote/1/annehmen")
    assert "Abschläge vorschlagen" in an.get("/projekte/1").text
    an.post("/projekte/1/zahlungsplan")
    an.post("/projekte/1/zahlungsplan")  # zweimal getippt
    with an.app.state.db.lesen() as con:
        teile = pr.alle(con, Rechnung)
        assert [r.betrag for r in teile] == [300_00, 400_00, 300_01]
        [x] = inv.vorhaben(con)
        assert x.gesamt == (1000_01, 1000_01) and x.noch(tag) == (1000_01, 1000_01)
    formular = an.get("/projekte/1/rechnungen/neu").text
    assert "Gehört zu" in formular and "Anzahlung, Dach AG" in formular
    rechnung = {"firma": "Dach AG", "betrag": "310", "datum": tag.isoformat()}
    assert an.post("/projekte/1/rechnungen/neu", data={**rechnung, "zu": "77"}).status_code == 422
    assert an.post("/projekte/1/rechnungen/neu", data={**rechnung, "zu": "1"}).status_code == 303
    with an.app.state.db.lesen() as con:
        alle = {r.id: r for r in pr.alle(con, Rechnung)}
        assert len(alle) == 3 and not alle[1].geplant and alle[1].betrag == 310_00
        assert alle[1].was == "Anzahlung"
    assert "Geplante Zahlung" in an.get("/projekte/rechnungen/2").text
    assert "Rechnung vom" in an.get("/projekte/rechnungen/2?rechnung=1").text
    # Ein altes Formular macht aus der Rechnung nicht wieder eine geplante Zahlung
    alt = {"geplant": "1", "was": "A", "firma": "B", "betrag": "1"}
    assert an.post("/projekte/rechnungen/1", data=alt).status_code == 422
    an.post("/projekte/rechnungen/2/bezahlt")
    with an.app.state.db.lesen() as con:
        r = pr.holen(con, Rechnung, 2)
        assert (r.geplant, r.bezahlt, r.datum) == (False, tag, tag)
    seite = an.get("/projekte/1").text
    assert "Noch geplant" in seite and "Schlussrechnung" in seite


def test_foerderung_auf_der_projektseite(an):
    tag = _plan(an, foerderung="1000")
    assert "Noch ohne Auszahlungstermin" in an.get("/projekte/1").text
    assert "zählt noch nicht" in an.get("/projekte/plan").text
    assert _p(an).gefoerdert  # der Lohn zählt dann nicht für die Steuer
    r = an.post("/projekte/1/foerderung", data={"foerderung": "", "foerderung_da": "x"})
    assert r.status_code == 422 and "<details open>" in r.text
    daten = {"foerderung": "1.100", "foerderung_da": tag.isoformat()}
    assert an.post("/projekte/1/foerderung", data=daten).status_code == 303
    assert _p(an).foerderung == 1100_00 and "seitdem angekommen" in an.get("/projekte/plan").text
    an.post("/projekte/1/foerderung", data={"doch_nicht": "1"})
    assert _p(an).foerderung_da is None


def test_verwerfen_und_wieder_aufnehmen(an):
    _plan(an)
    an.post("/projekte/1/verwerfen")
    assert "Verworfen (1)" in an.get("/projekte").text
    assert "Was habt ihr am Haus vor?" in an.get("/projekte/plan").text
    assert "Wieder aufnehmen" in an.get("/projekte/1").text
    assert an.get("/projekte/1/bearbeiten").status_code == 200
    an.post("/projekte/1/verwerfen", data={"wieder": "1"})
    assert _p(an).stand == "geplant" and _p(an).verworfen is None


def test_sparziel_zum_projekt(an):
    tag = _plan(an)
    ziel = {"name": "Fürs Dach", "projekt": "1", "vorhanden": "700", "betrag": "5"}
    assert an.post("/finanzen/ziele/neu", data=ziel | {"projekt": "8"}).status_code == 422
    assert an.post("/finanzen/ziele/neu", data=ziel).status_code == 303
    seite = an.get("/finanzen/ziele").text
    assert "Fürs Dach" in seite and f"bis {tag.year + 1}" in seite and "28.000 bis 30.000" in seite
    assert "Einzahlen" not in seite  # kein eigenes „Vorhanden“
    assert an.post("/finanzen/ziele/1/einzahlen", data={"betrag": "5"}).status_code == 404
    assert "0,01" not in an.get("/finanzen/ziele/1").text
    with an.app.state.db.lesen() as con:
        assert inv.geld(con).frei == 8000_00
    r = an.post("/finanzen/ziele/1", data={"name": "Rad", "projekt": ""})
    assert r.status_code == 422  # wieder ein eigenes Ziel braucht einen Betrag
    an.post("/einstellungen/bereiche", data={"bereich": ["finanzen"]})
    assert "Projekte ist ausgeschaltet" in an.get("/finanzen/ziele").text
    assert an.get("/finanzen/vorhaben").status_code == 200


def test_zahlungen_in_der_vorschau_der_finanzen(an):
    tag = _plan(an)
    an.post("/projekte/1/stand", data={"stand": "laeuft"})
    zahlung = {"geplant": "1", "was": "Anzahlung", "firma": "Dach AG", "betrag": "4.444"}
    an.post("/projekte/1/rechnungen/neu", data={**zahlung, "faellig": tag.isoformat()})
    seite = an.get("/finanzen").text
    assert "Anzahlung, Dach 4.444" in seite and "Aus dem Ersparten" not in seite
    assert "gehen diesen Monat noch 4.444,00" in seite
    frei = re.search(r'grosse-zahl[^>]*">([^<]+)', seite).group(1)
    assert "4." not in frei  # der normale Monat bleibt davon unberührt
    assert "−4.444" in an.get("/finanzen/vorhaben").text


def test_falscher_notgroschen(an):
    assert an.post("/finanzen/vorhaben", data={"notgroschen": "viel"}).status_code == 422


# --- Das zweite Schloss --------------------------------------------------------------------------


@pytest.fixture
def pause(an, monkeypatch):
    jetzt = time.time()
    _plan(an)
    monkeypatch.setattr(schutz.time, "time", lambda: jetzt + 16 * 60)
    return an


def test_ohne_schluessel_keine_angaben_aus_den_finanzen(pause):
    seite = pause.get("/projekte/plan?teil=jahre").text
    assert "Finanzen aufschließen" in seite and "28.000 bis 30.000" in seite
    for geheim in (
        "Tagesgeld",
        ">8.000",
        "−2.000",
        "Rücklage",
        "Verfügbar",
        "fehlen",
        "marke-",
        "class=strich",
    ):
        assert geheim not in seite, geheim
    ziel = pause.get("/projekte/plan/vorschlag").headers["location"]
    assert ziel == "/finanzen/entsperren?weiter=/projekte/plan/vorschlag"
    jahr = {"jahr": str(heute().year + 1)}
    assert "Deine Eingaben sind noch da" in pause.post("/projekte/plan/finanzieren", data=jahr).text
    r = pause.post("/projekte/plan/finanzieren", data=jahr, headers=HTMX)
    assert r.status_code == 401 and "projekte/plan" in r.headers["hx-redirect"]
    assert _p(pause).fin_betrag == 0
    pause.post("/projekte/plan/1", data={"um": "1"})  # Verschieben geht auch so
    seite = pause.get("/projekte/plan").text
    assert "steht jetzt in" in seite and "Es fehlen" not in seite
    weiter = "/projekte/plan?teil=jahre"
    r = pause.post("/finanzen/entsperren", data={"weiter": weiter, "finanz_passwort": PASSWORT})
    assert r.headers["location"] == weiter
    assert "Tagesgeld" in pause.get(weiter).text


def test_ohne_finanzen_zeigt_der_plan_nur_kosten(an):
    _plan(an)
    an.post("/einstellungen/bereiche", data={"bereich": ["projekte"]})
    seite = an.get("/projekte/plan").text
    assert "braucht der Plan den Bereich Finanzen" in seite and "Tagesgeld" not in seite
    assert an.get("/projekte/plan/vorschlag").status_code == 404
    an.post("/einstellungen/bereiche", data={"bereich": ["finanzen"]})
    assert an.get("/projekte/plan").status_code == 404


def test_plan_braucht_eine_anmeldung(an):
    an.post("/abmelden")
    assert an.get("/projekte/plan").headers["location"].startswith("/login")


def test_alter_kontostand_ist_neben_der_zahl_zu_sehen(an):
    tag = heute()
    with an.app.state.db.schreiben() as con:
        finanzen.konto_anlegen(con, "A", 1000_00, plus_monate(tag, -1) + timedelta(days=1), True)
    for seite in ("/projekte/plan", "/finanzen/vorhaben"):
        assert "veraltet" not in an.get(seite).text
    with an.app.state.db.schreiben() as con:
        con.execute("UPDATE finanz_kontostand SET tag = ?", (plus_monate(tag, -1).isoformat(),))
    for seite in ("/projekte/plan", "/finanzen/vorhaben"):
        text = an.get(seite).text
        assert "Diese Zahl ist veraltet" in text and "Stand eintragen" in text
