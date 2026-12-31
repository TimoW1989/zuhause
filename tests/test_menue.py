"""Menü: Unten am Handy stehen Start, zwei Bereiche, „Eintragen“ und „Alles“."""

import re
from types import SimpleNamespace

import pytest

from app import einstellungen
from app.routes.menue import EINTRAGEN, UNTERSEITEN
from app.web import heute, menue
from tests.attrappen import HA, TOKEN
from tests.conftest import PASSWORT, anmelden

ALLE = ["haushalt", "essen", "finanzen", "dokumente", "projekte", "lernen", "astro"]


def _bausteine(n):
    return [
        SimpleNamespace(kennung=f"b{i}", name=f"B{i}", basis=f"/b{i}", symbol="haus")
        for i in range(n)
    ]


def _handy(m):
    return [p["name"] for p in m if p["klasse"] not in ("nur-gross", "ab-ipad", "nur-klein")] + [
        p["name"] for p in m if p["klasse"] == "nur-klein"
    ]


def _pc(m):
    return [p["name"] for p in m if not p["klasse"].startswith(("nur-klein", "nur-unten"))]


@pytest.fixture
def m(c):
    c.post("/einstellungen/bereiche", data={"bereich": [*ALLE, "beispiel"]})
    return c


def test_leiste_unten_hat_immer_dieselbe_form():
    m = menue(["b0", *ALLE], _bausteine(1))
    assert _handy(m) == ["Start", "Haushalt", "Eintragen", "Essen", "Alles"]
    assert _pc(m)[:3] == ["Start", "Haushalt", "Essen"] and _pc(m)[-2:] == ["B0", "Einstellungen"]
    quer = [p["name"] for p in m if p["klasse"] in ("", "ab-ipad", "nur-klein")]
    assert quer == ["Start", "Haushalt", "Essen", "Finanzen", "Alles"]


def test_eigene_wahl_steht_unten_in_der_reihenfolge_des_menues():
    m = menue(ALLE, [], ["lernen", "finanzen"])
    assert _handy(m) == ["Start", "Finanzen", "Eintragen", "Lernen", "Alles"]
    # Ausgeschaltetes rückt nach
    assert _handy(menue(["haushalt", "essen"], [], ["lernen", "essen"])) == [
        "Start",
        "Haushalt",
        "Eintragen",
        "Essen",
        "Alles",
    ]


@pytest.mark.parametrize("n", [0, 1, 3])
def test_wenige_bereiche(n):
    m = menue([f"b{i}" for i in range(n)], _bausteine(n))
    assert _pc(m) == ["Start", *(f"B{i}" for i in range(n)), "Einstellungen"]
    assert "Eintragen" in _handy(m) and _handy(m)[-1] == "Alles"


# --- Alles -------------------------------------------------------------------------------------


def test_alles_nennt_jeden_bereich_mit_seinen_seiten(m):
    seite = m.get("/mehr").text
    ziele = {z for u in UNTERSEITEN.values() for _, z in u}
    assert set(UNTERSEITEN) == set(ALLE)
    for z in (*ziele, "/beispiel/", "/einstellungen"):
        assert f'href="{z}"' in seite, z
    for z in set(re.findall(r'href="(/[^"]*)"', seite)):
        assert m.get(z, follow_redirects=True).status_code == 200, z
    m.post("/einstellungen/bereiche", data={"bereich": ["haushalt"]})
    assert "/finanzen" not in m.get("/mehr").text


def test_alles_zeigt_den_stand(m):
    assert "Heute ist nichts dran" in m.get("/mehr").text
    daten = {"name": "Bad putzen", "faellig": heute().isoformat(), "anzahl": "1"}
    m.post("/haushalt/neu", data=daten | {"einheit": "wochen"})
    assert "1 heute" in m.get("/mehr").text


def test_reiter_im_bereich_sind_dieselben(m):
    for kennung, seiten in UNTERSEITEN.items():
        # Ohne Paperless hat die Übersicht der Dokumente noch keine Reiter
        pfad = "/dokumente/regeln" if kennung == "dokumente" else f"/{kennung}"
        reihe = re.search(r'<nav class="[^"]*reiter".*?</nav>', m.get(pfad).text, re.S)
        ziele = re.findall(r'href="([^"]+)"', reihe.group())
        assert ziele == [z for _, z in seiten], kennung


# --- Eintragen ---------------------------------------------------------------------------------


def _wahl(c):
    return dict(re.findall(r'<a href="([^"]+)".*?<strong>(\w+)</strong>', c.get("/eintragen").text))


def test_eintragen_kennt_nur_seiten_die_es_gibt(m):
    wahl = _wahl(m)
    assert list(wahl.values()) == [name for name, *_ in EINTRAGEN]
    for z in wahl:
        assert m.get(z, follow_redirects=True).status_code == 200, z
    m.post("/einstellungen/bereiche", data={"bereich": ["essen"]})
    assert list(_wahl(m).values()) == ["Rezept"]


def test_eintragen_braucht_eine_anmeldung(m):
    m.cookies.clear()
    for pfad in ("/eintragen", "/teile/eintragen", "/mehr"):
        assert m.get(pfad).status_code == 303


def test_ausgabe_gleich_hier_aber_nie_vorbei_an_der_passwortfrage(m):
    m.post("/einstellungen/finanzen-nachfrage", data={"passwort": PASSWORT})
    assert 'name="betrag"' in m.get("/eintragen?was=ausgabe").text
    m.post("/einstellungen/finanzen-nachfrage", data={"an": "true"})
    assert 'name="betrag"' not in m.get("/teile/eintragen").text
    assert "/finanzen/budget" in _wahl(m)
    seite = m.get("/eintragen?was=ausgabe").text
    assert 'name="betrag"' not in seite and "Was möchtest du eintragen?" in seite


def test_einkauf_gleich_hier_mit_der_zuletzt_benutzten_liste_vorn(m):
    assert 'name="artikel"' not in m.get("/teile/eintragen").text
    daten = {"adresse": HA, "schluessel": TOKEN}
    assert m.post("/einstellungen/verbindungen/homeassistant", data=daten).status_code == 303
    listen = [{"kennung": "todo.a", "name": "Markt"}, {"kennung": "todo.b", "name": "<b>"}]
    with m.app.state.db.schreiben() as con:
        einstellungen.setzen(con, "haushalt_einkauf", {"listen": listen})
        einstellungen.setzen(con, "haushalt_einkauf_zuletzt", "todo.b")
    text = m.get("/teile/eintragen").text
    assert text.index("todo.b") < text.index("todo.a") and "&lt;b&gt;" in text


# --- Startseite und Leiste ---------------------------------------------------------------------


def test_jede_person_waehlt_fuer_sich(m):
    daten = {"links": "beispiel", "rechts": "lernen", "kachel": ["essen", "erfunden"]}
    assert m.post("/einstellungen/start", data=daten).status_code == 303
    leiste = re.search(r'<ul class="zuhause-punkte">.*?</ul>', m.get("/").text, re.S).group()
    assert re.findall(r'<li><a href="([^"]+)"', leiste) == ["/", "/lernen", "/beispiel/"]
    seite = m.get("/").text
    assert 'hx-get="/teile/essen"' in seite and 'hx-get="/teile/lernen"' not in seite
    assert "/teile/baustein/beispiel" not in seite
    text = m.get("/einstellungen/start").text
    assert '<option value="lernen" selected' in text and '<option value="beispiel" selected' in text
    with m.app.state.db.lesen() as con:
        assert einstellungen.startwahl(con, 2) == {"unten": [], "aus": []}


def test_zugang_loeschen_nimmt_die_eigene_wahl_mit(m):
    with m.app.state.db.schreiben() as con:
        einstellungen.setzen(con, "start_2", {"unten": ["lernen"]})
    m.post("/einstellungen/personen/2/entfernen")
    with m.app.state.db.lesen() as con:
        assert einstellungen.lesen(con, "start_2") is None


# --- Einstellungen -----------------------------------------------------------------------------


def test_einstellungen_nennen_alles_mit_stand(verbunden):
    c = verbunden
    c.post("/einstellungen/bereiche", data={"bereich": [*ALLE, "termine", "foto"]})
    seite = c.get("/einstellungen").text
    for z in set(re.findall(r'href="(/[^"#]*)', seite)):
        assert c.get(z, follow_redirects=True).status_code == 200, z
    assert "/verbindungen/immich/stand" in seite and "/verbindungen/paperless/stand" not in seite
    assert seite.count(">nicht verbunden<") == 2  # Paperless und Sprachmodell
    for ziel in ("/einstellungen/astro", "/dokumente/regeln", "/haushalt/nachricht"):
        assert f'href="{ziel}"' in seite


def test_einstellungen_ohne_verwaltung(m):
    seite = anmelden(m, "Kim").get("/einstellungen").text
    assert "Verbindungen" not in seite and "/einstellungen/personen" not in seite
    assert "/einstellungen/zugang" in seite and "/einstellungen/start" in seite


def test_gespeicherter_schluessel_sieht_nicht_nach_fehlt_aus(verbunden):
    seite = verbunden.get("/einstellungen/verbindungen/immich").text
    assert "Ist gespeichert" in seite and "Ersetzen" in seite and TOKEN not in seite
    feld = re.search(r'<input id="immich-schluessel"[^>]*>', seite).group()
    assert "required" not in feld and "value" not in feld
    verbunden.post("/einstellungen/verbindungen/immich/trennen")
    seite = verbunden.get("/einstellungen/verbindungen/immich").text
    assert "Ist gespeichert" not in seite
    assert "required" in re.search(r'<input id="immich-schluessel"[^>]*>', seite).group()
