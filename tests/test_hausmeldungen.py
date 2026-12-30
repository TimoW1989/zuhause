"""Hinweise aus Home Assistant: Müll draußen, Unwetter, Wartung nach Messwert."""

from datetime import datetime, time, timedelta

import httpx
import pytest

from app import hausmeldungen as h
from app import morgen
from app.config import TZ
from app.dienste.homeassistant import Termin, Zustand
from app.einstellungen import EingabeFehler
from app.routes.start import muellhinweise
from app.web import heute
from tests.conftest import anmelden, verbinden
from tests.lernhilfe import lesen

SCHALTER, STUFE, FILTER = "input_boolean.tonne_steht", "sensor.wind_warnstufe", "sensor.filter_rest"
SEITE = "/einstellungen/verbindungen/hausmeldungen"


def _setzen(attrappen, kennung, wert, **merkmale):
    z = {"entity_id": kennung, "state": wert, "attributes": merkmale}
    attrappen.antworten[f"/api/states/{kennung}"] = httpx.Response(200, json=z)
    alle = attrappen.__dict__.setdefault("alle", {})
    alle[kennung] = z
    attrappen.antworten["/api/states"] = httpx.Response(200, json=list(alle.values()))


@pytest.fixture
def m(c, attrappen):
    verbinden(c)
    _setzen(attrappen, SCHALTER, "off", friendly_name="Tonne steht")
    _setzen(attrappen, STUFE, "0", friendly_name="Warnstufe Wind")
    _setzen(attrappen, FILTER, "35", friendly_name="Filter Rest", unit_of_measurement="%")
    return c


def _waehlen(c, **werte):
    r = c.post(SEITE, data={"muell": "", "unwetter": "", "stufe": "2"} | werte)
    assert r.status_code == 303
    c.app.state.speicher.leeren()


def _messwert(c, **anders):
    daten = {"name": "Filter tauschen", "kennung": FILTER, "richtung": "unter", "schwelle": "20"}
    return c.post(f"{SEITE}/messwert", data=daten | anders)


def _um(stunde, tage=0):
    return datetime.combine(heute() + timedelta(days=tage), time(stunde), TZ)


# --- Müll --------------------------------------------------------------------------------------


def _muell(titel, tage=1, draussen=()):
    termine = [Termin(heute() + timedelta(days=tage), "", titel, "calendar.muell")]
    return [(p.titel, p.text) for p in muellhinweise(termine, "calendar.muell", heute(), draussen)]


@pytest.mark.parametrize("titel", ["Schadstoffmobil", "Umweltmobil Nord", "Sammelstelle offen"])
def test_was_man_hinbringt_wird_nicht_rausgestellt(titel):
    morgen_ = heute() + timedelta(days=1)
    assert _muell(titel) == [(titel, "morgen")]
    assert _muell(titel, 0) == [(titel, "heute")]
    assert _muell(titel, draussen={morgen_}) == [(titel, "morgen")], "der Schalter meint die Tonne"


def test_was_draussen_steht_faellt_weg():
    tag = heute()
    assert _muell("Biotonne") == [("Biotonne rausstellen", "wird morgen geholt")]
    assert _muell("Biotonne", draussen={tag}) != []
    assert _muell("Biotonne", draussen={tag + timedelta(days=1)}) == []
    assert _muell("Biotonne", 0, {tag}) == []


@pytest.mark.parametrize(
    ("stunde", "abfuhr"), [(9, 0), (10, None), (16, None), (17, 1), (23, 1), (0, 0)]
)
def test_schalter_gilt_nur_um_die_abfuhr(m, attrappen, stunde, abfuhr):
    _waehlen(m, muell=SCHALTER)
    _setzen(attrappen, SCHALTER, "on")
    lage = h.lage(m.app.state, _um(stunde))
    assert lage.draussen == ({heute() + timedelta(days=abfuhr)} if abfuhr is not None else set())


def test_nach_zehn_uhr_kommt_der_punkt_nicht_wieder(m, attrappen):
    _waehlen(m, muell=SCHALTER)
    _setzen(attrappen, SCHALTER, "on")
    assert h.lage(m.app.state, _um(8)).draussen == {heute()}
    _setzen(attrappen, SCHALTER, "off")
    m.app.state.speicher.vergessen(("frisch", "hinweise", "http://ha.example:8123", SCHALTER))
    assert h.lage(m.app.state, _um(12)).draussen == {heute()}
    assert h.lage(m.app.state, _um(8)).draussen == set(), "vor zehn zählt der Schalter selbst"


def test_startseite_und_nachricht_ohne_erledigte_tonne(m, attrappen, monkeypatch):
    m.get("/teile/woche")
    assert "Biotonne rausstellen" in m.get("/teile/anstehend").text
    _waehlen(m, muell=SCHALTER)
    _setzen(attrappen, SCHALTER, "on")
    monkeypatch.setattr(h, "_abfuhrtag", lambda jetzt: heute() + timedelta(days=1))
    m.get("/teile/woche")
    r = m.get("/teile/hausmeldungen")
    assert r.text == "" and r.headers["hx-trigger"] == "anstehend"
    assert "Biotonne" not in m.get("/teile/anstehend").text
    assert "Biotonne" not in morgen.text(m.app.state, 1, heute())
    assert not [r for r in attrappen.aufrufe if "/services/input_boolean" in r.url.path]


# --- Unwetter ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("wert", "merkmale", "text"),
    [
        ("1", {}, ""),
        ("unavailable", {}, ""),
        ("nan", {}, ""),
        ("2", {}, "Unwetterwarnung, Stufe 2"),
        ("3", {"headline": "Sturm\n am  Abend"}, "Unwetterwarnung, Stufe 3: Sturm am Abend"),
        (
            "3",
            {
                "warning_1_level": 1,
                "warning_1_headline": "Frost",
                "warning_2_level": 3,
                "warning_2_headline": "Orkanböen",
            },
            "Unwetterwarnung, Stufe 3: Orkanböen",
        ),
        ("2", {"warning_1_level": "x", "warning_1_name": 5}, "Unwetterwarnung, Stufe 2"),
    ],
)
def test_warnung(wert, merkmale, text):
    assert h.warnung(Zustand("x", wert, "", merkmale), 2) == text


def test_unwetter_steht_zuerst(m, attrappen):
    _setzen(attrappen, STUFE, "2", headline="Glatteis <b>")
    assert "Unwetter" not in morgen.text(m.app.state, 1, heute())
    assert "/teile/hausmeldungen" not in m.get("/").text
    _waehlen(m, unwetter=STUFE)
    zeile = "Unwetterwarnung, Stufe 2: Glatteis <b>"
    assert morgen.text(m.app.state, 1, heute()).split("\n")[0] == zeile
    assert "/teile/hausmeldungen" in m.get("/").text
    assert "Glatteis &lt;b&gt;" in m.get("/teile/hausmeldungen").text
    _waehlen(m, unwetter=STUFE, stufe="3")
    assert "Unwetter" not in morgen.text(m.app.state, 1, heute())


# --- Wartung nach Messwert ---------------------------------------------------------------------


def test_wartung_kommt_und_geht_von_selbst(m, attrappen):
    assert _messwert(m).status_code == 303

    def punkte():
        m.app.state.speicher.leeren()
        m.get("/teile/hausmeldungen")
        return m.get("/teile/anstehend").text

    assert "Filter tauschen" not in punkte()
    _setzen(attrappen, FILTER, "19.5", unit_of_measurement="%")
    seite = punkte()
    assert "Filter tauschen" in seite and "19,5 %, unter 20 %" in seite
    _setzen(attrappen, FILTER, "20", unit_of_measurement="%")
    assert "Filter tauschen" not in punkte()
    m.post(f"{SEITE}/messwert/1", data={"name": "Filter", "kennung": FILTER} | _ueber("19"))
    assert "über 19 %" in punkte()
    m.post(f"{SEITE}/messwert/1/entfernen")
    assert "über 19 %" not in punkte()


def _ueber(schwelle):
    return {"richtung": "ueber", "schwelle": schwelle}


@pytest.mark.parametrize("ausfall", ["aus", "unknown", "weg"])
def test_ohne_antwort_keine_meldung(m, attrappen, ausfall):
    _messwert(m, richtung="ueber", schwelle="1")
    _waehlen(m, muell=SCHALTER, unwetter=STUFE, stufe="1")
    if ausfall == "aus":
        attrappen.aus.add("ha.example")
    for k in (SCHALTER, STUFE, FILTER):
        if ausfall == "weg":
            attrappen.antworten[f"/api/states/{k}"] = httpx.Response(404)
        else:
            _setzen(attrappen, k, "unknown")
    assert h.lage(m.app.state, _um(8)) == h.Lage()
    assert m.get("/teile/hausmeldungen").text == ""
    assert m.get("/").status_code == m.get(SEITE).status_code == 200
    assert "Filter tauschen" not in m.get("/teile/anstehend").text


def test_startseite_wartet_nicht(m, attrappen):
    _messwert(m)
    m.app.state.speicher.leeren()
    attrappen.aufrufe.clear()
    m.get("/")
    m.get("/teile/anstehend")
    assert not attrappen.aufrufe


# --- Einstellungen -----------------------------------------------------------------------------


def test_nichts_ausgewaehlt_fragt_nichts(m, attrappen):
    attrappen.aufrufe.clear()
    assert h.lage(m.app.state, _um(8)) == h.Lage()
    assert not attrappen.aufrufe


def test_einstellungen_nur_fuer_verwalter(m):
    seite = m.get(SEITE).text
    assert "Tonne steht" in seite and "Warnstufe Wind" in seite and "Filter Rest" in seite
    anmelden(m, "Kim")
    assert m.get(SEITE).status_code == 403
    assert _messwert(m).status_code == m.post(SEITE).status_code == 403


def test_nur_was_es_gibt(m, attrappen):
    m.post(SEITE, data={"muell": "input_boolean.erfunden", "stufe": "2"})
    assert "gibt es in Home Assistant nicht" in m.get(SEITE).text
    m.post(SEITE, data={"muell": FILTER, "stufe": "9"})
    assert lesen(m, h.auswahl) == h.Auswahl()
    _waehlen(m, muell=SCHALTER)
    attrappen.aus.add("ha.example")  # Gewähltes bleibt wählbar, auch wenn es gerade fehlt
    assert f"{SCHALTER} (gerade nicht da)" in m.get(SEITE).text
    _waehlen(m, muell=SCHALTER, stufe="3")
    assert lesen(m, h.auswahl).stufe == 3


@pytest.mark.parametrize(
    "falsch", [{"name": " "}, {"kennung": ""}, {"schwelle": "viel"}, {"richtung": "neben"}]
)
def test_eingabe_bleibt_stehen(m, falsch):
    r = _messwert(m, **falsch)
    assert r.status_code == 422 and "meldung-fehler" in r.text
    assert not lesen(m, h.messwerte)
    assert m.post(f"{SEITE}/messwert/9", data={"name": "x"}).status_code == 404


def test_zahl():
    assert [h.zahl(x) for x in ("20", "1,5", "-3.25")] == [20, 1.5, -3.25]
    with pytest.raises(EingabeFehler):
        h.zahl("1e9")
    assert [h.schreiben(x) for x in (20.0, 1.5, -0.0001, 100)] == ["20", "1,5", "0", "100"]


def test_ohne_home_assistant(c):
    assert "muss Home Assistant verbunden sein" in c.get(SEITE).text
