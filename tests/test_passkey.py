"""Anmelden ohne Passwort, mit einem nachgebauten Gerät statt Face ID."""

import hashlib
import json
from base64 import urlsafe_b64encode

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from app import passkey
from tests.conftest import PASSWORT, anmelden

HOST, URSPRUNG = "testserver", "http://testserver"
ANFANG, NEU = "/einstellungen/zugang/passkey/anfang", "/einstellungen/zugang/passkey"


def b64(b: bytes) -> str:
    return urlsafe_b64encode(b).rstrip(b"=").decode()


class Geraet:
    """Erkannt, anwesend und mit einem Schlüssel wie im echten Leben."""

    def __init__(self, merkmale=0b101, ursprung=URSPRUNG, host=HOST, zaehler=0):
        self.merkmale, self.ursprung, self.host = merkmale, ursprung, host
        self.zaehler, self.kennung = zaehler, hashlib.sha256(str(id(self)).encode()).digest()
        self.schluessel = ec.generate_private_key(ec.SECP256R1())

    def _client(self, art: str, aufgabe: str) -> bytes:
        daten = {"type": art, "challenge": aufgabe, "origin": self.ursprung, "crossOrigin": False}
        return json.dumps(daten).encode()

    def _daten(self, mehr: int = 0) -> bytes:
        merkmale = bytes([self.merkmale | mehr])
        return hashlib.sha256(self.host.encode()).digest() + merkmale + self.zaehler.to_bytes(4)

    def _huelle(self, **antwort: bytes) -> dict:
        k = b64(self.kennung)
        teile = {n: b64(w) for n, w in antwort.items()}
        return {"id": k, "rawId": k, "type": "public-key", "response": teile}

    def einrichten(self, wahl: dict) -> dict:
        n = self.schluessel.public_key().public_numbers()
        cose = {1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32), -3: n.y.to_bytes(32)}
        daten = self._daten(0b1000000) + bytes(16) + len(self.kennung).to_bytes(2)
        daten += self.kennung + cbor2.dumps(cose)
        objekt = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": daten})
        client = self._client("webauthn.create", wahl["challenge"])
        return self._huelle(clientDataJSON=client, attestationObject=objekt)

    def anmelden(self, wahl: dict) -> dict:
        client, daten = self._client("webauthn.get", wahl["challenge"]), self._daten()
        signiert = daten + hashlib.sha256(client).digest()
        signatur = self.schluessel.sign(signiert, ec.ECDSA(hashes.SHA256()))
        return self._huelle(clientDataJSON=client, authenticatorData=daten, signature=signatur)


def _einrichten(c, g):
    wahl = c.post(ANFANG, json={"passwort": PASSWORT})
    assert wahl.status_code == 200, wahl.text
    return c.post(NEU, json={"antwort": g.einrichten(wahl.json())})


def _fremd(c):
    """Ein Browser ohne Anmeldung."""
    return TestClient(c.app, follow_redirects=False)


def _anmelden(c, g, **mehr):
    wahl = c.post("/login/passkey/anfang").json()
    return c.post("/login/passkey", json={"antwort": g.anmelden(wahl), "weiter": "/", **mehr})


@pytest.fixture
def g(c):
    g = Geraet()
    assert _einrichten(c, g).json() == {"ziel": "/einstellungen/zugang"}
    return g


def test_einrichten_und_anmelden(c, g):
    seite = c.get("/einstellungen/zugang").text
    assert "noch nicht benutzt" in seite and "Weiteres Gerät einrichten" in seite
    neu = _fremd(c)
    assert "Mit Face ID" in neu.get("/login").text
    r = _anmelden(neu, g, weiter="/haushalt")
    assert r.status_code == 200 and r.json() == {"ziel": "/haushalt"}
    assert "Alex</h1>" in neu.get("/").text
    assert "zuletzt benutzt am" in c.get("/einstellungen/zugang").text
    assert _anmelden(_fremd(c), g, weiter="//boese.example").json() == {"ziel": "/"}


def test_knopf_erst_wenn_jemand_etwas_eingerichtet_hat(c):
    assert "Mit Face ID" not in _fremd(c).get("/login").text


def test_wahl_verlangt_erkennung_und_verraet_nichts(c, g):
    wahl = _fremd(c).post("/login/passkey/anfang").json()
    assert wahl["userVerification"] == "required" and not wahl.get("allowCredentials")
    neu = c.post(ANFANG, json={"passwort": PASSWORT}).json()
    assert neu["authenticatorSelection"]["userVerification"] == "required"
    assert [x["id"] for x in neu["excludeCredentials"]] == [b64(g.kennung)]


def test_einrichten_nur_angemeldet_und_mit_passwort(c):
    assert _fremd(c).post(ANFANG, json={"passwort": PASSWORT}).status_code == 303
    assert _fremd(c).post(NEU, json={"antwort": {}}).status_code == 303
    r = c.post(ANFANG, json={"passwort": "falsch"})
    assert r.status_code == 422 and "Passwort ist falsch" in r.json()["fehler"]
    # ohne den ersten Schritt gibt es auch keinen zweiten
    assert (
        c.post(NEU, json={"antwort": Geraet().einrichten({"challenge": "AA"})}).status_code == 422
    )
    for _ in range(5):
        c.post(ANFANG, json={"passwort": "falsch"})
    r = c.post(ANFANG, json={"passwort": PASSWORT})
    assert r.status_code == 422 and "Zu viele" in r.json()["fehler"]


@pytest.mark.parametrize(
    "falsch",
    [
        {"merkmale": 0b001},  # anwesend, aber niemand erkannt
        {"ursprung": "https://boese.example"},
        {"host": "boese.example"},
    ],
)
def test_falsches_geraet(c, g, falsch):
    assert _einrichten(c, Geraet(**falsch)).status_code == 422
    for k, w in falsch.items():
        setattr(g, k, w)
    neu = _fremd(c)
    assert _anmelden(neu, g).status_code == 422
    assert neu.get("/").status_code == 303


def test_fremde_unterschrift(c, g):
    anderes = Geraet()
    anderes.kennung = g.kennung
    assert _anmelden(_fremd(c), anderes).status_code == 422
    assert _anmelden(_fremd(c), Geraet()).status_code == 422, "nie eingerichtet"


def test_antwort_gilt_nur_einmal_und_nur_kurz(c, g, monkeypatch):
    neu = _fremd(c)
    wahl = neu.post("/login/passkey/anfang").json()
    sitzung = dict(neu.cookies)
    daten = {"antwort": g.anmelden(wahl), "weiter": "/"}
    assert neu.post("/login/passkey", json=daten).status_code == 200
    # Mitgelesen: gleiche Antwort mit dem alten Cookie
    dieb = _fremd(c)
    dieb.cookies.update(sitzung)
    assert dieb.post("/login/passkey", json=daten).status_code == 422
    spaet = _fremd(c)
    wahl = spaet.post("/login/passkey/anfang").json()
    aufgaben = c.app.state.passkeys
    uhr = aufgaben._uhr
    monkeypatch.setattr(aufgaben, "_uhr", lambda: uhr() + passkey.GUELTIG_S + 1)
    r = spaet.post("/login/passkey", json={"antwort": g.anmelden(wahl)})
    assert r.status_code == 422


def test_anfrage_zum_anmelden_richtet_nichts_ein(c, g):
    """Sonst ließe sich die Frage nach dem Passwort umgehen."""
    wahl = c.post("/login/passkey/anfang").json()
    assert c.post(NEU, json={"antwort": Geraet().einrichten(wahl)}).status_code == 422


@pytest.mark.parametrize("antwort", [{}, {"id": 1}, {"id": "x", "response": []}, {"id": None}])
def test_unsinn(c, g, antwort):
    neu = _fremd(c)
    neu.post("/login/passkey/anfang")
    assert neu.post("/login/passkey", json={"antwort": antwort}).status_code == 422
    c.post(ANFANG, json={"passwort": PASSWORT})
    assert c.post(NEU, json={"antwort": antwort}).status_code == 422
    neu.post("/login/passkey/anfang")
    halb = {"id": b64(g.kennung), "rawId": "?", "type": "public-key", "response": {}}
    assert neu.post("/login/passkey", json={"antwort": halb}).status_code == 422


def test_kopiertes_geraet_faellt_auf(c):
    g = Geraet(zaehler=5)
    _einrichten(c, g)
    g.zaehler = 6
    assert _anmelden(_fremd(c), g).status_code == 200
    assert _anmelden(_fremd(c), g).status_code == 422


def test_fremde_herkunft(c, g):
    kopf = {"origin": "https://boese.example"}
    assert _fremd(c).post("/login/passkey/anfang", headers=kopf).status_code == 403
    assert c.post(ANFANG, json={"passwort": PASSWORT}, headers=kopf).status_code == 403


def test_entfernen_meldet_andere_geraete_ab(c, g):
    handy = _fremd(c)
    _anmelden(handy, g)
    kim = anmelden(_fremd(c), "Kim")
    weg = "/einstellungen/zugang/passkey/1/entfernen"
    assert kim.post(weg).status_code == 404, "nur eigene"
    assert "noch nicht" not in kim.get("/einstellungen/zugang").text
    assert c.post(weg).status_code == 303
    assert c.get("/").status_code == 200 and handy.get("/").status_code == 303
    assert _anmelden(handy, g).status_code == 422
    assert kim.get("/").status_code == 200


def test_mit_der_person_geht_auch_ihr_schluessel(c):
    kim, g = anmelden(_fremd(c), "Kim"), Geraet()
    _einrichten(kim, g)
    c.post("/einstellungen/personen/2/entfernen")
    assert _anmelden(_fremd(c), g).status_code == 422


def test_schluessel_zaehlt_als_passwort_fuer_die_finanzen(c, g):
    c.post("/einstellungen/bereiche", data={"bereich": ["finanzen"]})
    neu = _fremd(c)
    _anmelden(neu, g)
    assert neu.get("/finanzen").status_code == 200


def test_geraetename():
    assert passkey.geraetename("Mozilla/5.0 (iPhone; CPU iPhone OS)") == "iPhone"
    assert passkey.geraetename("Mozilla/5.0 (Linux; Android 16)") == "Android"
    assert passkey.geraetename("") == "Gerät"


def test_neues_passwort_macht_alle_geraete_ungueltig(c, g):
    neu = "vier ganz andere Wörter"
    daten = {"bisher": PASSWORT, "passwort": neu, "wiederholung": neu}
    assert c.post("/einstellungen/zugang", data=daten).status_code == 303
    assert "bitte neu einrichten" in c.get("/einstellungen/zugang").text
    assert _anmelden(_fremd(c), g).status_code == 422


def test_viele_anfragen_verdraengen_kein_einrichten():
    aufgaben = passkey.Aufgaben()
    k, aufgabe = aufgaben.neu("neu-1")
    for _ in range(1100):
        aufgaben.neu("login")
    assert aufgaben.einloesen(k, "neu-1") == aufgabe
    assert sum(map(len, aufgaben._toepfe.values())) == 1000


def test_kaputtes_zeichen(c, g):
    neu = _fremd(c)
    neu.post("/login/passkey/anfang")
    kopf = {"content-type": "application/json"}
    r = neu.post("/login/passkey", content=rb'{"antwort": {"id": "\ud800"}}', headers=kopf)
    assert r.status_code == 422
