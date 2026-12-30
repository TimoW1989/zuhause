"""Zwei Personen haben dasselbe Formular offen."""

import re
from html import unescape

import pytest
from fastapi.testclient import TestClient

from app import finanzen, formstand
from app import projekte as pr
from app.einstellungen import EingabeFehler
from tests.conftest import anmelden

FELDER = {"name": "Name", "budget": ("Budget", formstand.geld), "ja": ("Ja", formstand.ja_nein)}


def _formular(seite: str, ziel: str) -> dict[str, str]:
    """Was der Browser schicken würde, wenn man nichts ändert."""
    form = re.search(rf'<form[^>]*action="{ziel}".*?</form>', seite, re.S)[0]
    w = {}
    for tag in re.findall(r"<input[^>]*>", form):
        eigen = dict(re.findall(r'(\w[\w-]*)="([^"]*)"', tag))
        if eigen.get("type") in ("checkbox", "radio") and " checked" not in tag:
            continue
        if "name" in eigen:
            w[eigen["name"]] = unescape(eigen.get("value", ""))
    for name, innen in re.findall(r'<select[^>]*name="([^"]+)"[^>]*>(.*?)</select>', form, re.S):
        werte = re.findall(r'<option value="([^"]*)"( selected)?', innen)
        w[name] = next((v for v, an in werte if an), werte[0][0])
    for name, text in re.findall(r'<textarea[^>]*name="([^"]+)"[^>]*>(.*?)</textarea>', form, re.S):
        w[name] = unescape(text).replace("\n", "\r\n")
    return w


@pytest.fixture
def zu_zweit(c, app):
    c.post("/einstellungen/bereiche", data={"bereich": ["projekte", "finanzen"]})
    return c, anmelden(TestClient(app, follow_redirects=False), "Kim")


def test_nur_geaendertes_zaehlt():
    w = formstand.mitgeben({"name": "Bad", "budget": "100,00", "ja": "1"}, FELDER)
    w |= {"name": "Bad oben"}
    formstand.abgleichen(w, {"name": "Bad", "budget": "120,00", "ja": ""}, FELDER, haken=("ja",))
    assert (w["name"], w["budget"], w["ja"]) == ("Bad oben", "120,00", "")


def test_dasselbe_feld_verschieden_wird_gemeldet_und_beim_zweiten_mal_uebernommen():
    w = formstand.mitgeben({"budget": "100,00"}, FELDER) | {"budget": "110"}
    jetzt = {"budget": "120,00"}
    with pytest.raises(EingabeFehler, match=r"Budget: jetzt „120,00.€“"):
        formstand.abgleichen(w, jetzt, FELDER)
    assert w["budget"] == "110"
    formstand.abgleichen(w, jetzt, FELDER)
    assert w["budget"] == "110"


def test_haken_entfernt_und_zeilenenden():
    lang = "eine Zeile, die länger als zwanzig Zeichen ist\nund noch eine"
    w = formstand.mitgeben({"name": lang, "ja": "1"}, FELDER)
    del w["ja"]
    w["name"] = lang.replace("\n", "\r\n")
    formstand.abgleichen(w, {"name": "neu", "ja": "1"}, FELDER, haken=("ja",))
    assert w["name"] == "neu" and "ja" not in w


@pytest.mark.parametrize("roh", ["", "kein json", "[1]", '{"name": 3}'])
def test_ohne_ausgangswerte_wie_eingegeben(roh):
    w = {"name": "Bad", "ausgangswerte": roh}
    formstand.abgleichen(w, {"name": "Flur"}, FELDER)
    assert w["name"] == "Bad"


def test_projekt_zu_zweit(zu_zweit):
    a, b = zu_zweit
    a.post("/projekte", data={"name": "Bad"})
    ziel = "/projekte/1/bearbeiten"
    meins, deins = (_formular(x.get(ziel).text, ziel) for x in zu_zweit)
    assert a.post(ziel, data=meins | {"budget": "26000", "notiz": "Fliesen"}).status_code == 303
    assert b.post(ziel, data=deins | {"verbaut": "RAL 9010"}).status_code == 303
    with a.app.state.db.lesen() as con:
        p = pr.holen(con, pr.Projekt, 1)
    assert (p.budget, p.notiz, p.verbaut) == (26000_00, "Fliesen", "RAL 9010")

    meins, deins = (_formular(x.get(ziel).text, ziel) for x in zu_zweit)
    a.post(ziel, data=meins | {"budget": "27000"})
    r = b.post(ziel, data=deins | {"budget": "25000", "name": "Bad oben"})
    assert r.status_code == 422 and re.search("Budget: jetzt „27.000,00.€“", r.text)
    noch = _formular(r.text, ziel)
    assert noch["budget"] == "25000" and noch["name"] == "Bad oben"
    assert b.post(ziel, data=noch).status_code == 303
    with a.app.state.db.lesen() as con:
        p = pr.holen(con, pr.Projekt, 1)
    assert (p.budget, p.name) == (25000_00, "Bad oben")


def test_vertrag_zu_zweit(zu_zweit):
    a, b = zu_zweit
    neu = {"art": "ausgabe", "name": "Strom", "betrag": "95", "rhythmus": "monatlich"}
    neu |= {"naechste": "2026-08-01", "gruppe": "wohnen", "verlaengerung": "12"}
    a.post("/finanzen/vertraege/neu", data=neu)
    ziel = "/finanzen/vertraege/1"
    meins, deins = (_formular(x.get(ziel).text, ziel) for x in zu_zweit)
    a.post(ziel, data=meins | {"betrag": "105"})
    assert b.post(ziel, data=deins | {"anbieter": "Stadtwerk Beispiel"}).status_code == 303
    with a.app.state.db.lesen() as con:
        p = finanzen.posten_holen(con, 1)
    assert (p.betrag, p.anbieter) == (105_00, "Stadtwerk Beispiel")


ANGEBOT = {"firma": "Badwerk Beispiel", "betrag": "1000"}
RECHNUNG = {"firma": "Badwerk Beispiel", "betrag": "500", "datum": "2026-06-01", "zu": "0"}
GEPLANT = {"geplant": "1", "was": "Abschlag", "firma": "Badwerk", "betrag": "500", "zu": "0"}
NACHTRAG = {"was": "Steckdose", "betrag": "90", "datum": "2026-06-01", "stand": "angefragt"}
KREDIT = {"name": "Haus", "rest": "1000", "stand": "2026-06-01", "zins": "2", "rate": "100"}
ZIEL = {"name": "Rad", "betrag": "900", "vorhanden": "100"}


@pytest.mark.parametrize(
    ("anlegen", "daten", "ziel", "eins", "zwei"),
    [
        ("/projekte/1/angebote/neu", ANGEBOT, "/projekte/angebote/2", "betrag", "notiz"),
        ("/projekte/1/rechnungen/neu", RECHNUNG, "/projekte/rechnungen/1", "betrag", "notiz"),
        ("/projekte/1/rechnungen/neu", GEPLANT, "/projekte/rechnungen/1", "betrag", "was"),
        ("/projekte/1/nachtraege/neu", NACHTRAG, "/projekte/nachtraege/1", "betrag", "grund"),
        ("/finanzen/kredit/neu", KREDIT, "/finanzen/kredit/1", "rate", "name"),
        ("/finanzen/ziele/neu", ZIEL, "/finanzen/ziele/1", "betrag", "notiz"),
    ],
)
def test_andere_formulare_zu_zweit(zu_zweit, anlegen, daten, ziel, eins, zwei):
    a, b = zu_zweit
    a.post("/projekte", data={"name": "Bad"})
    a.post("/projekte/1/angebote/neu", data={"firma": "Maler Muster", "betrag": "2000"})
    a.post("/projekte/angebote/1/annehmen")
    assert a.post(anlegen, data=daten | {"angebot": "1"}).status_code == 303
    meins, deins = (_formular(x.get(ziel).text, ziel) for x in zu_zweit)
    assert a.post(ziel, data=meins | {eins: "777"}).status_code == 303
    assert b.post(ziel, data=deins | {zwei: "von Kim"}).status_code == 303
    danach = _formular(a.get(ziel).text, ziel)
    assert (danach[eins], danach[zwei]) == ("777,00", "von Kim")


def test_budget_und_notgroschen_zu_zweit(zu_zweit):
    a, b = zu_zweit
    a.post("/finanzen/vermoegen/konto", data={"name": "Tagesgeld", "betrag": "5000"})
    for ziel, seite, eins, zwei in (
        ("/finanzen/budget/festlegen", "/finanzen/budget", "lebensmittel", "freizeit"),
        ("/finanzen/vorhaben", "/finanzen/vorhaben", "notgroschen", "konto-1"),
    ):
        meins, deins = (_formular(x.get(seite).text, ziel) for x in zu_zweit)
        assert eins in meins, meins
        a.post(ziel, data=meins | {eins: "300"})
        assert b.post(ziel, data=deins | {zwei: "1"}).status_code == 303
        danach = _formular(a.get(seite).text, ziel)
        assert danach[eins] == "300,00" and danach[zwei].startswith("1")
