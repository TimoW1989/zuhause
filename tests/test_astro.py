"""Astro: Rechnung, Seite, Einstellungen und die Nachricht aufs Handy."""

import json
import re
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise

import httpx
import pytest

from app import astro, aufnahmen, einstellungen, himmel, melder
from app.astro import Ort, Wetter
from app.config import TZ
from app.objekte import OBJEKTE
from tests.attrappen import ALBUM, ASTROBILDER, FOTO, HA, IMMICH, TOKEN

ORT = Ort(50.0, 10.0)
KLAR = Wetter(0, 60, 5, 0)
TAG = date(2026, 12, 29)
NACHMITTAG = datetime(2026, 12, 29, 15, tzinfo=UTC)


def _wetter(w=KLAR, ab=datetime(2026, 12, 28, tzinfo=UTC), stunden=240, **je_stunde):
    out = {ab + timedelta(hours=i): w for i in range(stunden)}
    return {t: je_stunde.get(f"h{t.hour}", x) for t, x in out.items()}


def _objekt(kennung):
    return next(o for o in OBJEKTE if o.kennung == kennung)


# --- Rechnung ----------------------------------------------------------------------------------


def test_dunkelheit():
    ab, bis, ganz = astro.dunkelheit(ORT, TAG)
    assert ganz and ab.astimezone(TZ).hour == 18 and bis.astimezone(TZ).hour == 6
    # im Sommer reicht es nur für die Dämmerung, im hohen Norden nicht einmal dafür
    ab, bis, ganz = astro.dunkelheit(Ort(53.0, 10.0), date(2026, 6, 21))
    assert not ganz and timedelta(hours=1) < bis - ab < timedelta(hours=6)
    ab, bis, ganz = astro.dunkelheit(Ort(66.0, 20.0), date(2026, 6, 21))
    assert not ganz and bis - ab == timedelta(hours=2)


def test_mond():
    # Vollmond am 24. Dezember 2026, Neumond am 7. Januar 2027
    voll = astro.bewerten(ORT, date(2026, 12, 24), {}, NACHMITTAG).mond
    assert voll.anteil >= 98 and voll.scheint
    neu = astro.bewerten(ORT, date(2027, 1, 7), {}, NACHMITTAG).mond
    assert neu.anteil <= 2 and not neu.scheint


def test_objekt_steht_richtig():
    """Im Süden ist die Höhe 90° minus Breite plus Deklination."""
    m42 = _objekt("M42")
    zeiten = [NACHMITTAG + timedelta(minutes=5 * i) for i in range(180)]
    hoehe, azimut = max(astro.stand(m42, ORT, t) for t in zeiten)
    assert hoehe == pytest.approx(90 - 50 + m42.dek, abs=0.1)
    assert astro.himmelsrichtung(azimut) == "Süden"
    vorher, _ = zeiten[0], None
    assert astro.himmelsrichtung(astro.stand(m42, ORT, vorher)[1]) in ("Osten", "Nordosten")


def test_objektliste():
    assert len({o.kennung for o in OBJEKTE}) == len(OBJEKTE)
    for o in OBJEKTE:
        assert 0 <= o.ra < 360 and -30 < o.dek < 90 and o.gross >= o.klein > 0 and 1 <= o.reiz <= 5


@pytest.mark.parametrize(
    ("w", "licht", "erwartet"),
    [
        (KLAR, 0, 100),
        (Wetter(0, 60, 5, 0.1), 0, 0),
        (Wetter(100, 60, 5, 0), 0, 0),
        (Wetter(40, 60, 5, 0), 0, 60),
        (KLAR, 1, 70),
        (Wetter(0, 100, 60, 0), 0, 60),
    ],
)
def test_punkte(w, licht, erwartet):
    assert astro.punkte(w, licht) == pytest.approx(erwartet, abs=1)


def test_fenster_ist_die_beste_zusammenhaengende_zeit():
    zu = Wetter(100, 60, 5, 0)
    # klar nur von 20 bis 23 Uhr UTC, dazu eine einzelne Stunde um 3 Uhr
    klar = {f"h{h}": KLAR for h in (20, 21, 22, 3)}
    n = astro.bewerten(ORT, TAG, _wetter(zu, **klar), NACHMITTAG)
    assert [t.hour for t in n.fenster] == [20, 23]
    assert n.urteil == "gut"
    # Vergangene Stunden zählen nicht mehr
    spaet = astro.bewerten(ORT, TAG, _wetter(zu, **klar), datetime(2026, 12, 29, 23, tzinfo=UTC))
    assert spaet.fenster is None and spaet.urteil == "schlecht"


def test_ohne_vorhersage_kein_urteil():
    n = astro.bewerten(ORT, TAG, {}, NACHMITTAG)
    assert n.punkte is None and n.urteil == "unbekannt"


def test_nach_mitternacht_gilt_noch_die_laufende_nacht():
    def erste(t):
        return astro.naechste(ORT, _wetter(), t)[0].tag

    assert erste(datetime(2026, 12, 30, 1, tzinfo=UTC)) == TAG
    assert erste(datetime(2026, 12, 30, 9, tzinfo=UTC)) == TAG + timedelta(days=1)


def test_vorschlaege():
    n = astro.bewerten(ORT, date(2027, 1, 7), _wetter(stunden=400), NACHMITTAG)
    liste = astro.vorschlaege(n, ORT, 1.29, 0.73)
    assert len(liste) == astro.ANZAHL
    assert len({v.objekt.art for v in liste}) >= 2
    assert all(astro.TIEFSTENS <= v.hoehe <= astro.HOEHE_BIS and v.von < v.bis for v in liste)


def test_passt_ins_bild():
    s50 = (1.29, 0.73)
    texte = [astro.passt(_objekt(k), *s50)[0] for k in ("M31", "M42", "M27", "M57")]
    assert texte == ["nur als Mosaik", "füllt das Bild", "passt gut", "klein"]


def _nacht(*punkte):
    """Eine Nacht, deren erste Stunden so klar sind wie angegeben; mondlos am 7. Januar."""
    tag = date(2027, 1, 7)
    ab = astro.dunkelheit(ORT, tag)[0].replace(minute=0, second=0)
    w = {ab + timedelta(hours=i): Wetter(100 - p, 60, 5, 0) for i, p in enumerate(punkte)}
    return astro.bewerten(ORT, tag, w, NACHMITTAG)


def test_punkte_und_uhrzeit_meinen_dieselbe_zeit():
    n = _nacht(0, 52, 52, 52, 52, 52, 52, 20, 95, 95, 95)
    gut = [i for i, s in enumerate(n.stunden) if n.in_bester_zeit(s)]
    assert gut[-3:] == [len(n.stunden) - 3 + i for i in range(3)] and len(gut) == 3
    assert n.punkte == 95


def test_fenster_liegt_im_dunkeln():
    n = astro.bewerten(ORT, TAG, _wetter(), NACHMITTAG)
    assert n.fenster[0] >= n.dunkel_ab and n.fenster[1] <= n.dunkel_bis
    assert all(n.in_bester_zeit(s) for s in n.stunden)
    assert min(v.von for v in astro.vorschlaege(n, ORT, 1.29, 0.73)) >= n.dunkel_ab


def test_vergangenes_wird_auch_ohne_wetter_nicht_vorgeschlagen():
    jetzt = datetime(2026, 12, 30, 1, 10, tzinfo=UTC)
    for wetter in ({}, _wetter()):
        n = astro.bewerten(ORT, TAG, wetter, jetzt)
        assert all(v.von >= jetzt for v in astro.vorschlaege(n, ORT, 1.29, 0.73))


def test_tiefe_sommerziele_kommen_vor():
    m8 = _objekt("M8")
    assert astro.TIEFSTENS <= astro.mindesthoehe(m8, ORT) < astro.HOEHE_AB
    ab = datetime(2026, 7, 14, 21, 30, tzinfo=UTC)
    v, _ = astro.sichtbar(m8, [ab + timedelta(minutes=30 * i) for i in range(5)], ORT, 1.29, 0.73)
    assert v.tief and v.hoehe < 20
    assert astro.mindesthoehe(_objekt("M42"), ORT) == astro.HOEHE_AB


def test_im_zenit_reisst_die_zeit_ab():
    m51 = _objekt("M51")
    zeiten = [datetime(2026, 4, 14, 20, tzinfo=UTC) + timedelta(minutes=30 * i) for i in range(16)]
    _, oben = astro.sichtbar(m51, zeiten, ORT, 1.29, 0.73)
    assert len(oben) < len(zeiten)
    assert all(astro.stand(m51, ORT, t)[0] <= astro.HOEHE_BIS for t in oben)
    assert all(b - a == timedelta(minutes=30) for a, b in pairwise(oben))


def test_aufgenommenes_rueckt_nach_hinten():
    n = astro.bewerten(ORT, date(2027, 1, 7), _wetter(stunden=400), NACHMITTAG)
    erstes = astro.vorschlaege(n, ORT, 1.29, 0.73)[0].objekt.kennung
    danach = astro.vorschlaege(n, ORT, 1.29, 0.73, frozenset({erstes}))
    assert danach[0].objekt.kennung != erstes


@pytest.mark.parametrize(
    ("kennung", "monate"), [("M42", (12, 2)), ("M31", (10, 12)), ("M81", None), ("M8", (6, 8))]
)
def test_beste_monate(kennung, monate):
    assert astro.beste_monate(_objekt(kennung), ORT) == monate


def test_freie_sicht():
    haus = replace(ORT, horizont=(0, 0, 0, 40, 60, 40, 0, 0))  # Haus im Süden
    assert haus.verdeckt_bis(180) == 60 and haus.verdeckt_bis(157.5) == 50
    assert haus.verdeckt_bis(337.5) == haus.verdeckt_bis(359) == ORT.verdeckt_bis(180) == 0
    nacht = _nacht(*[100] * 13)
    m42, m81 = _objekt("M42"), _objekt("M81")
    assert astro.heute_nacht(m42, nacht, ORT, 2.9, 1.6)
    assert astro.heute_nacht(m42, nacht, haus, 2.9, 1.6) is None
    assert astro.heute_nacht(m81, nacht, haus, 2.9, 1.6)
    for ort in (ORT, haus):
        for v in (*astro.plan(nacht, ort, 2.9, 1.6), *astro.vorschlaege(nacht, ort, 2.9, 1.6)):
            t = v.von
            while t <= v.bis:
                hoehe, azimut = astro.stand(v.objekt, ort, t)
                assert hoehe >= max(astro.TIEFSTENS, ort.verdeckt_bis(azimut))
                t = min(v.bis, t + timedelta(minutes=30)) if t < v.bis else t + timedelta(hours=1)


def test_zeitplan():
    nacht = _nacht(*[100] * 13)
    plan = astro.plan(nacht, ORT, 2.93, 1.65)
    assert 2 <= len(plan) <= 3 and len({v.objekt for v in plan}) == len(plan)
    assert plan[0].von >= nacht.fenster[0] and plan[-1].bis <= nacht.fenster[1]
    assert all(v.bis - v.von >= astro.JE_ZIEL for v in plan)
    assert all(a.bis <= b.von for a, b in pairwise(plan))
    # Orion geht vor dem Morgen unter und kann nicht am Ende stehen
    assert plan[-1].objekt.kennung != "M42"
    assert astro.plan(_nacht(100, 100, 0, 0), ORT, 2.93, 1.65) == [], "zu kurz"
    assert astro.plan(_nacht(*[0] * 13), ORT, 2.93, 1.65) == [], "zu schlecht"


def test_schleierwolken_zaehlen_milder():
    schleier = Wetter(100, 60, 5, 0, tief=0, mittel=0, hoch=100)
    dicht = Wetter(100, 60, 5, 0, tief=100, mittel=0, hoch=0)
    assert astro.punkte(schleier, 0) == 30 and schleier.nur_schleier
    assert astro.punkte(dicht, 0) == 0 and not dicht.nur_schleier
    # Schichten machen es nie schlechter als die gemeldete Bedeckung
    assert Wetter(40, 60, 5, 0, tief=40, mittel=40, hoch=40).bedeckung == 40
    assert Wetter(40, 60, 5, 0, tief=40).bedeckung == 40, "unvollständig"


def test_tau():
    def tau(luft, taupunkt, wind=5):
        return Wetter(0, 90, wind, 0, luft=luft, taupunkt=taupunkt).tau

    assert tau(5, 4.5) == 1 and tau(5, 0) == 0
    assert 0 < tau(5, 4.5, wind=20) < 0.5, "Wind hält trocken"
    assert Wetter(0, 100, 5, 0).tau == 1 and Wetter(0, 80, 5, 0).tau == 0


def _anlaesse(jahr, monat, tag, lang=2.93):
    return himmel.anlaesse(ORT, datetime(jahr, monat, tag, 12, tzinfo=UTC), lang)


def test_finsternisse():
    (sonne,) = [x for x in _anlaesse(2027, 7, 1) if x.titel == "Sonnenfinsternis"]
    assert sonne.abend == date(2027, 8, 2) and "bis zu 44" in sonne.text
    assert "Sonnenfilter" in sonne.text and "Von 10:09 bis 12:12" in sonne.text
    total = [x for x in _anlaesse(2028, 12, 1) if x.titel == "Totale Mondfinsternis"]
    assert [x.abend for x in total] == [date(2028, 12, 31), date(2029, 6, 25)]
    assert "ganz im Schatten von" in total[0].text
    # Hinter dem Haus ist auch eine Finsternis nicht zu sehen
    zu = replace(ORT, horizont=(90,) * 8)
    assert not list(
        himmel.sonnenfinsternisse(
            zu, datetime(2027, 7, 1, tzinfo=UTC), datetime(2027, 9, 1, tzinfo=UTC)
        )
    )


def test_begegnungen_und_sternschnuppen():
    alle = _anlaesse(2026, 12, 31)
    assert [x.beginn for x in alle] == sorted(x.beginn for x in alle)
    je = {x.titel: x for x in alle}
    assert je["Sternschnuppen: Quadrantiden"].abend == date(2027, 1, 3)
    jupiter = je["Mond bei Jupiter"]
    assert jupiter.abend == date(2027, 1, 23) and "zusammen ins Bild" in jupiter.text
    eng = {x.titel: x for x in _anlaesse(2026, 12, 31, lang=1.0)}
    assert "zusammen ins Bild" not in eng["Mond bei Jupiter"].text


def test_mond_als_ziel():
    def ziel(tag, ort=ORT):
        n = astro.bewerten(ort, tag, _wetter(stunden=900), NACHMITTAG)
        return astro.mond_als_ziel(n, ort)

    voll = ziel(date(2027, 1, 22))
    assert voll and voll.hoehe > 50 and voll.von < voll.bis
    assert ziel(date(2027, 1, 7)) is None, "Neumond"
    assert ziel(date(2027, 1, 22), replace(ORT, horizont=(90,) * 8)) is None


@pytest.mark.parametrize(
    ("datei", "kennung"),
    [
        ("stacked_M 42_15s.jpg", "M42"),
        ("M31.jpg", "M31"),
        ("ngc7000-60s.png", "NGC 7000"),
        ("Plejaden_final.jpg", "M45"),
        ("IMG_0042.jpg", None),
        ("M311.jpg", None),
        ("M31 und M33.jpg", None),
    ],
)
def test_objekt_aus_dem_dateinamen(datei, kennung):
    o = aufnahmen.erraten(datei)
    assert (o and o.kennung) == kennung


# --- Seite und Einstellungen -------------------------------------------------------------------

DATEN = {"breite": "50,1", "laenge": "10", "teleskop": "seestar-s50", "ab": "70"}


def _einschalten(c, **daten):
    c.post("/einstellungen/bereiche", data={"bereich": ["astro"]})
    if daten:
        assert c.post("/einstellungen/astro", data=daten).status_code == 303


def _ha(c):
    c.post("/einstellungen/verbindungen/homeassistant", data={"adresse": HA, "schluessel": TOKEN})


def test_ausgeschaltet_gibt_es_die_seite_nicht(c):
    assert c.get("/astro").status_code == 404
    assert c.get("/teile/astro").status_code == 404
    assert 'href="/astro"' not in c.get("/").text


def test_ohne_standort_kommt_ein_hinweis(c, attrappen):
    _einschalten(c)
    assert "fehlt noch der Standort" in c.get("/astro").text
    assert c.get("/teile/astro").text == ""
    assert "Standort für Astro" in c.get("/").text
    assert not attrappen.aufrufe


def test_seite_und_kachel(c, attrappen):
    _einschalten(c, **DATEN)
    seite = c.get("/astro").text
    assert "Punkte je Stunde" in seite and "Seestar S50" in seite
    assert "Die nächsten Nächte" in seite and "Open-Meteo.com" in seite
    kachel = c.get("/teile/astro").text
    assert (
        "von 100" in kachel
        and "Tipp: <a" in kachel
        and re.search(r"Wetter von \d\d:\d\d Uhr", kachel)
    )
    assert 'href="/astro"' in c.get("/").text
    # einmal gefragt, und nur mit gerundetem Standort
    assert len(attrappen.aufrufe) == 1
    frage = attrappen.aufrufe[0].url.params
    assert (frage["latitude"], frage["longitude"]) == ("50.1", "10.0")
    assert "authorization" not in attrappen.aufrufe[0].headers


def test_schlechte_nacht_zeigt_zuerst_die_naechste_gute(c, monkeypatch):
    _einschalten(c, **DATEN)
    heute = astro.bewerten(ORT, date(2027, 1, 7), _wetter(stunden=400), NACHMITTAG)
    schlecht = replace(heute, punkte=6, fenster=None)
    gut = astro.bewerten(ORT, date(2027, 1, 9), _wetter(stunden=400), NACHMITTAG)
    monkeypatch.setattr("app.routes.astro.naechte", lambda _: [schlecht, schlecht, gut])
    seite = c.get("/astro").text
    assert re.search(r"Nächste gute Nacht: <strong>Samstag, \d+ bis \d+ Uhr, \d+ Punkte", seite)
    assert (
        "Plan für Samstag" in seite
        and "Passt auch am Samstag" in seite
        and "Punkte je Stunde" not in seite
    )
    monkeypatch.setattr("app.routes.astro.naechte", lambda _: [schlecht, schlecht])
    seite = c.get("/astro").text
    assert "keine gute Nacht in Sicht" in seite and "Passt bei klarem Himmel" in seite


def test_kachel_faellt_weg_wenn_es_sich_nicht_lohnt(c, attrappen, monkeypatch):
    _einschalten(c, **DATEN)
    schlecht = replace(astro.bewerten(ORT, TAG, _wetter(), NACHMITTAG), punkte=6, fenster=None)
    monkeypatch.setattr("app.routes.astro.naechte", lambda _: [schlecht])
    assert c.get("/teile/astro").text == ""  # ganz leer, sonst bliebe eine Lücke stehen
    assert "Lohnt sich nicht" in c.get("/astro").text
    mittel = replace(schlecht, punkte=45)
    monkeypatch.setattr("app.routes.astro.naechte", lambda _: [mittel])
    assert "Vielleicht" in c.get("/teile/astro").text
    # Die Grenze ist einstellbar, 0 zeigt die Kachel immer
    _einschalten(c, **DATEN, kachel_ab="46")
    assert c.get("/teile/astro").text == ""
    _einschalten(c, **DATEN, kachel_ab="45")
    assert "Vielleicht" in c.get("/teile/astro").text
    assert 'value="45"' in c.get("/einstellungen/astro").text
    _einschalten(c, **DATEN, kachel_ab="0")
    monkeypatch.setattr("app.routes.astro.naechte", lambda _: [schlecht])
    assert "Lohnt sich nicht" in c.get("/teile/astro").text


@pytest.mark.parametrize(
    ("anteil", "zunehmend", "pfad"),
    [
        (0, True, "M0 -10A10 10 0 0 1 0 10A10.0 10 0 0 0 0 -10Z"),  # hin und zurück: nichts hell
        (50, True, "M0 -10A10 10 0 0 1 0 10A0.0 10 0 0 1 0 -10Z"),
        (100, True, "M0 -10A10 10 0 0 1 0 10A10.0 10 0 0 1 0 -10Z"),
        (25, False, "M0 -10A10 10 0 0 0 0 10A5.0 10 0 0 1 0 -10Z"),
        (100, False, "M0 -10A10 10 0 0 0 0 10A10.0 10 0 0 0 0 -10Z"),
    ],
)
def test_mondsichel(anteil, zunehmend, pfad):
    assert astro.Mond(anteil, None, None, True, zunehmend).form == pfad


def test_mond_nimmt_zu_oder_ab():
    def zunehmend(tag):
        return astro.mond(ORT, *astro.dunkelheit(ORT, tag)[:2]).zunehmend

    voll = max(
        (TAG + timedelta(days=i) for i in range(30)),
        key=lambda t: astro.mond(ORT, *astro.dunkelheit(ORT, t)[:2]).anteil,
    )
    assert zunehmend(voll - timedelta(days=5)) and not zunehmend(voll + timedelta(days=5))


def test_wetter_aus(c, attrappen):
    _einschalten(c, **DATEN)
    attrappen.aus.add("api.open-meteo.com")
    seite, kachel = c.get("/astro").text, c.get("/teile/astro").text
    assert "Der Wetterdienst antwortet gerade nicht" in seite and "Adresse" not in seite
    assert "Passt heute Nacht" in seite and seite.count("° hoch im") > 3
    assert re.search(r"(Dunkel|dunkel,) von \d\d:\d\d bis \d\d:\d\d Uhr\. Der Mond", seite)
    assert kachel == ""
    assert "Die nächsten Nächte" not in seite, "ohne Wetter stünden dort nur Striche"


@pytest.mark.parametrize(
    "falsch",
    [
        {"breite": "nord"},
        {"breite": "nan"},
        {"laenge": "500"},
        {"teleskop": "fernglas"},
        {"ab": "0"},
        {"kachel_ab": "101"},
        {"kachel_ab": "viel"},
        {"handy": "../../turn_off"},
        {"teleskop": "eigenes", "lang": "0"},
    ],
)
def test_falsche_angaben(c, falsch):
    _einschalten(c)
    assert c.post("/einstellungen/astro", data={**DATEN, **falsch}).status_code == 422
    with c.app.state.db.lesen() as con:
        assert einstellungen.astro(con).ort is None


def test_standort_aus_home_assistant(c):
    _einschalten(c)
    assert c.post("/einstellungen/astro/standort").status_code == 404
    _ha(c)
    assert c.post("/einstellungen/astro/standort").status_code == 303
    with c.app.state.db.lesen() as con:
        assert einstellungen.astro(con).ort == Ort(50.123456, 9.987654)
    seite = c.get("/einstellungen/astro").text
    assert "mobile_app_handy" in seite
    assert 'value="50,1235"' in seite and 'value="9,9877"' in seite
    assert seite.index(">Standort<") < seite.index("Breitengrad") < seite.index(">Teleskop<")


def test_eigenes_bildfeld(c):
    _einschalten(c, **{**DATEN, "teleskop": "eigenes", "lang": "1", "kurz": "3,5"})
    with c.app.state.db.lesen() as con:
        assert einstellungen.astro(con).bildfeld == (3.5, 1.0)


# --- Aufnahmen ---------------------------------------------------------------------------------


def test_abend_gilt_bis_mittags():
    assert aufnahmen.abend(datetime(2026, 12, 30, 1, tzinfo=UTC)) == TAG
    assert aufnahmen.abend(datetime(2026, 12, 30, 10, 59, tzinfo=UTC)) == TAG
    assert aufnahmen.abend(datetime(2026, 12, 30, 11, tzinfo=UTC)) == date(2026, 12, 30)


def test_adressen_sind_eindeutig():
    assert len({o.adresse for o in OBJEKTE}) == len(OBJEKTE)
    assert _objekt("NGC 891").adresse == "ngc-891"


def test_objektseite(c, attrappen):
    assert c.get("/astro/objekte/m31").status_code == 404, "Bereich ist aus"
    _einschalten(c)
    assert "fehlt noch der Standort" in c.get("/astro/objekte/m31").text
    _einschalten(c, **DATEN)
    for o in OBJEKTE:
        r = c.get(f"/astro/objekte/{o.adresse}")
        assert r.status_code == 200 and o.name in r.text and "Seestar S50" in r.text
    assert c.get("/astro/objekte/m999").status_code == 404
    assert c.post("/astro/objekte/m999", data={"tag": "2026-12-29"}).status_code == 404
    attrappen.aus.add("api.open-meteo.com")
    assert c.get("/astro/objekte/m31").status_code == 200
    adresse = re.search(r'href="(/astro/objekte/[^"]+)"', c.get("/astro").text)[1]
    assert c.get(adresse).status_code == 200


def test_aufnahme_festhalten_aendern_loeschen(c):
    _einschalten(c, **DATEN)
    daten = {"tag": "2026-01-02", "minuten": "95", "notiz": "Tau am <Objektiv>\r\nHeizung an"}
    assert c.post("/astro/objekte/m31", data=daten).status_code == 303
    seite = c.get("/astro/objekte/m31").text
    assert "1 Std. 35 Min. belichtet" in seite and "zusammen 1 Std. 35 Min." in seite
    assert "Tau am &lt;Objektiv&gt;" in seite
    assert "Andromedagalaxie" in c.get("/astro/aufnahmen").text
    assert "/astro/aufnahmen/1" in c.get("/astro").text
    # anderes Objekt, ohne Dauer
    neu = {"objekt": "M42", "tag": "2026-01-03", "minuten": "", "notiz": ""}
    r = c.post("/astro/aufnahmen/1", data=neu)
    assert r.headers["location"] == "/astro/objekte/m42"
    assert "Noch keine." in c.get("/astro/objekte/m31").text
    assert "belichtet" not in c.get("/astro/objekte/m42").text
    assert c.post("/astro/aufnahmen/1/entfernen").status_code == 303
    for r in (c.get("/astro/aufnahmen/1"), c.post("/astro/aufnahmen/1", data=neu)):
        assert r.status_code == 404
    assert c.post("/astro/aufnahmen/1/entfernen").status_code == 404


@pytest.mark.parametrize(
    "falsch",
    [
        {"objekt": ""},
        {"objekt": "M999"},
        {"tag": ""},
        {"tag": "2099-01-01"},
        {"minuten": "0"},
        {"minuten": "-5"},
        {"minuten": "1,5"},
        {"minuten": "1441"},
        {"minuten": "²"},
        {"notiz": "x" * 2001},
    ],
)
def test_falsche_aufnahme(c, falsch):
    _einschalten(c)
    gut = {"objekt": "M31", "tag": "2026-01-02", "minuten": "60", "notiz": "Bleibt im Formular"}
    r = c.post("/astro/aufnahmen", data={**gut, **falsch})
    assert r.status_code == 422 and ("notiz" in falsch or "Bleibt im Formular" in r.text)
    assert c.post("/astro/aufnahmen", data=gut).status_code == 303
    r = c.post("/astro/aufnahmen/1", data={**gut, **falsch})
    assert r.status_code == 422
    with c.app.state.db.lesen() as con:
        assert [(a.objekt.kennung, a.minuten) for a in aufnahmen.alle(con)] == [("M31", 60)]


def test_suche_findet_objekte_und_notizen(c):
    _einschalten(c)
    daten = {"objekt": "M42", "tag": "2026-01-02", "notiz": "Windschutz vergessen"}
    c.post("/astro/aufnahmen", data=daten)
    assert "/astro/objekte/m31" in c.get("/suche?q=M 31").text
    assert "/astro/objekte/m31" in c.get("/suche?q=andromeda").text
    assert "/astro/aufnahmen/1" in c.get("/suche?q=windschutz").text


# --- Freie Sicht und Bilder aus Immich ---------------------------------------------------------


def _immich(c, **daten):
    c.post("/einstellungen/verbindungen/immich", data={"adresse": IMMICH, "schluessel": TOKEN})
    _einschalten(c, **DATEN, album=ALBUM, **daten)


def test_freie_sicht_eintragen(c):
    _einschalten(c, **DATEN, horizont=["", "", "10", "40", "55", "", "", ""])
    with c.app.state.db.lesen() as con:
        assert einstellungen.astro(con).ort.horizont == (0, 0, 10, 40, 55, 0, 0, 0)
    assert 'value="55"' in c.get("/einstellungen/astro").text
    _ha(c)
    c.post("/einstellungen/astro/standort")
    with c.app.state.db.lesen() as con:
        assert einstellungen.astro(con).ort.horizont[4] == 55, "bleibt beim neuen Standort"
    r = c.post("/einstellungen/astro", data={**DATEN, "horizont": ["", "95"]})
    assert r.status_code == 422 and "Freie Sicht nach Nordost" in r.text and "95" in r.text


def test_bilder_aus_immich(c):
    _immich(c)
    assert "Sternenhimmel" in c.get("/einstellungen/astro").text
    assert "/teile/astro/bilder" in c.get("/astro/aufnahmen").text
    teil = c.get("/teile/astro/bilder").text
    assert teil.count("<form") == 3
    assert teil.count('<option value="M42" selected>') == 1
    eins, zwei, drei = (k for k, _, _ in ASTROBILDER)
    tag = re.search(r'name="tag" type="date" value="([^"]+)"', teil)[1]
    # an eine Aufnahme desselben Abends angehängt statt doppelt angelegt
    c.post("/astro/aufnahmen", data={"objekt": "M42", "tag": tag, "minuten": "60"})
    for _ in range(2):  # zweimal getippt
        r = c.post(f"/astro/bilder/{eins}", data={"objekt": "M42", "tag": tag})
        assert r.status_code == 303
    with c.app.state.db.lesen() as con:
        assert [(a.minuten, a.bild) for a in aufnahmen.alle(con)] == [(60, eins)]
    c.post(f"/astro/bilder/{zwei}/weglegen")
    teil = c.get("/teile/astro/bilder").text
    assert eins not in teil and zwei not in teil and drei in teil
    c.post(f"/astro/bilder/{drei}", data={"objekt": "", "tag": tag})
    assert drei in c.get("/teile/astro/bilder").text, "ohne Objekt bleibt es offen"
    assert f"/astro/bild/gross/{eins}" in c.get("/astro/aufnahmen/1").text
    # ein geändertes Formular verliert das Bild nicht
    c.post("/astro/aufnahmen/1", data={"objekt": "M42", "tag": tag, "minuten": "70"})
    assert f"/astro/bild/klein/{eins}" in c.get("/astro/objekte/m42").text


def test_nur_bilder_aus_dem_album(c, attrappen):
    _immich(c)
    r = c.get(f"/astro/bild/klein/{ASTROBILDER[0][0]}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert c.get(f"/astro/bild/gross/{FOTO}").status_code == 404
    assert c.get(f"/astro/bild/original/{ASTROBILDER[0][0]}").status_code == 404
    assert c.post(f"/astro/bilder/{FOTO}", data={"objekt": "M42"}).status_code == 404
    c.post("/einstellungen/astro", data=DATEN)  # Album abgewählt
    assert c.get("/teile/astro/bilder").status_code == 404
    assert "/teile/astro/bilder" not in c.get("/astro/aufnahmen").text


def test_immich_ohne_antwort_oder_recht(c, attrappen, monkeypatch):
    _immich(c)
    handler = attrappen.handler

    def ohne_recht(r):
        return httpx.Response(403) if r.url.path == "/api/albums" else handler(r)

    monkeypatch.setattr(attrappen, "handler", ohne_recht)
    seite = c.get("/einstellungen/astro").text
    assert "Es fehlt: album.read" in seite and "bisheriges Album" in seite
    monkeypatch.undo()
    attrappen.aus.add("immich.example")
    assert "nicht erreichbar" in c.get("/teile/astro/bilder").text
    assert c.get("/astro/aufnahmen").status_code == 200


# --- Nachricht ---------------------------------------------------------------------------------


def _nachrichten(attrappen):
    return [r for r in attrappen.aufrufe if "/services/notify/" in r.url.path]


@pytest.fixture
def abend(c, attrappen, monkeypatch):
    """17 Uhr am Tag der Attrappen, eine gute Nacht steht bevor."""
    _ha(c)
    _einschalten(c, **DATEN, handy="mobile_app_handy")
    t = datetime.combine(attrappen.heute, datetime.min.time(), TZ).replace(hour=17, minute=2)

    class Uhr(datetime):
        @classmethod
        def now(cls, tz=None):
            return t.astimezone(tz)

    monkeypatch.setattr("app.routes.astro.datetime", Uhr)
    with c.app.state.db.schreiben() as con:
        a = einstellungen.astro(con)
        einstellungen.astro_setzen(con, replace(a, ab=30))
    return t


def test_nachricht_einmal_je_abend(c, attrappen, abend):
    state = c.app.state
    assert not melder.astro_melden(state, abend.replace(hour=16))
    assert melder.astro_melden(state, abend)
    assert not melder.astro_melden(state, abend.replace(hour=18))
    (r,) = _nachrichten(attrappen)
    assert r.url.path.endswith("/mobile_app_handy")
    inhalt = json.loads(r.content)
    assert "von 100" in inhalt["message"]
    assert re.search(r" Plan: .+, dann .+\.", inhalt["message"])
    assert inhalt["data"]["url"] == "http://testserver/astro", "ein Tipp öffnet die Seite"


def test_keine_nachricht_ohne_wetter(c, attrappen, abend):
    attrappen.aus.add("api.open-meteo.com")
    with pytest.raises(melder.DienstFehler):
        melder.astro_melden(c.app.state, abend)
    assert not _nachrichten(attrappen)


def test_keine_nachricht_bei_wolken(c, attrappen, abend):
    attrappen.wolken = 100
    assert not melder.astro_melden(c.app.state, abend)
    assert not _nachrichten(attrappen)


def test_nach_einem_fehler_wird_es_erneut_versucht(c, attrappen, abend):
    attrappen.aus.add("ha.example")
    with pytest.raises(melder.DienstFehler):
        melder.astro_melden(c.app.state, abend)
    attrappen.aus.clear()
    assert melder.astro_melden(c.app.state, abend)


def test_ohne_bestaetigung_keine_zweite_nachricht(c, attrappen, abend, monkeypatch):
    """Home Assistant hat sie vielleicht verschickt, nur die Antwort kam zu spät."""
    handler, versuche = attrappen.handler, []

    def langsam(r):
        if "/notify/" in r.url.path:
            versuche.append(r)
            raise httpx.ReadTimeout("zu spät", request=r)
        return handler(r)

    monkeypatch.setattr(attrappen, "handler", langsam)
    for minute in (2, 7, 12):
        melder.astro_melden(c.app.state, abend.replace(minute=minute))
    assert len(versuche) == 1
