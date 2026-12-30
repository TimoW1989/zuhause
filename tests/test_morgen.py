"""Nachricht am Morgen: was hineinkommt und was wegfällt."""

import json
from datetime import timedelta

import httpx
import pytest

from app import morgen
from app.web import heute
from tests.conftest import verbinden


@pytest.mark.parametrize(
    ("gruppen", "lernen", "soll"),
    [
        ([[], []], "", ""),
        ([["Tonne"], [], ["Bad"]], "", "Tonne\nBad"),
        # von allem eins, bevor sich eine lange Liste vordrängelt
        ([["Tonne"], ["Arzt"], ["Bad", "Flur"]], "", "Tonne\nArzt\nBad\nund 1 weiterer Punkt"),
        ([[], ["Arzt"], ["a", "b", "c", "d"]], "Lernen", "Arzt\na\nund 3 weitere\nLernen"),
        ([[]], "Lernen", "Lernen"),
    ],
)
def test_zusammenstellen(gruppen, lernen, soll):
    assert morgen.zusammenstellen(gruppen, lernen) == soll


@pytest.fixture
def m(c, attrappen):
    verbinden(c)
    c.post(
        "/einstellungen/bereiche",
        data={"bereich": ["termine", "haushalt", "lernen", "projekte", "foto"]},
    )
    return c


def _termine(attrappen, kalender, *titel, tag=0, uhr=""):
    t = heute() + timedelta(days=tag)
    zeit = (
        {"start": {"dateTime": f"{t}T{uhr}:00+01:00"}, "end": {"dateTime": f"{t}T{uhr}:30+01:00"}}
        if uhr
        else {"start": {"date": f"{t}"}, "end": {"date": f"{t + timedelta(days=1)}"}}
    )
    eintraege = [{"summary": x, **zeit} for x in titel]
    attrappen.antworten[f"/api/calendars/calendar.{kalender}"] = httpx.Response(200, json=eintraege)


def _aufgabe(c, name, tage=0, wer="egal"):
    faellig = (heute() + timedelta(days=tage)).isoformat()
    daten = {"name": name, "art": "putzen", "faellig": faellig, "zustaendig": wer}
    assert c.post("/haushalt/neu", data=daten).status_code == 303


def test_alles_zusammen(m, attrappen):
    _termine(attrappen, "muell", "Biotonne", tag=1)
    _termine(attrappen, "familie", "Probe")
    _aufgabe(m, "Bad putzen", -3)
    _aufgabe(m, "Flur wischen")
    _aufgabe(m, "Kims Sache", wer="person-2")
    text = morgen.text(m.app.state, 1, heute())
    assert text.split("\n") == [
        "Biotonne rausstellen, wird morgen geholt",
        "Probe",
        "Bad putzen (seit 3 Tagen fällig)",
        "und 1 weiterer Punkt",
    ]


def test_ohne_kalender_kommt_der_rest(m, attrappen):
    attrappen.aus.add("ha.example")
    m.app.state.speicher.leeren()
    _aufgabe(m, "Bad putzen")
    assert morgen.text(m.app.state, 1, heute()) == "Bad putzen"


def test_lernen_nur_wer_mag(m, attrappen):
    for k in ("muell", "familie"):
        _termine(attrappen, k)
    m.post("/lernen/plan", data={"plan": "linux"})
    assert morgen.text(m.app.state, 1, heute()).startswith("Lernen: etwa ")
    assert morgen.text(m.app.state, 2, heute()) == ""
    m.post("/haushalt/nachricht", data={"handy": "", "uhr": "07:00"})
    assert morgen.text(m.app.state, 1, heute()) == ""


def test_probe_zeigt_den_echten_text_und_oeffnet_zuhause(m, attrappen):
    _aufgabe(m, "Bad putzen", -1)
    daten = {"handy": "mobile_app_handy", "uhr": "07:00", "probe": "1"}
    assert m.post("/haushalt/nachricht", data=daten).status_code == 303
    (r,) = [r for r in attrappen.aufrufe if "/services/notify/" in r.url.path]
    inhalt = json.loads(r.content)
    assert "Bad putzen (seit gestern fällig)" in inhalt["message"]
    assert inhalt["data"] == {k: "http://testserver/" for k in ("url", "clickAction")}
