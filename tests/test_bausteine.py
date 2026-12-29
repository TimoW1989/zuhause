"""Bausteine laufen mit, sehen aber nur, was sie sollen."""

from fastapi.testclient import TestClient

from app.config import Settings, laden
from app.main import create_app
from tests.conftest import SCHLUESSEL, anlegen, anmelden


def test_ohne_baustein_taucht_nichts_auf(tmp_path):
    app = create_app(Settings(secret_key=SCHLUESSEL, data_dir=tmp_path))
    with TestClient(app, follow_redirects=False) as c:
        anlegen(c, "Alex", True)
        anmelden(c, "Alex")
        c.post("/einstellungen/bereiche", data={"bereich": ["beispiel", "termine"]})
        for pfad in ("/", "/einstellungen/bereiche", "/einstellungen/personen"):
            assert "eispiel" not in c.get(pfad).text
        for pfad in ("/beispiel", "/beispiel/", "/teile/baustein/beispiel"):
            assert c.get(pfad).status_code == 404


def test_namen_aus_der_umgebung():
    assert laden({"SECRET_KEY": SCHLUESSEL}).bausteine == ()
    assert laden({"SECRET_KEY": SCHLUESSEL, "BAUSTEINE": "a, b"}).bausteine == ("a", "b")


def test_erst_nach_der_auswahl_erreichbar(c):
    assert "ein Baustein zum Testen" in c.get("/einstellungen/bereiche").text
    assert c.get("/beispiel/").status_code == 404
    assert c.get("/teile/baustein/beispiel").status_code == 404
    c.post("/einstellungen/bereiche", data={"bereich": "beispiel"})
    assert "Beispiel für Alex" in c.get("/beispiel/").text
    seite = c.get("/").text
    assert 'href="/beispiel/"' in seite and "/teile/baustein/beispiel" in seite
    assert 'href="/beispiel/zugaenge"' in c.get("/einstellungen/personen").text


def test_kurze_adresse(verbunden):
    assert verbunden.get("/beispiel?ziel=//fremd").headers["location"] == "/beispiel/"


def test_kachel(verbunden):
    seite = verbunden.get("/teile/baustein/beispiel").text
    assert "120 €" in seite and 'href="/beispiel/ablesen"' in seite
    verbunden.app.state.bausteine[0].app.state.kaputt = True
    assert "gerade nicht laden" in verbunden.get("/teile/baustein/beispiel").text


def test_baustein_startet_und_endet_mit(app):
    with TestClient(app):
        assert app.state.bausteine[0].app.state.laeuft
    assert not app.state.bausteine[0].app.state.laeuft


def test_sitzung_bleibt_getrennt(verbunden):
    innen = verbunden.get("/beispiel/umgebung").json()
    assert innen["wer"]["name"] == "Alex"
    assert [m["name"] for m in innen["wer"]["menue"]] == ["Start", "Beispiel", "Einstellungen"]
    assert (innen["adresse"], innen["ordner"]) == ("http://testserver/beispiel/", "beispiel")
    assert verbunden.get("/").status_code == 200  # weiter als Alex angemeldet
    verbunden.post("/abmelden")
    assert verbunden.get("/beispiel/umgebung").json()["wer"] is None
    assert verbunden.get("/").status_code == 303


def test_entfernte_person_ist_auch_im_baustein_sofort_draussen(verbunden):
    kim = anmelden(TestClient(verbunden.app, follow_redirects=False), "Kim")
    assert "für Kim" in kim.get("/beispiel/").text
    verbunden.post("/einstellungen/personen/2/entfernen")
    assert "für niemanden" in kim.get("/beispiel/").text


def test_adresse_hinter_https(tmp_path):
    s = Settings(secret_key=SCHLUESSEL, data_dir=tmp_path, https=True, bausteine=("beispiel",))
    with TestClient(create_app(s), base_url="http://zuhause.example") as c:
        anlegen(c, "Alex", True)
        with c.app.state.db.schreiben() as con:
            con.execute("INSERT INTO einstellung VALUES ('bereiche', '[\"beispiel\"]')")
        assert c.get("/beispiel/umgebung").json()["adresse"] == "https://zuhause.example/beispiel/"
