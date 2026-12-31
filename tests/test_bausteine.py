"""Bausteine laufen mit, sehen aber nur, was sie sollen."""

from fastapi.testclient import TestClient

from app.config import Settings, laden
from app.main import create_app
from tests.attrappen import HA, TOKEN
from tests.conftest import PASSWORT, SCHLUESSEL, anlegen, anmelden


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
    assert "Nur Beispiel ansehen" in c.get("/einstellungen/personen").text


def test_kurze_adresse(verbunden):
    assert verbunden.get("/beispiel?ziel=//fremd").headers["location"] == "/beispiel/"


def test_kachel(verbunden):
    seite = verbunden.get("/teile/baustein/beispiel").text
    assert "120 €" in seite
    assert 'href="/beispiel/ablesen"' in verbunden.get("/teile/anstehend").text
    verbunden.app.state.speicher.leeren()
    verbunden.app.state.bausteine[0].app.state.kaputt = True
    assert "gerade nicht laden" in verbunden.get("/teile/baustein/beispiel").text
    assert "ablesen" not in verbunden.get("/teile/anstehend").text


def test_baustein_startet_und_endet_mit(app):
    with TestClient(app):
        assert app.state.bausteine[0].app.state.laeuft
    assert not app.state.bausteine[0].app.state.laeuft


def test_sitzung_bleibt_getrennt(verbunden):
    innen = verbunden.get("/beispiel/umgebung").json()
    assert innen["wer"]["name"] == "Alex"
    assert innen["wer"]["verwalter"] is True
    assert [m["name"] for m in innen["wer"]["menue"]] == [
        "Start",
        "Beispiel",
        "Eintragen",
        "Einstellungen",
        "Alles",
    ]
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


def test_leser_verwalten(verbunden):
    c, daten = verbunden, {"bereich": "beispiel", "name": "Gast"}
    r = c.post("/einstellungen/ansehen", data={**daten, "name": " "})
    assert r.status_code == 422 and r.text.count("Bitte einen Namen eingeben.") == 1
    seite = c.post("/einstellungen/ansehen", data=daten).headers["location"]
    assert seite == "/einstellungen/ansehen/beispiel/1"
    assert 'value="http://testserver/beispiel/ansehen/1-0"' in c.get(seite).text
    assert f'href="{seite}"' in c.get("/einstellungen/personen").text

    kim = anmelden(TestClient(c.app, follow_redirects=False), "Kim")
    fremd = TestClient(c.app, follow_redirects=False)
    for pfad in ("/einstellungen/ansehen", f"{seite}/erneuern", f"{seite}/entfernen"):
        assert kim.post(pfad, data=daten).status_code == 403
        assert fremd.post(pfad, data=daten).status_code == 303
    assert kim.get(seite).status_code == 403

    c.post(f"{seite}/erneuern")
    assert "/ansehen/1-1" in c.get(seite).text
    assert c.post(f"{seite}/entfernen").headers["location"] == "/einstellungen/personen"
    for r in (c.get(seite), c.post(f"{seite}/erneuern"), c.get("/einstellungen/ansehen/nix/1")):
        assert r.status_code == 404
    c.post("/einstellungen/bereiche", data={"bereich": "termine"})
    assert c.post("/einstellungen/ansehen", data=daten).status_code == 404


def test_verbindung_kommt_im_baustein_an(verbunden):
    assert verbunden.get("/einstellungen/verbindungen").text.count(">Home Assistant<") == 1
    gemeldet = verbunden.app.state.bausteine[0].app.state.verbunden
    assert gemeldet == [(HA, TOKEN)]  # Immich geht den Baustein nichts an
    verbunden.post("/einstellungen/verbindungen/homeassistant/trennen")
    assert gemeldet[-1] is None


def test_leselink_hinter_https(tmp_path):
    s = Settings(secret_key=SCHLUESSEL, data_dir=tmp_path, https=True, bausteine=("beispiel",))
    with TestClient(create_app(s), base_url="https://zuhause.example") as c:
        anlegen(c, "Alex", True)
        c.post("/login", data={"name": "Alex", "passwort": PASSWORT})
        c.post("/einstellungen/bereiche", data={"bereich": "beispiel"})
        r = c.post("/einstellungen/ansehen", data={"bereich": "beispiel", "name": "Gast"})
        assert "https://zuhause.example/beispiel/ansehen/1-0" in r.text
