"""Finanzen: Rechenregeln, zweites Schloss, Seiten, Kontoauszug und Export."""

import re
import time
from dataclasses import replace
from datetime import date, timedelta

import pytest

from app import anstehend, finanzen, geld, schutz, suche
from app import finanzen_rechnen as r
from app import finanzen_umsaetze as u
from app.einstellungen import EingabeFehler
from app.geld import plus_monate
from app.web import heute
from tests.conftest import PASSWORT

TAG = date(2027, 3, 10)


def posten(name="Vertrag", betrag=100_00, naechste=date(2027, 4, 1), **kw):
    return r.Posten(name, betrag, naechste, **{"stand": TAG, **kw})


# --- Beträge -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "cent"),
    [
        ("12,50", 1250),
        ("12.5", 1250),
        ("1.234", 123400),
        ("1.234,5 €", 123450),
        ("1,234.56", 123456),
        ("-8", -800),
        ("−8,01", -801),
        ("8,00-", -800),
        ("+3 EUR", 300),
        ("0,07", 7),
        ("1234567,89", 123456789),
        ("", None),
        ("abc", None),
        ("1,2,3", None),
        ("1.23.4", None),
        ("12,345,6", None),
        ("nan", None),
        ("1e5", None),
        ("--5", None),
    ],
)
def test_cent(text, cent):
    assert geld.cent(text) == cent


def test_anzeige():
    assert geld.euro(-123450) == "−1.234,50\u00a0€"
    assert geld.euro(5) == "0,05\u00a0€"
    assert geld.euro_rund(149) == "1\u00a0€" and geld.euro_rund(150) == "2\u00a0€"
    assert geld.euro_rund(-49) == "0\u00a0€"
    assert geld.cent(geld.eingabe(-123405)) == -123405
    assert geld.prozent("3,45") == 3450 and geld.prozent_text(3450) == "3,45"
    assert geld.prozent("0,005") == 5 and geld.prozent_text(5) == "0,005"
    assert geld.prozent_text(4000) == "4"


@pytest.mark.parametrize("text", ["", "x", "0", "-5", "99999999999", "12,345", "1,234 €"])
def test_unbrauchbare_betraege(text):
    """Drei Stellen nach dem Komma sind im Formular ein Tippfehler, keine Tausender."""
    with pytest.raises(EingabeFehler):
        geld.betrag(text)


def test_tausender_bleiben_lesbar():
    assert geld.betrag("1.234") == 123400 and geld.betrag("1,234.50") == 123450
    assert geld.cent("1,234") == 123400, "im Kontoauszug weiter erlaubt"


def test_ruecklage_wird_aufgerundet():
    assert geld.geteilt_auf(100, 3) == 34 and geld.geteilt_auf(99, 3) == 33


# --- Zahlungstage --------------------------------------------------------------------------------


def test_monatsende_und_schaltjahr():
    assert geld.plus_monate(date(2027, 1, 31), 1) == date(2027, 2, 28)
    assert geld.plus_monate(date(2028, 1, 31), 1) == date(2028, 2, 29)
    assert geld.plus_monate(date(2028, 2, 29), 12) == date(2029, 2, 28)
    assert geld.plus_monate(date(2028, 2, 29), 48) == date(2032, 2, 29)
    assert geld.plus_monate(date(2027, 1, 15), -1) == date(2026, 12, 15)
    p = posten(naechste=date(2028, 1, 31))
    assert r.zahlungen(p, date(2028, 1, 1), date(2028, 4, 30)) == [
        date(2028, 1, 31),
        date(2028, 2, 29),
        date(2028, 3, 31),
        date(2028, 4, 30),
    ]


@pytest.mark.parametrize(
    ("rhythmus", "monate"),
    [
        ("quartal", [2, 5, 8, 11]),
        ("halbjahr", [2, 8]),
        ("jahr", [8]),
        ("einmalig", [8]),
    ],
)
def test_rhythmen(rhythmus, monate):
    p = posten(naechste=date(2027, 8, 31), rhythmus=rhythmus, stand=date(2027, 7, 1))
    tage = r.zahlungen(p, date(2027, 6, 1), date(2028, 5, 31))
    if rhythmus == "jahr" or rhythmus == "einmalig":
        assert tage == [date(2027, 8, 31)]
    else:
        assert {t.month for t in tage} == set(monate)
        assert all(t == geld.monatsende(t) for t in tage)


def test_laufender_monat_zaehlt_die_schon_gezahlte_miete():
    """Eingetragen am 10. März, nächste Miete am 1. April: Die vom 1. März ist schon weg."""
    miete = posten(naechste=date(2027, 4, 1))
    assert r.zahlungen(miete, date(2027, 3, 1), date(2027, 3, 31)) == [date(2027, 3, 1)]
    erst_im_mai = posten(naechste=date(2027, 5, 15))
    assert r.zahlungen(erst_im_mai, date(2027, 3, 1), date(2027, 4, 30)) == []


def test_nach_dem_ende_wird_nichts_gezahlt():
    p = posten(ende=date(2027, 5, 31))
    assert len(r.zahlungen(p, date(2027, 4, 1), date(2027, 12, 31))) == 2
    assert len(r.zahlungen(replace(p, verlaengerung=12), TAG, date(2027, 12, 31))) == 9
    weg = replace(p, verlaengerung=12, gekuendigt=True)
    assert len(r.zahlungen(weg, TAG, date(2027, 12, 31))) == 2
    assert r.naechste_zahlung(p, date(2027, 5, 2)) is None


def test_naechste_zahlung_rueckt_weiter():
    p = posten(naechste=date(2027, 1, 31), stand=date(2027, 1, 5))
    assert r.naechste_zahlung(p, date(2027, 1, 6)) == date(2027, 1, 31)
    assert r.naechste_zahlung(p, date(2027, 2, 1)) == date(2027, 2, 28)
    assert r.naechste_zahlung(p, date(2027, 2, 28)) == date(2027, 2, 28)
    assert r.naechste_zahlung(p, date(2029, 3, 1)) == date(2029, 3, 31)
    einmal = posten(naechste=date(2027, 3, 9), rhythmus="einmalig")
    assert r.naechste_zahlung(einmal, TAG) is None


# --- Kündigung -----------------------------------------------------------------------------------


def test_kuendigungsfrist():
    p = posten(ende=date(2027, 12, 31), frist="3m", verlaengerung=12)
    assert r.kuendigen_bis(p, TAG) == date(2027, 9, 30)
    faellig = lambda tag, p=p: r.pruefen_faellig(p, tag)  # noqa: E731
    assert faellig(date(2027, 8, 18)) is None
    assert faellig(date(2027, 8, 19)) == (date(2027, 9, 30), "kündigen")
    assert faellig(date(2027, 9, 30)) and faellig(date(2027, 10, 1)) is None
    # verpasst: verlängert sich, nächstes Jahr wieder
    assert r.vertragsende(p, date(2028, 1, 1)) == date(2028, 12, 31)
    assert faellig(date(2028, 9, 1)) == (date(2028, 9, 30), "kündigen")
    behalten = replace(p, behalten=date(2027, 12, 31))
    assert faellig(date(2027, 9, 1), behalten) is None
    assert faellig(date(2028, 9, 1), behalten)
    assert faellig(date(2027, 9, 1), replace(p, gekuendigt=True)) is None
    assert r.kuendigen_bis(replace(p, frist="14t"), TAG) == date(2027, 12, 17)


def test_monatlich_kuendbar_draengt_nur_beim_ersten_mal():
    p = posten(ende=date(2027, 4, 30), frist="1m", verlaengerung=1)
    assert r.pruefen_faellig(p, TAG)
    assert r.pruefen_faellig(p, date(2027, 6, 10)) is None
    assert r.vertragsende(p, date(2027, 6, 10)) == date(2027, 6, 30)


def test_vertrag_der_von_selbst_endet():
    p = posten(ende=date(2027, 4, 1))
    assert r.pruefen_faellig(p, TAG) == (date(2027, 4, 1), "endet")
    assert r.pruefen_faellig(p, date(2027, 4, 2)) is None


# --- Vorschau und Rücklage -----------------------------------------------------------------------


def test_vorschau_und_ruecklage():
    alle = [
        posten("Gehalt", 3000_00, einnahme=True),
        posten("Bonus", 1200_00, date(2027, 11, 30), rhythmus="jahr", einnahme=True),
        posten("Miete", 1000_00),
        posten("Versicherung", 600_00, date(2028, 1, 1), rhythmus="jahr"),
        posten("Steuer", 90_00, date(2027, 5, 15), rhythmus="quartal"),
        posten("Kfz", 120_00, date(2027, 4, 1), rhythmus="halbjahr"),
        posten("Sofa", 800_00, date(2027, 6, 5), rhythmus="einmalig"),
    ]
    monate = r.vorschau(alle, [], 500_00, TAG)
    assert len(monate) == 12 and monate[0].beginn == date(2027, 3, 1)
    assert monate[0].einnahmen == 3000_00 and monate[0].ausgaben == 1500_00
    assert monate[8].einnahmen == 4200_00  # November
    assert [m.beginn.month for m in monate if m.besonders] == [4, 5, 8, 10, 11, 1, 2]
    assert [m.beginn.month for m in monate if m.teuer] == [6, 1]
    rueck = r.ruecklage(alle, [], monate, TAG)
    # 600 + 4 × 90 + 2 × 120 im Jahr
    assert rueck.monatlich == 100_00
    assert rueck.jetzt == 10_00  # im Januar fehlen sonst genau zehn Euro
    assert r.normaler_monat(alle, monate[0], rueck) == 3000_00 - 1500_00 - 100_00


def test_ruecklage_die_heute_schon_fehlt():
    p = posten(betrag=1200_00, naechste=date(2027, 5, 1), rhythmus="jahr")
    monate = r.vorschau([p], [], 0, TAG)
    # März, April und Mai bringen 300, im Mai gehen 1200 ab
    assert r.ruecklage([p], [], monate, TAG) == r.Ruecklage(100_00, 900_00)
    endet = replace(p, ende=date(2027, 4, 30))
    assert r.ruecklage([endet], [], r.vorschau([endet], [], 0, TAG), TAG).monatlich == 0


def test_schon_bezahltes_in_diesem_monat_braucht_keine_ruecklage():
    p = posten(betrag=1200_00, naechste=date(2027, 3, 1), rhythmus="jahr", stand=date(2027, 2, 1))
    assert r.ruecklage([p], [], r.vorschau([p], [], 0, TAG), TAG) == r.Ruecklage(100_00, 0)


# --- Sparziele -----------------------------------------------------------------------------------


def test_sparrate():
    z = r.Ziel("Rad", 1000_00, 100_00, date(2027, 6, 1), foerderung=200_00)
    assert z.offen == 700_00 and r.sparrate(z, TAG) == 233_34
    assert r.sparrate(replace(z, bis=date(2027, 3, 31)), TAG) == 700_00
    assert r.sparrate(replace(z, bis=date(2026, 1, 1)), TAG) == 700_00
    assert r.sparrate(replace(z, bis=None), TAG) is None
    assert replace(z, vorhanden=799_99).anteil == 99 and replace(z, vorhanden=900_00).anteil == 100
    assert replace(z, foerderung=2000_00).offen == 0


def test_frueheres_ziel_geht_vor():
    a = r.Ziel("A", 600_00, bis=date(2027, 9, 1))
    b = r.Ziel("B", 1200_00, bis=date(2028, 3, 1))
    c = r.Ziel("C", 100_00)
    eins, zwei, drei = r.aussichten([c, b, a], 150_00, TAG)
    assert (eins.ziel.name, eins.rate, eins.reicht) == ("A", 100_00, True)
    assert (zwei.ziel.name, zwei.reicht, zwei.fehlt) == ("B", False, 50_00)
    assert zwei.fertig == date(2029, 3, 1)  # 1200 mit 50 im Monat
    assert drei.reicht is None and drei.rate is None and drei.fertig is None
    nichts = r.aussichten([a], -10_00, TAG)[0]
    assert nichts.reicht is False and nichts.fehlt == 100_00 and nichts.fertig is None


def test_finanzierung():
    z = r.Ziel("Dach", 10_000_00, zins=6000, laufzeit=12)
    assert r.finanzierung(z) == (860_67, 328_04)
    assert r.finanzierung(replace(z, zins=0)) == (833_34, 8)
    assert r.finanzierung(replace(z, laufzeit=0)) is None
    assert r.finanzierung(replace(z, vorhanden=10_000_00)) is None


# --- Kredit --------------------------------------------------------------------------------------


KREDIT = r.Kredit("Haus", 100_000_00, date(2027, 1, 31), 3000, 500_00)


def test_monatszins_wird_kaufmaennisch_gerundet():
    assert r.monatszins(100_000_00, 3000) == 250_00
    assert r.monatszins(200, 3000) == 1  # 0,5 Cent
    assert r.monatszins(199, 3000) == 0


def test_tilgungsplan_geht_auf_den_cent_auf():
    plan = r.tilgungsplan(KREDIT)
    assert plan.ok and plan.raten[0].zins == 250_00 and plan.raten[0].rest == 99_750_00
    assert plan.raten[0].tag == date(2027, 2, 28) and plan.raten[1].tag == date(2027, 3, 31)
    assert len(plan.raten) == 278  # aus der Formel: 277,6 Monate
    assert sum(x.tilgung for x in plan.raten) == KREDIT.rest
    assert plan.raten[-1].rest == 0 and 0 < plan.raten[-1].zahlung <= KREDIT.rate
    jahre = r.je_jahr(plan)
    assert sum(j.zins for j in jahre) == plan.zinsen and jahre[-1].rest == 0


@pytest.mark.parametrize("rate", [1, 249_99, 250_00])
def test_zu_kleine_rate(rate):
    plan = r.tilgungsplan(replace(KREDIT, rate=rate))
    assert not plan.ok and "Zinsen" in plan.grund and plan.ende is None
    assert r.rest_am(replace(KREDIT, rate=rate), plan, date(2040, 1, 1)) == KREDIT.rest


def test_kredit_der_ewig_dauert():
    plan = r.tilgungsplan(replace(KREDIT, rate=250_01, zins=3000))
    assert plan.ok or "100 Jahre" in plan.grund
    assert "100 Jahre" in r.tilgungsplan(replace(KREDIT, rate=10_00, zins=0, rest=99_999_00)).grund


def test_sondertilgung_rettet_eine_zu_kleine_rate():
    assert r.tilgungsplan(replace(KREDIT, rate=250_00, sonder=5000_00)).ok


def test_zins_null_und_abbezahlt():
    plan = r.tilgungsplan(replace(KREDIT, zins=0))
    assert len(plan.raten) == 200 and plan.zinsen == 0
    leer = replace(KREDIT, rest=0)
    assert r.tilgungsplan(leer).ok and r.tilgungsplan(leer).ende is None
    assert r.kreditrate(leer, r.tilgungsplan(leer), TAG) == 0


def test_restschuld_und_rate_im_monat():
    plan = r.tilgungsplan(KREDIT)
    assert r.rest_am(KREDIT, plan, date(2027, 2, 27)) == 100_000_00
    assert r.rest_am(KREDIT, plan, date(2027, 2, 28)) == 99_750_00
    assert r.rest_am(KREDIT, plan, date(2060, 1, 1)) == 0
    assert r.kreditrate(KREDIT, plan, date(2027, 1, 1)) == 500_00
    assert r.kreditrate(KREDIT, plan, date(2026, 12, 1)) == 0
    letzte = plan.raten[-1]
    assert r.kreditrate(KREDIT, plan, letzte.tag) == letzte.zahlung
    assert r.kreditrate(KREDIT, plan, date(2060, 1, 1)) == 0


def test_was_eine_sondertilgung_bringt():
    einmal = r.sondertilgung(KREDIT, date(2027, 1, 31), 10_000_00, False)
    assert einmal.nachher.zinsen < einmal.vorher.zinsen
    assert einmal.zinsen == einmal.vorher.zinsen - einmal.nachher.zinsen
    assert einmal.monate == len(einmal.vorher.raten) - len(einmal.nachher.raten) == 38
    jaehrlich = r.sondertilgung(KREDIT, date(2027, 1, 31), 1000_00, True)
    assert jaehrlich.monate > 0 and jaehrlich.nachher.raten[11].sonder == 1000_00
    alles = r.sondertilgung(KREDIT, date(2027, 1, 31), 200_000_00, False)
    assert alles.nachher.raten == ()
    # später im Plan: Bis dahin ist beides gleich, das Ende bleibt dasselbe wie im Tilgungsplan
    mitten = r.sondertilgung(KREDIT, date(2028, 2, 5), 10_000_00, False)
    assert mitten.bezahlt == 12 and mitten.vorher == r.tilgungsplan(KREDIT)
    assert mitten.nachher.raten[:11] == mitten.vorher.raten[:11]
    assert mitten.nachher.raten[11].sonder == 10_000_00 and 0 < mitten.zinsen < einmal.zinsen
    spaeter = r.sondertilgung(KREDIT, date(2028, 2, 5), 1000_00, True).nachher.raten
    assert [i for i, x in enumerate(spaeter[:40], 1) if x.sonder] == [24, 36]
    assert alles.zinsen == alles.vorher.zinsen


def test_sondertilgung_zaehlt_zur_ruecklage():
    k = replace(KREDIT, sonder=1200_00)
    monate = r.vorschau([], [k], 0, TAG)
    assert monate[0].regelmaessig == 500_00
    assert [z.tag for m in monate for z in m.besonders] == [date(2028, 1, 31)]
    assert r.ruecklage([], [k], monate, TAG).monatlich == 100_00


# --- Kontoauszug ---------------------------------------------------------------------------------


def _umsaetze(kopf, zeilen, trenner=";"):
    return "\r\n".join([*kopf, *(trenner.join(f'"{f}"' for f in z) for z in zeilen)])


def test_auszug_mit_vorspann_in_windows_1252():
    text = _umsaetze(
        ["Umsatzanzeige;Datei erstellt am: 01.03.2027", "", "Kontoname;Girokonto", ""],
        [
            [
                "Buchung",
                "Wertstellungsdatum",
                "Auftraggeber/Empfänger",
                "Buchungstext",
                "Verwendungszweck",
                "Saldo",
                "Währung",
                "Betrag",
                "Währung",
            ],
            [
                "01.02.2027",
                "01.02.2027",
                "Bäckerei Müller",
                "Lastschrift",
                "x",
                "1.000,00",
                "EUR",
                "-1.234,56",
                "EUR",
            ],
            ["Summe", "", "", "", "", "", "", "9,00", ""],
        ],
    )
    assert u.lesen(text.encode("cp1252")) == [
        u.Umsatz(date(2027, 2, 1), -1234_56, "Bäckerei Müller")
    ]
    assert u.lesen(text.encode("utf-8-sig"))[0].wer == "Bäckerei Müller"
    assert u.lesen(text.encode("utf-16"))[0].wer == "Bäckerei Müller"


@pytest.mark.parametrize(
    ("text", "erwartet"),
    [
        (
            '"Buchungsdatum";"Status";"Zahlungspflichtige*r";"Zahlungsempfänger*in";"Betrag (€)"\n'
            '"01.02.27";"Gebucht";"Ich";"Vermieter";"-800"\n'
            '"28.02.27";"Gebucht";"Firma";"Ich";"2.500,5"',
            [(date(2027, 2, 1), -800_00, "Vermieter"), (date(2027, 2, 28), 2500_50, "Firma")],
        ),
        (
            "Buchungstag;Begünstigter / Auftraggeber;Soll;Haben;Währung\n"
            "01.02.2027;Strom;-50,00;;EUR\n02.02.2027;Amt;;60,00;EUR",
            [(date(2027, 2, 1), -50_00, "Strom"), (date(2027, 2, 2), 60_00, "Amt")],
        ),
        (
            "Buchungstag;Empfänger/Zahlungspflichtiger;Umsatz; \n01.02.2027;A;50,00;S\n"
            "02.02.2027;B;60,00;H",
            [(date(2027, 2, 1), -50_00, ""), (date(2027, 2, 2), 60_00, "")],
        ),
        (
            '"Date","Payee","Amount (EUR)"\n"2027-02-01","Shop, groß","-12.5"',
            [(date(2027, 2, 1), -12_50, "Shop, groß")],
        ),
        (
            "Buchungstag\tBuchungstext\tUmsatz in EUR\n"
            "01.02.2027\tEmpfänger: Verein e.V. Kto/IBAN: 1 Buchungstext: Beitrag\t-5,00\n"
            "offen\tKarte\t-1,00\n03.02.2027\tKARTE Laden 2027-02-03 1234\t-7,00",
            [(date(2027, 2, 1), -5_00, "Verein e.V."), (date(2027, 2, 3), -7_00, "KARTE Laden")],
        ),
    ],
)
def test_formate_verschiedener_banken(text, erwartet):
    assert [(x.tag, x.betrag, x.wer) for x in u.lesen(text.encode())] == erwartet


@pytest.mark.parametrize(
    "daten",
    [b"", b"hallo", b"Datum;Betrag\nx;y", b"\x00\x01\x02", b"%PDF-1.7", b"x" * (5 * 2**20 + 1)],
)
def test_unlesbare_dateien(daten):
    with pytest.raises(EingabeFehler):
        u.lesen(daten)


def _monatlich(wer, betrag, tag=1, monate=range(1, 7), jahr=2027):
    return [u.Umsatz(date(jahr, m, tag), betrag, wer) for m in monate]


def test_wiederkehrendes_finden():
    alle = [
        *_monatlich("Vermieter Miete", -900_00),
        *[u.Umsatz(date(2027, m, 28), 2500_00 + m * 1000, "Firma") for m in range(1, 7)],
        *_monatlich("Versicherung AG", -20_00, 15),
        *[u.Umsatz(date(2027, m, 15), -90_00, "Versicherung AG") for m in (1, 4)],
        *[u.Umsatz(date(2027, 1, 3) + timedelta(days=n * 5), -40_00, "Markt") for n in range(30)],
        u.Umsatz(date(2027, 3, 3), -50_00, "Einmal"),
        *_monatlich("Früher", -10_00, monate=range(1, 4)),
        *_monatlich("Baukredit", -700_00),
    ]
    v = {(x.name, x.rhythmus): x for x in u.vorschlaege(alle, date(2027, 6, 30))}
    assert set(v) == {
        ("Firma", "monatlich"),
        ("Vermieter Miete", "monatlich"),
        ("Versicherung AG", "monatlich"),
        ("Versicherung AG", "quartal"),
        ("Baukredit", "monatlich"),
    }
    miete = v["Vermieter Miete", "monatlich"]
    assert (miete.betrag, miete.naechste, miete.gruppe) == (900_00, date(2027, 7, 1), "wohnen")
    assert v["Firma", "monatlich"].einnahme and v["Firma", "monatlich"].betrag == 2560_00
    assert v["Versicherung AG", "quartal"].naechste == date(2027, 7, 15)
    assert v["Versicherung AG", "quartal"].gruppe == "versicherung"
    assert v["Baukredit", "monatlich"].kredit


def test_wochenende_verschiebt_den_zahltag_nicht():
    tage = [date(2027, 1, 1), date(2027, 2, 1), date(2027, 3, 1), date(2027, 5, 3)]
    tage.insert(3, date(2027, 4, 1))
    alle = [u.Umsatz(t, -10_00, "Abo") for t in tage]
    assert u.vorschlaege(alle, date(2027, 5, 10))[0].naechste == date(2027, 6, 1)


def test_gruppe_raten():
    assert u.gruppe_raten("Kfz-Versicherung") == "versicherung"
    assert u.gruppe_raten("Gasthaus Adler") == "sonstiges"
    assert u.gruppe_raten("Gas und Wasser GmbH") == "wohnen"


# --- Seiten --------------------------------------------------------------------------------------


@pytest.fixture
def f(c):
    assert c.post("/einstellungen/bereiche", data={"bereich": "finanzen"}).status_code == 303
    return c


SEITEN = [
    "",
    "/budget",
    "/vertraege",
    "/vertraege/neu",
    "/ziele",
    "/ziele/neu",
    "/kredit",
    "/kredit/neu",
    "/vermoegen",
    "/import",
    "/export/vertraege.csv",
    "/export/ausgaben.csv",
    "/export/konten.csv",
]


def vertrag(**kw):
    basis = {
        "art": "ausgabe",
        "name": "Hausrat",
        "betrag": "123,45",
        "rhythmus": "jahr",
        "naechste": (heute() + timedelta(days=40)).isoformat(),
        "gruppe": "versicherung",
        "verlaengerung": "12",
    }
    return basis | kw


def fuellen(c):
    """Beispiel mit allem, was es gibt."""
    tag = heute()
    for daten in (
        vertrag(art="einnahme", name="Gehalt", betrag="3000", rhythmus="monatlich"),
        vertrag(name="Miete", betrag="900", rhythmus="monatlich", gruppe="wohnen"),
        vertrag(ende=(tag + timedelta(days=60)).isoformat(), frist="1m", anbieter="Muster AG"),
        vertrag(name="Sofa", rhythmus="einmalig"),
    ):
        assert c.post("/finanzen/vertraege/neu", data=daten).status_code == 303
    assert c.post("/finanzen/budget/festlegen", data={"lebensmittel": "400"}).status_code == 303
    ausgabe = {"betrag": "54,32", "gruppe": "lebensmittel"}
    assert c.post("/finanzen/budget/ausgabe", data=ausgabe).status_code == 303
    ziel = {"name": "Urlaub", "betrag": "1200", "vorhanden": "300", "laufzeit": "12", "zins": "5"}
    ziel |= {"bis": geld.plus_monate(tag, 9).isoformat(), "foerderung": "100"}
    assert c.post("/finanzen/ziele/neu", data=ziel).status_code == 303
    kredit = {"name": "Hauskredit", "rest": "100.000", "stand": tag.isoformat(), "zins": "3"}
    kredit |= {"rate": "600", "bindung": geld.plus_monate(tag, 11).isoformat(), "sonder": "500"}
    assert c.post("/finanzen/kredit/neu", data=kredit).status_code == 303
    konto = {"name": "Giro", "betrag": "-20,50"}
    assert c.post("/finanzen/vermoegen/konto", data=konto).status_code == 303
    alt = (tag - timedelta(days=10)).isoformat()
    daten = {"tag": alt, "konto-1": "100"}
    assert c.post("/finanzen/vermoegen/staende", data=daten).status_code == 303


@pytest.mark.parametrize("seite", [*SEITEN, "/entsperren"])
def test_ausgeschaltet_gibt_es_nichts(c, seite):
    assert c.get(f"/finanzen{seite}").status_code == 404
    assert c.post("/finanzen/budget/ausgabe", data={"betrag": "1"}).status_code == 404


def test_ohne_anmeldung_kein_zugang(f):
    f.post("/abmelden")
    for seite in SEITEN:
        assert f.get(f"/finanzen{seite}").headers["location"].startswith("/login")


def test_leere_seiten_sagen_was_zu_tun_ist(f):
    assert "Aus Kontoauszug vorschlagen" in f.get("/finanzen").text
    for seite in SEITEN:
        antwort = f.get(f"/finanzen{seite}")
        assert antwort.status_code == 200, seite
        assert antwort.headers["cache-control"] == "no-store"


def test_alle_seiten_mit_inhalt(f):
    fuellen(f)
    for seite in [*SEITEN, "/vertraege/3", "/ziele/1", "/kredit/1"]:
        antwort = f.get(f"/finanzen{seite}")
        assert antwort.status_code == 200, seite
        assert "style=" not in antwort.text and "<script>" not in antwort.text
    start = f.get("/finanzen").text
    # 123,45 im Jahr und 500 Sondertilgung, auf zwölf Monate
    assert "51,96\u00a0€" in start
    assert "54,32" in f.get("/finanzen/budget").text
    assert "entscheiden" in f.get("/finanzen/vertraege").text
    assert "100,00\u00a0€ Förderung" in f.get("/finanzen/ziele").text
    assert "Finanziert:" in f.get("/finanzen/ziele").text
    assert "Der Zins ist fest bis" in f.get("/finanzen/kredit").text
    vermoegen = f.get("/finanzen/vermoegen").text
    assert "−20,50\u00a0€" in vermoegen and "<svg" in vermoegen


def test_unbekannte_nummern(f):
    for pfad in ("vertraege/9", "ziele/9", "kredit/9", "export/quatsch.csv", "budget?monat=x"):
        assert f.get(f"/finanzen/{pfad}").status_code == 404
    for pfad in ("vertraege/9", "vertraege/9/behalten", "ziele/9/einzahlen", "kredit/9/sonder"):
        assert f.post(f"/finanzen/{pfad}", data={"betrag": "1"}).status_code == 404


@pytest.mark.parametrize(
    "falsch",
    [
        {"name": " "},
        {"name": "x" * 81},
        {"betrag": "viel"},
        {"betrag": "0"},
        {"betrag": "-5"},
        {"rhythmus": "wöchentlich"},
        {"naechste": "2027-02-30"},
        {"naechste": "0001-01-01"},
        {"ende": "bald"},
        {"frist": "9m"},
        {"gruppe": "x"},
        {"art": ""},
        {"dokument": "javascript:alert(1)"},
        {"dokument": "//fremd.example/x\\"},
        {"verlaengerung": "7"},
    ],
)
def test_falsche_vertraege(f, falsch):
    antwort = f.post("/finanzen/vertraege/neu", data=vertrag(notiz="bleibt stehen", **falsch))
    assert antwort.status_code == 422
    assert 'role="alert"' in antwort.text and 'value="bleibt stehen"' in antwort.text
    with f.app.state.db.lesen() as con:
        assert finanzen.posten(con) == []


@pytest.mark.parametrize(
    ("pfad", "daten"),
    [
        ("budget/ausgabe", {"betrag": "x", "gruppe": "lebensmittel"}),
        ("budget/ausgabe", {"betrag": "5", "gruppe": "versicherung"}),
        ("budget/ausgabe", {"betrag": "5", "gruppe": "freizeit", "tag": "2090-01-01"}),
        ("budget/festlegen", {"lebensmittel": "viel"}),
        ("ziele/neu", {"name": "A", "betrag": ""}),
        ("ziele/neu", {"name": "A", "betrag": "5", "laufzeit": "ewig"}),
        ("ziele/neu", {"name": "A", "betrag": "5", "zins": "99"}),
        ("kredit/neu", {"name": "A", "rest": "5", "stand": "2090-01-01", "zins": "3", "rate": "1"}),
        ("kredit/neu", {"name": "A", "rest": "5", "stand": "2020-01-01", "zins": "", "rate": "1"}),
        ("vermoegen/konto", {"name": "", "betrag": "5"}),
        ("vermoegen/staende", {"tag": "2090-01-01"}),
    ],
)
def test_andere_falsche_eingaben(f, pfad, daten):
    f.post("/finanzen/vermoegen/konto", data={"name": "Giro", "betrag": "1"})
    antwort = f.post(f"/finanzen/{pfad}", data=daten)
    assert antwort.status_code == 422 and 'role="alert"' in antwort.text


def _einer(c, nr=1):
    with c.app.state.db.lesen() as con:
        return finanzen.posten_holen(con, nr)


def test_vertrag_aendern_behaelt_den_zahltag(f):
    """Angezeigt wird die nächste Zahlung. Speichern ohne Änderung darf den 31. nicht verlieren."""
    with f.app.state.db.schreiben() as con:
        alt = posten(naechste=date(2020, 1, 31), stand=date(2020, 1, 1))
        finanzen.posten_speichern(con, alt)
    seite = f.get("/finanzen/vertraege/1").text
    naechste = re.search(r'name="naechste" type="date" value="([\d-]+)"', seite)[1]
    assert naechste >= heute().isoformat()
    daten = vertrag(rhythmus="monatlich", naechste=naechste, betrag="7")
    assert f.post("/finanzen/vertraege/1", data=daten).status_code == 303
    assert _einer(f).naechste == date(2020, 1, 31) and _einer(f).betrag == 7_00
    f.post("/finanzen/vertraege/1", data=daten | {"naechste": "2030-05-05"})
    assert _einer(f).naechste == date(2030, 5, 5) and _einer(f).stand == heute()


def test_vertrag_entscheiden(f):
    ende = heute() + timedelta(days=60)
    daten = vertrag(ende=ende.isoformat(), frist="1m")
    f.post("/finanzen/vertraege/neu", data=daten)
    assert "Behalten" in f.get("/finanzen/vertraege/1").text
    assert "Hausrat" in f.get("/teile/anstehend").text
    f.post("/finanzen/vertraege/1/behalten")
    assert "Hausrat" not in f.get("/teile/anstehend").text
    f.post("/finanzen/vertraege/1/gekuendigt")
    assert _einer(f).gekuendigt and _einer(f).schluss == ende
    f.post("/finanzen/vertraege/1", data=daten)
    assert _einer(f).gekuendigt, "Bearbeiten nimmt die Kündigung nicht zurück"
    f.post("/finanzen/vertraege/1/weiter")
    assert not _einer(f).gekuendigt
    assert f.post("/finanzen/vertraege/1/quatsch").status_code == 404
    f.post("/finanzen/vertraege/1/entfernen")
    assert _einer(f) is None


def test_ausgabe_mit_einem_tipp(f):
    f.post("/finanzen/budget/festlegen", data={"lebensmittel": "100"})
    f.post("/finanzen/budget/ausgabe", data={"betrag": "30", "gruppe": "lebensmittel"})
    seite = f.get("/finanzen/budget").text
    assert "30,00\u00a0€ bei Lebensmittel eingetragen. Noch 70,00\u00a0€ übrig." in seite
    f.post("/finanzen/budget/ausgabe", data={"betrag": "80", "gruppe": "lebensmittel"})
    assert "um 10,00\u00a0€ überschritten" in f.get("/finanzen/budget").text
    f.post("/finanzen/budget/ausgabe/1/entfernen")
    assert "30,00\u00a0€" not in f.get("/finanzen/budget").text.split("Eingetragen")[1]


def test_ueberzogenes_budget_verringert_das_verfuegbare(f):
    f.post("/finanzen/budget/festlegen", data={"freizeit": "100"})
    f.post("/finanzen/budget/ausgabe", data={"betrag": "150", "gruppe": "freizeit"})
    f.post("/finanzen/budget/ausgabe", data={"betrag": "20", "gruppe": "sonstiges"})
    f.post("/finanzen/vertraege/neu", data=vertrag(art="einnahme", rhythmus="monatlich"))
    assert "−170,00\u00a0€" in f.get("/finanzen").text


def test_sparziel_einzahlen(f):
    f.post("/finanzen/ziele/neu", data={"name": "Rad", "betrag": "500"})
    f.post("/finanzen/ziele/1/einzahlen", data={"betrag": "120"})
    f.post("/finanzen/ziele/1/einzahlen", data={"betrag": "-20"})
    assert "100,00\u00a0€ von 500,00\u00a0€" in f.get("/finanzen/ziele").text
    zu_viel = f.post("/finanzen/ziele/1/einzahlen", data={"betrag": "-101"})
    assert zu_viel.status_code == 422 and 'value="-101"' in zu_viel.text
    f.post("/finanzen/ziele/1/entfernen")
    assert "Rad" not in f.get("/finanzen/ziele").text.split("</nav>")[-1].split("</div>", 1)[1]


def test_sondertilgung_ausrechnen(f):
    fuellen(f)
    seite = f.post("/finanzen/kredit/1/sonder", data={"betrag": "5000", "wann": "einmal"})
    assert seite.status_code == 200 and "Ihr spart" in seite.text and "linie-2" in seite.text
    seite = f.post("/finanzen/kredit/1/sonder", data={"betrag": "5000", "wann": "jaehrlich"})
    assert "in einem Jahr" in seite.text
    alles = f.post("/finanzen/kredit/1/sonder", data={"betrag": "999999"})
    assert "sofort abbezahlt" in alles.text
    assert f.post("/finanzen/kredit/1/sonder", data={"betrag": "x"}).status_code == 422


def test_kredit_mit_zu_kleiner_rate(f):
    kredit = {"name": "Alt", "rest": "100000", "stand": heute().isoformat(), "zins": "6"}
    f.post("/finanzen/kredit/neu", data=kredit | {"rate": "100"})
    seite = f.get("/finanzen/kredit").text
    assert "deckt nicht einmal die Zinsen" in seite
    seite = f.post("/finanzen/kredit/1/sonder", data={"betrag": "10", "wann": "einmal"})
    assert "geht der Kredit nicht auf" in seite.text
    assert f.get("/finanzen").status_code == 200


def test_vermoegen_minus_schulden(f):
    fuellen(f)
    f.post("/finanzen/vermoegen/konto", data={"name": "Haus", "betrag": "150.000"})
    assert "49.979,50\u00a0€" in f.get("/finanzen/vermoegen").text
    with f.app.state.db.lesen() as con:
        assert [w for _, w in finanzen.verlauf(con)] == [100_00, 149_979_50]
    f.post("/finanzen/vermoegen/konto/2/entfernen")
    with f.app.state.db.lesen() as con:
        assert [w for _, w in finanzen.verlauf(con)] == [100_00, -20_50]


# --- Vor dem zweiten Schloss: keine Beträge ------------------------------------------------------


def test_startseite_und_suche_ohne_betraege(f):
    fuellen(f)
    with f.app.state.db.lesen() as con:
        punkte = anstehend.alle(con, heute(), ["finanzen"])
        spaeter = anstehend.alle(con, geld.plus_monate(heute(), 3), ["finanzen"])
        treffer = [
            t for wort in ("haus", "urlaub", "giro", "muster") for t in finanzen.suchen(con, wort)
        ]
    assert [p.titel for p in punkte] == [
        "Hausrat: Kündigen oder behalten?",
        "Hauskredit: Zinsbindung endet",
    ]
    assert "Kontostände aktualisieren" in [p.titel for p in spaeter]
    assert {t.titel for t in treffer} == {"Hausrat", "Hauskredit", "Urlaub", "Giro"}
    for text in (*map(str, punkte), *map(str, spaeter), *map(str, treffer)):
        assert "€" not in text and "123" not in text
    assert "€" not in f.get("/teile/anstehend").text
    assert suche.QUELLEN["finanzen"] is finanzen.suchen


def test_anschluss_geregelt(f):
    fuellen(f)
    f.post("/finanzen/kredit/1/geregelt")
    assert "Zinsbindung" not in f.get("/teile/anstehend").text


# --- Zweites Schloss -----------------------------------------------------------------------------


@pytest.fixture
def pause(f, monkeypatch):
    """Lässt die Zeit verstreichen."""

    def warten(sekunden=schutz.PAUSE_S):
        jetzt = time.time()
        monkeypatch.setattr(schutz.time, "time", lambda: jetzt + sekunden)

    return warten


def test_nach_der_pause_wird_gefragt(f, pause):
    fuellen(f)
    pause()
    for seite in SEITEN:
        antwort = f.get(f"/finanzen{seite}")
        assert antwort.status_code == 303, seite
        assert antwort.headers["location"] == f"/finanzen/entsperren?weiter=/finanzen{seite}"
    teil = f.get("/finanzen", headers={"hx-request": "true"})
    assert teil.status_code == 401 and teil.headers["hx-redirect"] == "/finanzen"
    assert f.get("/").status_code == 200, "der Rest bleibt offen"


def test_nachfrage_abschalten_und_wieder_an(f, pause):
    ziel = "/einstellungen/finanzen-nachfrage"
    falsch = f.post(ziel, data={"passwort": "falsch"})
    assert falsch.status_code == 422 and "Das Passwort ist falsch." in falsch.text
    assert f.post(ziel, data={"passwort": PASSWORT}).status_code == 303
    pause()
    for seite in SEITEN:
        antwort = f.get(f"/finanzen{seite}")
        assert antwort.status_code == 200, seite
        assert "/finanzen/sperren" not in antwort.text
    assert f.post(ziel, data={"an": "true"}).status_code == 303
    pause()
    assert f.get("/finanzen").status_code == 303


def test_ausgabe_von_der_startseite(f):
    f.post("/finanzen/budget/festlegen", data={"lebensmittel": "400"})
    assert "Ausgabe eintragen" not in f.get("/").text  # mit Passwortabfrage bleibt es verborgen
    f.post("/einstellungen/finanzen-nachfrage", data={"passwort": PASSWORT})
    assert "400\u00a0€ übrig von 400\u00a0€" in f.get("/").text
    daten = {"betrag": "50", "gruppe": "lebensmittel", "von": "start"}
    antwort = f.post("/finanzen/budget/ausgabe", data=daten)
    assert antwort.status_code == 303 and antwort.headers["location"] == "/"
    seite = f.get("/").text
    assert "350\u00a0€ übrig von 400\u00a0€" in seite and "bei Lebensmittel eingetragen" in seite


def test_startseite_ohne_budget_bleibt_schlank(f):
    f.post("/einstellungen/finanzen-nachfrage", data={"passwort": PASSWORT})
    assert "Ausgabe eintragen" not in f.get("/").text


def test_aktivitaet_verlaengert(f, monkeypatch):
    start = time.time()
    for minuten in (10, 20, 30):
        monkeypatch.setattr(schutz.time, "time", lambda m=minuten: start + m * 60)
        assert f.get("/finanzen").status_code == 200
    monkeypatch.setattr(schutz.time, "time", lambda: start + 46 * 60)
    assert f.get("/finanzen").status_code == 303


def test_entsperren_fuehrt_zurueck(f, pause):
    pause()
    ziel = f.get("/finanzen/budget?monat=2026-05").headers["location"]
    seite = f.get(ziel)
    assert seite.status_code == 200 and 'value="/finanzen/budget?monat=2026-05"' in seite.text
    assert seite.headers["cache-control"] == "no-store"
    daten = {"weiter": "/finanzen/budget?monat=2026-05", "finanz_passwort": "falsch"}
    falsch = f.post("/finanzen/entsperren", data=daten)
    assert falsch.status_code == 422 and "falsch" in falsch.text
    assert f.get("/finanzen").status_code == 303
    richtig = f.post("/finanzen/entsperren", data=daten | {"finanz_passwort": PASSWORT})
    assert richtig.headers["location"] == daten["weiter"]
    assert f.get("/finanzen").status_code == 200


@pytest.mark.parametrize("weiter", ["https://x.example", "//x.example", "/einstellungen", ""])
def test_entsperren_fuehrt_nie_woanders_hin(f, pause, weiter):
    pause()
    daten = {"weiter": weiter, "finanz_passwort": PASSWORT}
    assert f.post("/finanzen/entsperren", data=daten).headers["location"] == "/finanzen"


def test_formular_geht_nicht_verloren(f, pause):
    pause()
    daten = {"betrag": "12,50", "gruppe": "freizeit", "notiz": 'Kino "Rex"'}
    antwort = f.post("/finanzen/budget/ausgabe", data=daten)
    assert antwort.status_code == 403 and "noch da" in antwort.text
    assert 'action="/finanzen/budget/ausgabe"' in antwort.text
    assert 'name="notiz" value="Kino &#34;Rex&#34;"' in antwort.text
    falsch = f.post("/finanzen/budget/ausgabe", data=daten | {"finanz_passwort": "falsch"})
    assert falsch.status_code == 422 and 'value="12,50"' in falsch.text
    assert "falsch" not in falsch.text.split("<form")[1]
    with f.app.state.db.lesen() as con:
        assert finanzen.ausgaben(con, heute()) == []
    richtig = f.post("/finanzen/budget/ausgabe", data=daten | {"finanz_passwort": PASSWORT})
    assert richtig.status_code == 303
    with f.app.state.db.lesen() as con:
        assert [a["betrag"] for a in finanzen.ausgaben(con, heute())] == [12_50]


def test_datei_muss_neu_gewaehlt_werden(f, pause):
    pause()
    antwort = f.post("/finanzen/import", files={"datei": ("a.csv", b"Datum;Betrag")})
    assert antwort.status_code == 403 and "noch einmal aus" in antwort.text
    assert 'value="/finanzen/import"' in antwort.text


def test_bremse_gilt_auch_hier(f, pause):
    pause()
    for _ in range(5):
        f.post("/finanzen/entsperren", data={"finanz_passwort": "falsch"})
    gesperrt = f.post("/finanzen/entsperren", data={"finanz_passwort": PASSWORT})
    assert "Zu viele Fehlversuche" in gesperrt.text
    r = f.post("/finanzen/budget/ausgabe", data={"betrag": "1", "finanz_passwort": PASSWORT})
    assert "Zu viele Fehlversuche" in r.text
    assert f.get("/finanzen").status_code == 303


def test_von_hand_sperren(f):
    assert f.post("/finanzen/sperren").headers["location"] == "/"
    assert f.get("/finanzen").status_code == 303
    f.post("/login", data={"name": "Alex", "passwort": PASSWORT})
    assert f.get("/finanzen").status_code == 200


def test_fremde_herkunft(f):
    kopf = {"origin": "https://fremd.example"}
    assert f.post("/finanzen/entsperren", headers=kopf).status_code == 403
    assert f.post("/finanzen/budget/ausgabe", headers=kopf).status_code == 403


# --- Kontoauszug und Export über die Seite -------------------------------------------------------


def _auszug():
    zeilen = [["Buchungstag", "Name Zahlungsbeteiligter", "Betrag"]]
    for i in range(6, 0, -1):
        tag = geld.plus_monate(heute(), -i)
        zeilen.append([f"{tag:%d.%m.%Y}", "Stadtwerke", "-80,00"])
        zeilen.append([f"{tag:%d.%m.%Y}", "Arbeitgeber", "2.000,00"])
        zeilen.append([f"{tag:%d.%m.%Y}", "Geheimer Laden", f"-{i * i * 7},11"])
    return _umsaetze([], zeilen).encode()


def test_auszug_uebernehmen(f):
    antwort = f.post("/finanzen/import", files={"datei": ("a.csv", _auszug())})
    assert antwort.status_code == 200
    assert "Stadtwerke" in antwort.text and "Arbeitgeber" in antwort.text
    assert "Geheimer Laden" not in antwort.text
    felder = dict(re.findall(r'<input[^>]* name="([\w-]+)"[^>]* value="([^"]*)"', antwort.text))
    for i in (0, 1):
        felder[f"rhythmus-{i}"] = "monatlich"
    felder["gruppe-1"] = "wohnen"
    del felder["an-0"]
    falsch = f.post("/finanzen/import/uebernehmen", data=felder | {"betrag-1": "x"})
    assert falsch.status_code == 422 and "Stadtwerke: Betrag" in falsch.text
    assert f.post("/finanzen/import/uebernehmen", data=felder).status_code == 303
    with f.app.state.db.lesen() as con:
        assert [(p.name, p.betrag, p.gruppe) for p in finanzen.posten(con)] == [
            ("Stadtwerke", 80_00, "wohnen")
        ]
        assert not finanzen.ausgaben(con, heute())
    nochmal = f.post("/finanzen/import", files={"datei": ("a.csv", _auszug())})
    assert "gibt es schon" in nochmal.text
    assert f.post("/finanzen/import/uebernehmen", data={}).status_code == 303
    ohne = {k: w for k, w in felder.items() if k != "an-1"}
    assert f.post("/finanzen/import/uebernehmen", data=ohne).status_code == 422


def test_auszug_unlesbar(f):
    assert f.post("/finanzen/import").status_code == 422
    antwort = f.post("/finanzen/import", files={"datei": ("a.pdf", b"%PDF")})
    assert antwort.status_code == 422 and "CSV" in antwort.text


def test_export(f):
    fuellen(f)
    boese = {"betrag": "5", "gruppe": "freizeit", "notiz": "=1+1"}
    f.post("/finanzen/budget/ausgabe", data=boese)
    antwort = f.get("/finanzen/export/ausgaben.csv")
    assert "attachment" in antwort.headers["content-disposition"]
    text = antwort.content.decode("utf-8-sig")
    assert "Lebensmittel;54,32;" in text and "'=1+1" in text
    text = f.get("/finanzen/export/vertraege.csv").content.decode("utf-8-sig")
    assert "Ausgabe;Hausrat;123,45;jährlich;" in text and "1 Monat" in text
    assert "Giro;-20,50" in f.get("/finanzen/export/konten.csv").content.decode("utf-8-sig")


# --- Gegenrechnung -------------------------------------------------------------------------------


def test_tilgungsplan_gegen_die_formel():
    """Restschuld nach n Raten: K·qⁿ - R·(qⁿ-1)/(q-1), auf Rundung genau."""
    k = r.Kredit("Haus", 250_000_00, date(2027, 1, 31), 3450, 1200_00)
    plan, q = r.tilgungsplan(k), 1 + 0.0345 / 12
    for n in (1, 12, 120, 240):
        rest = k.rest * q**n - k.rate * (q**n - 1) / (q - 1)
        assert abs(plan.raten[n - 1].rest - rest) < n
    assert sum(x.tilgung + x.sonder for x in plan.raten) == k.rest and plan.raten[-1].rest == 0
    # Vom 31. aus: letzter Tag im Februar, auch im Schaltjahr, danach wieder der 31.
    assert [x.tag for x in plan.raten[:3]] == [
        date(2027, 2, 28),
        date(2027, 3, 31),
        date(2027, 4, 30),
    ]
    assert plan.raten[12].tag == date(2028, 2, 29)


@pytest.mark.parametrize("rhythmus", ["monatlich", "quartal", "halbjahr", "jahr"])
@pytest.mark.parametrize("erster", [date(2027, 8, 31), date(2028, 2, 29), date(2027, 12, 1)])
def test_monate_zaehlen_jede_zahlung_genau_einmal(rhythmus, erster):
    p = posten(naechste=erster, rhythmus=rhythmus, stand=None)
    monat, einzeln = geld.monatsanfang(erster), []
    for i in range(60):
        von = geld.monatsanfang(monat, i)
        einzeln += r.zahlungen(p, von, geld.monatsende(von))
    schritt = r.RHYTHMEN[rhythmus][1]
    assert einzeln == [geld.plus_monate(erster, n * schritt) for n in range(60 // schritt)]


def test_ruecklage_reicht_an_jedem_tag():
    """Nachgespielt: Wer so beginnt und monatlich so viel zurücklegt, ist nie im Minus."""
    alle = [
        posten("Steuer", 317_01, date(2027, 5, 15), rhythmus="quartal"),
        posten("Kfz", 641_37, date(2028, 1, 1), rhythmus="jahr"),
        posten("Beitrag", 99_99, date(2027, 3, 31), rhythmus="halbjahr"),
    ]
    monate = r.vorschau(alle, [], 0, TAG)
    lage = r.ruecklage(alle, [], monate, TAG)
    assert lage.monatlich * 12 >= 4 * 317_01 + 641_37 + 2 * 99_99
    stand, tief = lage.jetzt, []
    for m in monate:
        stand += lage.monatlich - sum(z.betrag for z in m.besonders if z.tag >= TAG)
        tief.append(stand)
    assert min(tief) >= 0 and (min(tief) == 0 or lage.jetzt == 0)


def test_kontoauszug_abbuchung_nach_dem_wochenende():
    """Fällig am 30., im Mai und August bucht die Bank erst am nächsten Monatsersten."""
    kopf = "Buchungstag;Betrag;Name\n"
    tage = ("30.03.2026", "30.04.2026", "01.06.2026", "30.06.2026", "30.07.2026", "31.08.2026")
    daten = kopf + "".join(f"{t};-50,00;Stadtwerke\n" for t in tage)
    (v,) = u.vorschlaege(u.lesen(daten.encode()), date(2026, 9, 5))
    assert v.naechste == date(2026, 9, 30)
    kurz = kopf + "".join(f"{t};-50,00;Stadtwerke\n" for t in tage[:3])
    (v,) = u.vorschlaege(u.lesen(kurz.encode()), date(2026, 6, 5))
    assert v.naechste == date(2026, 6, 30)


def test_endlose_zahl_ist_kein_betrag():
    assert geld.cent("9" * 5000) is None


def test_gruppensumme_wie_in_der_uebersicht(f):
    """606,40 im Jahr sind 50,5333 im Monat, zurückgelegt werden überall 50,54."""
    daten = {"art": "ausgabe", "name": "Hausrat", "betrag": "606,40", "rhythmus": "jahr"}
    daten |= {"naechste": plus_monate(heute(), 3).isoformat(), "gruppe": "versicherung"}
    f.post("/finanzen/vertraege/neu", data=daten | {"verlaengerung": "12"})
    for seite in ("/finanzen", "/finanzen/vertraege"):
        text = f.get(seite).text
        assert "50,54" in text and "50,53" not in text, seite


def test_abgelaufenes_ziel_zaehlt_nicht_mit(f):
    gestern = (heute() - timedelta(days=1)).isoformat()
    bald = plus_monate(heute(), 10).isoformat()
    lohn = {"art": "einnahme", "name": "Gehalt", "betrag": "1000", "rhythmus": "monatlich"}
    lohn |= {"naechste": plus_monate(heute(), 1).isoformat(), "verlaengerung": "12"}
    f.post("/finanzen/vertraege/neu", data=lohn)
    f.post("/finanzen/ziele/neu", data={"name": "Rad", "betrag": "9000", "bis": gestern})
    seite = f.get("/finanzen/ziele").text
    assert "Termin neu setzen" in seite and "Es reicht" not in seite
    f.post("/finanzen/ziele/neu", data={"name": "Reise", "betrag": "500", "bis": bald})
    seite = f.get("/finanzen/ziele").text
    assert "Es reicht für die übrigen Ziele" in seite and "vorbei ist: Rad" in seite
