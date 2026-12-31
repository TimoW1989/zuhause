"""Der Raum als Blatt über der Leiste."""

import pytest

HTMX = {"HX-Request": "true"}


@pytest.fixture
def m(c):
    bereiche = ["haushalt", "essen", "finanzen", "dokumente", "projekte", "lernen"]
    c.post("/einstellungen/bereiche", data={"bereich": bereiche})
    return c


def _bereich(c, name="Küche"):
    r = c.post("/haushalt/bereiche", data={"name": name}, follow_redirects=False)
    return r.headers["location"]


def test_blatt_zeigt_den_raum_und_nimmt_aufgaben_an(m):
    seite = _bereich(m)
    blatt = m.get(f"/teile{seite}")
    assert blatt.status_code == 200 and "Küche" in blatt.text and "<html" not in blatt.text
    daten = {"aufgaben": "Spüle <b>putzen</b>", "takt": "1-wochen"}
    r = m.post(f"{seite}/dazu", data=daten, headers=HTMX)
    assert "Spüle &lt;b&gt;putzen" in r.text and 'id="bereich-aufgaben"' in r.text
    assert "Spüle" in m.get(seite).text


def test_blatt_nennt_fehler_und_behaelt_die_liste(m):
    seite = _bereich(m)
    m.post(f"{seite}/dazu", data={"aufgaben": "Spüle", "takt": "ohne"}, headers=HTMX)
    r = m.post(f"{seite}/dazu", data={"aufgaben": " ", "takt": "ohne"}, headers=HTMX)
    assert r.status_code == 200 and 'role="alert"' in r.text and "Spüle" in r.text
    ohne_js = m.post(f"{seite}/dazu", data={"aufgaben": ""}, follow_redirects=False)
    assert ohne_js.status_code == 303 and ohne_js.headers["location"] == seite


def test_blatt_gibt_es_nur_fuer_vorhandene_raeume(m):
    assert m.get("/teile/haushalt/bereiche/99").status_code == 404
    assert m.post("/haushalt/bereiche/99/dazu", data={"aufgaben": "x"}).status_code == 404
    assert m.get("/teile/haushalt/bereiche/0").status_code == 200


def test_pause_aus_dem_blatt_fuehrt_zurueck_zur_uebersicht(m):
    seite, zurueck = _bereich(m), "/haushalt?ansicht=bereiche"
    r = m.post(f"{seite}/pause", data={"zurueck": zurueck}, follow_redirects=False)
    assert r.headers["location"] == zurueck
    fremd = {"zurueck": "https://boese.example", "ende": "1"}
    r = m.post(f"{seite}/pause", data=fremd, follow_redirects=False)
    assert "boese" not in r.headers["location"]
