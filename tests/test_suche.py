"""Suche über alle Bereiche und die gemeinsame Liste „Steht an“."""

from dataclasses import replace

import pytest

from app import lernen, suche
from app.dienste.abruf import DienstFehler, Speicher


def _an(c, *bereiche):
    c.post("/einstellungen/bereiche", data={"bereich": list(bereiche)})


def test_findet_nur_aktive_bereiche(c, monkeypatch):
    treffer = suche.Treffer("Fund <b>", "Text", "/x", "Haushalt")
    monkeypatch.setitem(suche.QUELLEN, "haushalt", lambda con, text: [treffer])
    assert "Nichts gefunden" in c.get("/suche?q=fund").text
    _an(c, "haushalt")
    seite = c.get("/suche?q=fund").text
    assert "Fund &lt;b&gt;" in seite and 'href="/x"' in seite


@pytest.mark.parametrize(
    ("q", "text"), [("", "Wonach"), ("a", "mindestens zwei"), ("%%", "Nichts")]
)
def test_leere_und_kurze_suche(c, q, text):
    _an(c, "haushalt", "finanzen", "lernen")
    assert text in c.get("/suche", params={"q": q}).text


def test_links_und_bereiche(c):
    _an(c, "astro")
    c.post(
        "/einstellungen/links",
        data={"name": "Astroforum", "adresse": "http://forum.example", "symbol": "stern"},
    )
    seite = c.get("/suche?q=ASTRO").text
    assert "http://forum.example" in seite and seite.count('href="/astro"') >= 2


def test_baustein_sucht_mit(c, caplog):
    assert "Nichts gefunden" in c.get("/suche?q=zähler").text, "ausgeschaltet"
    _an(c, "beispiel")
    seite = c.get("/suche?q=ZÄHLER").text
    assert 'href="/beispiel/zaehler"' in seite and "Zähler &lt;1&gt;" in seite
    (b,) = c.app.state.bausteine
    b.app.state.kaputt = True
    assert 'href="/beispiel/"' in c.get("/suche?q=beispiel").text, "der Rest geht weiter"
    assert "Suche im Baustein beispiel" in caplog.text
    c.app.state.bausteine = [replace(b, suche=None)]  # ein älterer Baustein kann es noch nicht
    assert "Nichts gefunden" in c.get("/suche?q=zähler").text


def test_lernen_zeigt_nur_eigenes(c):
    _an(c, "lernen")
    c.post("/lernen/themen", data={"name": "Sauerteig", "ziel": "Brot", "vorwissen": "neu"})
    with c.app.state.db.lesen() as con:
        namen = [z["name"] for z in con.execute("SELECT name, person FROM lernen_thema")]
        if namen:
            person = con.execute("SELECT person FROM lernen_thema").fetchone()[0]
            assert lernen.suchen(con, "sauer", person)
            assert not lernen.suchen(con, "sauer", person + 1)
    assert namen == ["Sauerteig"]


def test_karten_nur_aus_dem_eigenen_stapel(c):
    _an(c, "lernen")
    c.post("/lernen/themen", data={"name": "Brot", "ziel": "x", "vorwissen": "neu"})
    c.post("/lernen/themen/1/karte", data={"frage": "Hinein kommen {{c1::Mehl}} und Ösen."})
    c.post("/lernen/themen/1/karte", data={"frage": "Was ruht?", "antwort": "Der Teigling"})
    seite = c.get("/suche", params={"q": "MEHL UND ö"}).text
    assert "Hinein kommen Mehl und Ösen." in seite and 'href="/lernen/karte/1"' in seite
    assert 'href="/lernen/karte/2"' in c.get("/suche?q=teigling").text
    assert "Nichts gefunden" in c.get("/suche?q=c1::").text
    with c.app.state.db.schreiben() as con:
        assert lernen.suchen(con, "teigling", 1) and not lernen.suchen(con, "teigling", 2)
        con.execute("UPDATE lernen_stapel SET weg = 1")
        assert not lernen.suchen(con, "teigling", 1)


def test_muster():
    assert suche.muster("50 %_!") == "%50 !%!_!!%"


def test_steht_an_sammelt_alles(c):
    _an(c, "beispiel")
    seite = c.get("/teile/anstehend").text
    assert "Zähler ablesen" in seite and "/beispiel/" in seite
    assert "Zähler ablesen" not in c.get("/teile/baustein/beispiel").text


def test_steht_an_ist_leer(c):
    assert "nichts zu tun" in c.get("/teile/anstehend").text


def test_vorhanden_fragt_nicht():
    s = Speicher()
    assert s.vorhanden("x") is None
    s.holen("x", 60, lambda: [1])
    assert s.vorhanden("x") == [1]

    def kaputt():
        raise DienstFehler("aus")

    with pytest.raises(DienstFehler):
        s.holen("y", 60, kaputt)
    assert s.vorhanden("y") is None
