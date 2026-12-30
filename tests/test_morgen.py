"""Nachricht am Morgen: was hineinkommt und was wegfällt."""

import json
from datetime import timedelta

import httpx
import pytest

from app import anstehend, morgen
from app.web import heute
from tests.conftest import verbinden


@pytest.mark.parametrize(
    ("dringend", "wichtig", "uebrig", "lernen", "soll"),
    [
        ([], [[], []], [], "", ""),
        (["Tonne"], [[], []], ["Bad"], "", "Tonne\nBad"),
        # ein einzelner Punkt steht selbst da, statt „und 1 weiterer“
        (["Tonne"], [["Arzt"], []], ["Bad", "Flur"], "", "Tonne\nArzt\nBad\nFlur"),
        ([], [["Arzt"], []], ["a", "b", "c", "d"], "", "Arzt\na\nb\nund 2 weitere"),
        # Termine und Fristen im Wechsel, vor den Aufgaben. Lernen nimmt niemandem den Platz
        ([], [["T1", "T2", "T3"], ["F1"]], ["a"], "L", "T1\nF1\nT2\nund 2 weitere\nL"),
        # was drängt, steht immer mit Namen da
        (["1", "2", "3", "4"], [["Arzt"], []], ["a"], "L", "1\n2\n3\n4\nund 2 weitere\nL"),
        ([], [[]], [], "Lernen", "Lernen"),
    ],
)
def test_zusammenstellen(dringend, wichtig, uebrig, lernen, soll):
    assert morgen.zusammenstellen(dringend, wichtig, uebrig, lernen) == soll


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
        "Flur wischen",
    ]


def test_frist_von_morgen_steht_immer_mit_namen_da(m, attrappen, monkeypatch):
    """So blieb sie bisher als „und 1 weiterer Punkt“ ungenannt, wenn Lernen eingeschaltet ist."""

    def quelle(con, tag):
        return [
            anstehend.Punkt(tag + timedelta(days=n), f"Frist in {n}", "Vertrag", "/x")
            for n in (1, 7, 3)
        ]

    monkeypatch.setitem(anstehend.QUELLEN, "projekte", quelle)
    m.post("/lernen/plan", data={"plan": "linux"})
    _termine(attrappen, "muell", "Biotonne", tag=1)
    _termine(attrappen, "familie", "Eins", "Zwei")
    for name in ("Bad putzen", "Flur wischen"):
        _aufgabe(m, name)
    zeilen = morgen.text(m.app.state, 1, heute()).split("\n")
    assert zeilen[:4] == [
        "Biotonne rausstellen, wird morgen geholt",
        "Frist in 1 (Vertrag)",
        "Eins",
        "und 4 weitere",
    ]
    assert zeilen[4].startswith("Lernen: etwa ") and len(zeilen) == 5


def test_garantie_ist_eine_frist(m, attrappen, monkeypatch):
    for k in ("muell", "familie"):
        _termine(attrappen, k)
    liste = ["Bad", "Flur", "Flur 2", "Garantie endet am 3.2.: Ofen", "Garantie endet heute: Herd"]
    monkeypatch.setattr("app.haushalt.faelliges", lambda *a: liste)
    zeilen = morgen.text(m.app.state, 1, heute()).split("\n")
    assert zeilen == [liste[4], liste[3], "Bad", "und 2 weitere"]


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
