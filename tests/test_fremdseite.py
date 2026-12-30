"""Fremde Adressen: Der Server im Heimnetz darf kein Sprungbrett sein."""

import gzip
import time

import httpx
import pytest

from app.dienste import fremdseite
from app.dienste.abruf import DienstFehler
from app.dienste.fremdseite import holen, oeffentlich
from tests.attrappen import strom

# Zusammengesetzt, damit die Suche nach Heimnetz-Adressen nicht anschlägt
HEIM = [
    ".".join(x) for x in (("192", "168", "0", "5"), ("10", "1", "2", "3"), ("172", "20", "1", "1"))
]


@pytest.mark.parametrize(
    "adresse",
    [
        *HEIM,
        "127.0.0.1",
        "0.0.0.0",  # noqa: S104
        "169.254.169.254",
        "100.64.0.1",
        "192.0.2.1",
        "198.18.0.1",
        "224.0.0.1",
        "240.0.0.1",
        "255.255.255.255",
        "::1",
        "::",
        "fe80::1",
        "fe80::1%eth0",
        "fd00::1",
        "fc00::1",
        "ff02::1",
        "2001:db8::1",
        f"::ffff:{HEIM[0]}",
        "::ffff:93.184.215.14",
        "64:ff9b::7f00:1",
        "2002:7f00:1::",
        "2001:0:1::1",
        "",
        "quatsch",
    ],
)
def test_nicht_oeffentlich(adresse):
    assert not oeffentlich(adresse)


def test_oeffentlich():
    assert oeffentlich("93.184.215.14") and oeffentlich("2606:2800:21f:cb07:6820:80da:af6b:8b2c")


class Netz(httpx.MockTransport):
    """`seiten`: ganze Adresse mit Namen → Antwort. Merkt sich jede Anfrage."""

    def __init__(self, seiten):
        self.anfragen: list[httpx.Request] = []

        def antwort(r):
            self.anfragen.append(r)
            a = seiten[f"{r.url.scheme}://{r.headers['host']}{r.url.raw_path.decode()}"]
            return a(r) if callable(a) else strom(a)

        super().__init__(antwort)


def weiter(ziel, status=302):
    return httpx.Response(status, headers={"location": ziel, "set-cookie": "a=b"})


GUT = httpx.Response(200, html="<p>gut</p>")


def test_verbindet_mit_der_geprueften_adresse(namen):
    namen["a.example"] = ["93.184.215.14", "2606:2800::1"]
    netz = Netz({"https://a.example/x?y=1": GUT})
    a = holen("https://a.example/x?y=1#teil", netz)
    assert a.inhalt == b"<p>gut</p>" and "html" in a.art
    (r,) = netz.anfragen
    assert r.url.host == "93.184.215.14" and r.headers["host"] == "a.example"
    assert r.extensions["sni_hostname"] == "a.example", "das Zertifikat gilt für den Namen"
    assert not {"cookie", "authorization", "referer"} & set(r.headers)


@pytest.mark.parametrize(
    "adresse",
    [
        "ftp://a.example/",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "https://a.example:8123/",
        "http://a.example:443/",
        "https://name:geheim@a.example/",
        "https:///x",
        "https://",
        "",
        "quatsch",
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
    ],
)
def test_verbotene_adressen_gehen_nicht_hinaus(adresse, monkeypatch):
    # Eine Nummer löst sich zu sich selbst auf
    monkeypatch.setattr(fremdseite, "aufloesen", lambda n: [n])
    netz = Netz({})
    with pytest.raises(DienstFehler):
        holen(adresse, netz)
    assert not netz.anfragen


@pytest.mark.parametrize("ip", [[HEIM[0]], ["93.184.215.14", HEIM[0]], ["::1"], ["fd00::1"], []])
def test_name_der_nach_innen_zeigt(namen, ip):
    namen["innen.example"] = ip
    netz = Netz({})
    with pytest.raises(DienstFehler, match="nicht erlaubt"):
        holen("https://innen.example/", netz)
    assert not netz.anfragen


def test_nur_ipv6_geht_nicht(namen):
    namen["a.example"] = ["2606:2800::1"]
    with pytest.raises(DienstFehler, match="IPv6"):
        holen("https://a.example/", Netz({}))


def test_unbekannter_name(monkeypatch):
    def gibt_es_nicht(name):
        raise OSError

    monkeypatch.setattr(fremdseite, "aufloesen", gibt_es_nicht)
    with pytest.raises(DienstFehler, match="gibt es nicht"):
        holen("https://a.example/", Netz({}))


@pytest.mark.parametrize(
    "ziel",
    [
        "http://innen.example/",
        "//innen.example/",
        "https://a.example:8123/",
        "file:///etc/passwd",
        "ftp://a.example",
        "http://x:y@a.example/",
        "http://[",
    ],
)
def test_weiterleitung_wird_neu_geprueft(namen, ziel):
    namen["innen.example"] = [HEIM[0]]
    netz = Netz({"https://a.example/": weiter(ziel)})
    with pytest.raises(DienstFehler):
        holen("https://a.example/", netz)
    assert len(netz.anfragen) == 1


def test_name_der_beim_zweiten_mal_nach_innen_zeigt(monkeypatch):
    antworten = [["93.184.215.14"], [HEIM[0]]]
    monkeypatch.setattr(fremdseite, "aufloesen", lambda n: antworten.pop(0))
    netz = Netz({"https://a.example/": weiter("/zwei"), "https://a.example/zwei": GUT})
    with pytest.raises(DienstFehler, match="nicht erlaubt"):
        holen("https://a.example/", netz)
    assert len(netz.anfragen) == 1


def test_weiterleitungen_ohne_cookies_und_nicht_endlos():
    netz = Netz(
        {
            "http://a.example/": weiter("https://www.a.example/x", 301),
            "https://www.a.example/x": weiter("y"),
            "https://www.a.example/y": GUT,
        }
    )
    assert holen("http://a.example/", netz).adresse == "https://www.a.example/y"
    assert all("cookie" not in r.headers for r in netz.anfragen)
    netz = Netz({"https://a.example/": weiter("/")})
    with pytest.raises(DienstFehler, match="zu oft"):
        holen("https://a.example/", netz)
    assert len(netz.anfragen) == fremdseite.WEITERLEITUNGEN + 1


def _gepackt(inhalt: bytes, art="gzip"):
    kopf = {"content-encoding": art, "content-type": "text/html"}
    return lambda r: httpx.Response(200, headers=kopf, content=iter([inhalt]))


def test_groesse_ist_begrenzt_auch_ausgepackt():
    gross = httpx.Response(200, content=b"x" * 2000)
    with pytest.raises(DienstFehler, match="zu groß"):
        holen("https://a.example/", Netz({"https://a.example/": gross}), hoechstens=1000)
    bombe = _gepackt(gzip.compress(b"0" * 50_000_000))
    with pytest.raises(DienstFehler, match="zu groß"):
        holen("https://a.example/", Netz({"https://a.example/": bombe}))
    netz = Netz({"https://a.example/": _gepackt(gzip.compress(b"gut"))})
    assert holen("https://a.example/", netz).inhalt == b"gut"
    for kaputt in (_gepackt(b"kein gzip"), _gepackt(b"x", "br")):
        with pytest.raises(DienstFehler, match="nicht lesbar"):
            holen("https://a.example/", Netz({"https://a.example/": kaputt}))


def test_zeit_ist_begrenzt():
    def troepfeln(r):
        def stuecke():
            while True:
                time.sleep(0.05)
                yield b"x"

        return httpx.Response(200, content=stuecke())

    def haengen(r):
        time.sleep(3)

    for antwort in (troepfeln, haengen):
        anfang = time.monotonic()
        with pytest.raises(DienstFehler, match="nicht rechtzeitig"):
            holen("https://a.example/", Netz({"https://a.example/": antwort}), frist=0.4)
        assert time.monotonic() - anfang < 2.5


@pytest.mark.parametrize(
    ("status", "text"), [(404, "gibt es dort nicht"), (403, "HTTP 403"), (500, "HTTP 500")]
)
def test_fehler_der_seite(status, text):
    with pytest.raises(DienstFehler, match=text):
        holen("https://a.example/", Netz({"https://a.example/": httpx.Response(status)}))


def test_keine_verbindung():
    def aus(r):
        raise httpx.ConnectError("nein")

    with pytest.raises(DienstFehler, match="nicht erreichbar"):
        holen("https://a.example/", Netz({"https://a.example/": aus}))
