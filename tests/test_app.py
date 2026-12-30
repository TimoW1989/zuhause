"""Einrichtung, Anmeldung, Rechte und Grundschutz."""

import json
import sqlite3
import sys
from base64 import b64encode

import pytest
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner

from app import personen
from app.config import KonfigurationsFehler, Settings, laden
from app.db import MIGRATIONEN, Datenbank
from app.web import SITZUNG, sicheres_ziel
from tests.conftest import PASSWORT, SCHLUESSEL, anlegen, anmelden


def test_health(leer):
    antwort = leer.get("/health")
    assert (antwort.status_code, antwort.json()) == (200, {"status": "ok"})


def test_schutz_kopfzeilen(c):
    antwort = c.get("/")
    assert "frame-ancestors 'none'" in antwort.headers["content-security-policy"]
    assert antwort.headers["x-content-type-options"] == "nosniff"
    assert antwort.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("pfad", ["/docs", "/redoc", "/openapi.json"])
def test_keine_schnittstellen_beschreibung_nach_aussen(leer, pfad):
    assert leer.get(pfad).status_code == 404


@pytest.mark.parametrize("wert", ["", "   ", "zu-kurz"])
def test_ohne_brauchbaren_schluessel_kein_start(wert):
    with pytest.raises(KonfigurationsFehler):
        laden({"SECRET_KEY": wert})


def test_einstellungen_aus_der_umgebung():
    s = laden({"SECRET_KEY": SCHLUESSEL, "HTTPS": "1", "DATA_DIR": "x"})
    assert SCHLUESSEL not in repr(s)
    assert s.https and s.db_pfad.parts == ("x", "zuhause.sqlite3")


# --- Einrichtung -------------------------------------------------------------------------------


def _erster(c, code, name="Alex", passwort=PASSWORT):
    return c.post(
        "/einrichten",
        data={"code": code, "name": name, "passwort": passwort, "wiederholung": passwort},
    )


def test_einrichtung_fuehrt_durch_alle_schritte(leer, capsys):
    assert leer.get("/").headers["location"] == "/einrichten"
    assert leer.get("/login").headers["location"] == "/einrichten"
    r = _erster(leer, leer.app.state.einmalcode)
    assert r.headers["location"] == "/einstellungen/personen"
    seite = leer.get("/einstellungen/personen").text
    assert "Zuhause einrichten" in seite and 'href="/einstellungen/bereiche"' in seite
    r = leer.post("/einstellungen/bereiche", data={"bereich": ["foto", "erfunden"]})
    assert r.headers["location"] == "/einstellungen/verbindungen"
    seite = leer.get("/einstellungen/verbindungen").text
    assert "Immich" in seite and "Home Assistant" not in seite
    assert "Einrichtung abschließen" in leer.get("/einstellungen/links").text
    assert leer.post("/einstellungen/fertig").headers["location"] == "/"
    assert "Alles eingerichtet" in leer.get("/").text
    assert "Zuhause einrichten" not in leer.get("/einstellungen/personen").text


def test_einrichtung_nur_mit_einmalcode_und_nur_einmal(leer):
    for _ in range(5):
        assert _erster(leer, "falsch").status_code == 422
    assert "Zu viele Fehlversuche" in _erster(leer, leer.app.state.einmalcode).text
    leer.app.state.bremse.erfolg("einrichten")
    assert _erster(leer, leer.app.state.einmalcode, passwort="kurz").status_code == 422
    assert _erster(leer, leer.app.state.einmalcode).status_code == 303
    leer.cookies.clear()
    assert _erster(leer, leer.app.state.einmalcode, "Eva").headers["location"] == "/login"
    assert leer.get("/einrichten").headers["location"] == "/login"


def test_einmalcode_steht_im_protokoll_bis_es_jemanden_gibt(app, capsys):
    with TestClient(app) as c:
        assert app.state.einmalcode in capsys.readouterr().out
        anlegen(c, "Alex", True)
    with TestClient(app):
        assert app.state.einmalcode not in capsys.readouterr().out


# --- Anmeldung ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "pfad",
    [
        "/",
        "/teile/woche",
        "/teile/foto",
        "/teile/baustein/beispiel",
        "/foto/x",
        "/einstellungen/personen",
        "/einstellungen/bereiche",
        "/einstellungen/verbindungen",
        "/einstellungen/links",
        "/einstellungen/zugang",
    ],
)
def test_ohne_anmeldung_sieht_man_nichts(leer, pfad):
    anlegen(leer, "Alex", True)
    assert leer.get(pfad).headers["location"].startswith("/login")
    assert leer.get(pfad, headers={"HX-Request": "true"}).headers["hx-redirect"] == "/login"


def test_anmelden_fuehrt_zur_gewuenschten_seite(leer):
    anlegen(leer, "Alex", True)
    ziel = leer.get("/einstellungen/links?a=1").headers["location"]
    assert ziel == "/login?weiter=/einstellungen/links%3Fa%3D1"
    assert 'value="/einstellungen/links?a=1"' in leer.get(ziel).text
    r = leer.post("/login", data={"name": " ALEX ", "passwort": PASSWORT, "weiter": "/x"})
    assert r.headers["location"] == "/x"
    assert "Max-Age=15552000" in r.headers["set-cookie"]
    assert leer.get("/login").headers["location"] == "/"


@pytest.mark.parametrize("ziel", ["", "//fremd", "https://fremd", "/\\fremd", "/\n/fremd", None])
def test_nie_auf_fremde_seiten(ziel):
    assert sicheres_ziel(ziel) == "/"


def test_falsches_passwort_und_bremse(leer):
    anlegen(leer, "Alex", True)
    for name in ("Alex", "Niemand"):
        for _ in range(5):
            r = leer.post("/login", data={"name": name, "passwort": "falsch"})
            assert "Name oder Passwort ist falsch" in r.text
        assert "Zu viele" in leer.post("/login", data={"name": name, "passwort": PASSWORT}).text


def test_bremse_loest_sich_nach_einer_minute():
    uhr = [0.0]
    b = personen.Bremse(versuche=2, uhr=lambda: uhr[0])
    b.fehlversuch("a")
    b.fehlversuch("A ")
    assert b.gesperrt("a")
    uhr[0] = 61
    assert not b.gesperrt("a")
    b.fehlversuch("a")
    assert not b.gesperrt("a")


def test_formular_von_fremder_seite(c):
    fremd = {"Origin": "https://fremd.example"}
    assert c.post("/abmelden", headers=fremd).status_code == 403
    assert c.post("/einstellungen/links", headers=fremd).status_code == 403
    assert c.get("/").status_code == 200


def test_abmelden(c):
    assert c.post("/abmelden").headers["location"] == "/login"
    assert c.get("/").status_code == 303


def _mit(c, keks: str, pfad: str = "/"):
    """Ein anderes Gerät, das nur dieses Cookie hat."""
    c.cookies.clear()
    return c.get(pfad, headers={"Cookie": f"{SITZUNG}={keks}"})


def _altes_cookie(c) -> str:
    """So sah eine Anmeldung aus, bevor es Kennungen je Gerät gab."""
    with c.app.state.db.lesen() as con:
        werte = {"person": 1, "sitzung": personen.holen(con, 1).sitzung, "finanzen": 1}
    inhalt = b64encode(json.dumps(werte).encode())
    return TimestampSigner(SCHLUESSEL).sign(inhalt).decode()


def test_abmelden_beendet_auch_kopien_aber_kein_anderes_geraet(c):
    c.post("/einstellungen/bereiche", data={"bereich": ["beispiel"]})
    kopie = c.cookies[SITZUNG]
    c.cookies.clear()
    anderes = anmelden(c, "Alex").cookies[SITZUNG]
    assert _mit(c, kopie).status_code == _mit(c, anderes).status_code == 200
    c.cookies.clear()
    c.post("/abmelden", headers={"Cookie": f"{SITZUNG}={kopie}"})
    assert _mit(c, kopie).status_code == 303
    assert _mit(c, kopie, "/beispiel/umgebung").json()["wer"] is None, "auch im Baustein"
    assert _mit(c, anderes).status_code == 200
    assert _mit(c, anderes, "/beispiel/umgebung").json()["wer"]["name"] == "Alex"


def test_bestehende_anmeldung_ueberlebt_das_update(c):
    alt = _altes_cookie(c)
    r = _mit(c, alt)
    assert r.status_code == 200
    neu = r.cookies[SITZUNG]
    c.cookies.clear()
    c.post("/abmelden", headers={"Cookie": f"{SITZUNG}={neu}"})
    assert _mit(c, neu).status_code == 303
    assert _mit(c, alt).status_code == 303, "auch das Cookie von vor dem Update"


def test_abmelden_ohne_anmeldung(leer):
    anlegen(leer, "Alex", True)
    assert leer.post("/abmelden").status_code == 303


def test_abmelden_steht_auch_unter_mehr(c):
    for pfad in ("/mehr", "/teile/menue", "/einstellungen/zugang"):
        assert 'action="/abmelden"' in c.get(pfad).text


def test_anmeldung_erklaert_den_leselink(c):
    c.cookies.clear()
    assert "persönlichen Link" not in c.get("/login?weiter=/lernen").text
    assert "für „Beispiel“" in c.get("/login?weiter=/beispiel/ansicht").text


# --- Personen ----------------------------------------------------------------------------------


def test_nur_verwalter_verwalten(c):
    anmelden(c, "Kim")
    for pfad in ("personen", "bereiche", "verbindungen"):
        assert c.get(f"/einstellungen/{pfad}").status_code == 403
        assert c.post(f"/einstellungen/{pfad}").status_code in (403, 405)
    assert c.post("/einstellungen/personen/1/entfernen").status_code == 403
    assert c.get("/einstellungen").headers["location"] == "/einstellungen/links"
    seite = c.get("/einstellungen/links").text
    assert "/einstellungen/zugang" in seite and "/einstellungen/personen" not in seite


def test_person_anlegen_und_entfernen(c, app):
    neu = {"name": "Robin", "passwort": PASSWORT, "wiederholung": PASSWORT}
    assert c.post("/einstellungen/personen", data=neu).status_code == 303
    r = c.post("/einstellungen/personen", data=neu)
    assert r.status_code == 422 and "gibt es schon" in r.text
    with TestClient(app, follow_redirects=False) as anderes_geraet:
        anmelden(anderes_geraet, "Robin")
        assert anderes_geraet.get("/").status_code == 200
        c.post("/einstellungen/personen/3/entfernen")
        assert anderes_geraet.get("/").status_code == 303
    assert c.post("/einstellungen/personen/3/entfernen").status_code == 404
    c.post("/einstellungen/personen/1/entfernen")
    assert "eigene Zugang lässt sich nicht" in c.get("/einstellungen/personen").text


@pytest.mark.parametrize(
    ("name", "passwort", "wiederholung"),
    [
        ("", PASSWORT, PASSWORT),
        ("x" * 61, PASSWORT, PASSWORT),
        ("Robin", "kurz", "kurz"),
        ("Robin", "x" * 201, "x" * 201),
        ("Langername", "langername", "langername"),
        ("Robin", PASSWORT, "anders"),
    ],
)
def test_unbrauchbare_eingaben(c, name, passwort, wiederholung):
    daten = {"name": name, "passwort": passwort, "wiederholung": wiederholung}
    assert c.post("/einstellungen/personen", data=daten).status_code == 422


def test_eigenes_passwort_aendern_meldet_andere_geraete_ab(c, app):
    neu = "ganz neues passwort"
    daten = {"bisher": "falsch", "passwort": neu, "wiederholung": neu}
    assert c.post("/einstellungen/zugang", data=daten).status_code == 422
    with TestClient(app, follow_redirects=False) as anderes_geraet:
        anmelden(anderes_geraet, "Alex")
        r = c.post("/einstellungen/zugang", data={**daten, "bisher": PASSWORT})
        assert r.status_code == 303
        assert anderes_geraet.get("/").status_code == 303
    assert "Andere Geräte sind abgemeldet" in c.get("/einstellungen/zugang").text


def test_schreibweise_des_namens(c):
    c.post("/einstellungen/zugang/name", data={"name": " ALEX "})
    assert "ALEX</h1>" in c.get("/").text
    c.post("/einstellungen/zugang/name", data={"name": "Kim"})
    assert "nur die Schreibweise" in c.get("/einstellungen/zugang").text
    assert "ALEX</h1>" in c.get("/").text


def test_notweg_auf_dem_server(c, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("SECRET_KEY", SCHLUESSEL)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr("getpass.getpass", lambda _: "neu vom server")
    monkeypatch.setattr(sys, "argv", ["x", "niemand"])
    assert personen.main() == 1
    assert "Alex, Kim" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["x", "alex"])
    assert personen.main() == 0
    assert c.get("/").status_code == 303


# --- Datenbank ---------------------------------------------------------------------------------


def test_datenbank_neuer_als_die_app(tmp_path):
    db = Datenbank(tmp_path / "x.sqlite3")
    db.migrieren()
    db.migrieren()
    with db.lesen() as con:
        con.execute(f"PRAGMA user_version = {len(MIGRATIONEN) + 1}")
    with pytest.raises(RuntimeError):
        db.migrieren()


def test_fehler_beim_schreiben_laesst_nichts_halbes_zurueck(tmp_path):
    db = Datenbank(tmp_path / "x.sqlite3")
    db.migrieren()
    with pytest.raises(sqlite3.IntegrityError), db.schreiben() as con:
        con.execute("INSERT INTO einstellung VALUES ('a', '1')")
        con.execute("INSERT INTO einstellung VALUES ('a', '2')")
    with db.lesen() as con:
        assert con.execute("SELECT COUNT(*) FROM einstellung").fetchone()[0] == 0


def test_https_cookie(tmp_path):
    from app.main import create_app

    app = create_app(Settings(secret_key=SCHLUESSEL, data_dir=tmp_path, https=True))
    with TestClient(app, base_url="https://testserver", follow_redirects=False) as c:
        anlegen(c, "Alex", True)
        r = c.post("/login", data={"name": "Alex", "passwort": PASSWORT})
        assert "; secure" in r.headers["set-cookie"]
