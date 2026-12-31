"""Energie: Satz, Zahlen, Auswahl der Sensoren und die Kachel."""

import httpx
import pytest

from app import einstellungen, energie
from tests.attrappen import HA, TOKEN

SONNE = "sensor.haus_solar_generated_power"


@pytest.mark.parametrize(
    ("werte", "satz"),
    [
        ({"sonne": 3, "laden": 2}, "Die Sonne versorgt das Haus und lädt den Akku."),
        ({"sonne": 3, "einspeisung": 2}, "Die Sonne versorgt das Haus, der Rest geht ins Netz."),
        ({"sonne": 1}, "Die Sonne versorgt das Haus."),
        ({"sonne": 1, "entladen": 1}, "Sonne und Akku versorgen das Haus."),
        ({"sonne": 1, "bezug": 1}, "Die Sonne hilft mit, der Rest kommt aus dem Netz."),
        ({"sonne": 1, "bezug": 1, "entladen": 1}, "Sonne, Akku und Netz versorgen das Haus."),
        ({"entladen": 1, "bezug": 0.01}, "Der Akku versorgt das Haus."),
        ({"entladen": 1, "bezug": 1}, "Akku und Netz versorgen das Haus."),
        ({"bezug": 1, "akku": 3}, "Der Akku ist leer, der Strom kommt aus dem Netz."),
        ({"bezug": 1, "akku": 40}, "Der Strom kommt aus dem Netz."),
        ({"bezug": 1}, "Der Strom kommt aus dem Netz."),
        ({"sonne": None}, "Gerade fließt kaum Strom."),
    ],
)
def test_satz(werte, satz):
    assert energie.satz(werte) == satz


def test_kacheln():
    m = {"sonne": 3.44, "haus": None, "laden": 0.0, "entladen": 1.0, "bezug": 0.01}
    assert energie.kacheln(m) == [
        ("Sonne", "3,4\u00a0kW"),
        ("Haus", "–"),
        ("Akku entlädt", "1,0\u00a0kW"),
        ("Netz", "0,0\u00a0kW"),
    ]


@pytest.fixture
def verbunden(c):
    c.post("/einstellungen/bereiche", data={"bereich": ["energie"]})
    c.post("/einstellungen/verbindungen/homeassistant", data={"adresse": HA, "schluessel": TOKEN})
    return c


def _auswahl(c):
    with c.app.state.db.lesen() as con:
        return einstellungen.lesen(con, "energie")


def test_sensoren_werden_vorgeschlagen_und_gespeichert(verbunden):
    c = verbunden
    assert "Noch keine Sensoren" in c.get("/teile/energie").text
    seite = c.get("/einstellungen/verbindungen/homeassistant").text
    assert "schon ausgewählt" in seite and seite.count(" selected") == 7
    assert "Haus temperature" not in seite and "Kalender der Müllabfuhr" not in seite
    daten = {"sonne": SONNE, "haus": "sensor.gibt_es_nicht"}
    assert c.post("/einstellungen/verbindungen/energie", data=daten).status_code == 303
    assert _auswahl(c) == {"sonne": SONNE}
    assert "schon ausgewählt" not in c.get("/einstellungen/verbindungen/homeassistant").text


def test_kachel(verbunden, attrappen):
    c = verbunden
    daten = {
        "sonne": "sensor.haus_solar_generated_power",
        "haus": "sensor.haus_house_power",
        "laden": "sensor.haus_battery_charge_power",
        "akku": "sensor.haus_battery_charge_percent",
    }
    c.post("/einstellungen/verbindungen/energie", data=daten)
    seite = c.get("/teile/energie").text
    assert "lädt den Akku" in seite and "3,4\u00a0kW" in seite and "Akku 64&nbsp;%" in seite
    c.app.state.speicher.leeren()
    kaputt = {"state": "unavailable", "attributes": {"unit_of_measurement": "W"}}
    attrappen.antworten["/api/states/sensor.haus_house_power"] = httpx.Response(200, json=kaputt)
    assert "–" in c.get("/teile/energie").text
    c.app.state.speicher.leeren()
    attrappen.aus.add("ha.example")
    assert "nicht erreichbar" in c.get("/teile/energie").text


@pytest.mark.parametrize(
    ("werte", "kurz"),
    [
        ({"sonne": 3.4, "laden": 1.9, "akku": 63.6}, ("3,4 kW Sonne", "Akku 64\u00a0%, lädt")),
        ({"sonne": 3.4}, ("3,4 kW Sonne", "vom Dach")),
        ({"sonne": 0, "entladen": 0.5, "akku": 40}, ("Akku 40\u00a0%", "versorgt gerade das Haus")),
        ({"sonne": 0, "bezug": 0.7, "akku": 5}, ("0,7 kW Netz", "Akku 5\u00a0%")),
        ({"sonne": None}, None),
        ({}, None),
    ],
)
def test_kurz_fuer_das_handy(werte, kurz):
    da = energie.kurz(werte)
    assert (da and tuple(x.replace("\u00a0kW", " kW") for x in da)) == kurz


def test_kopf_der_energieseite(verbunden, attrappen):
    """Diese Teilansicht holt sich der Baustein: ohne Sensoren leer, sonst genau eine Karte."""
    c = verbunden
    assert c.get("/teile/energie?seite=1").text.strip() == ""
    c.post("/einstellungen/verbindungen/energie", data={"sonne": SONNE})
    text = c.get("/teile/energie?seite=1").text.strip()
    assert text.startswith('<section class="karte jetzt" aria-labelledby="t-jetzt">')
    assert text.count("<section") == 1 and "<dt>Sonne</dt>" in text
    c.cookies.clear()
    assert "jetzt" not in c.get("/teile/energie?seite=1").text
