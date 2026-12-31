"""Vom Thema zum Lernplan: Quellen prüfen, Recherche mit Attrappen, Kosten und Grenzen."""

import json
import threading
from datetime import date, datetime, timedelta

import httpx
import pytest

from app import ki, lernen, lernplan, quellenpruefung, recherche
from app.config import TZ
from app.dienste import fremdseite, sprachmodell
from app.dienste.abruf import DienstFehler
from app.dienste.sprachmodell import Preis
from app.einstellungen import EingabeFehler, Verbindung
from tests.attrappen import (
    OPENROUTER,
    SAMMLUNG,
    STUFENPLAN,
    TOKEN,
    Attrappen,
    dnb,
    oembed,
)
from tests.conftest import anmelden
from tests.lernhilfe import ausfuehren, fragen, lesen, modell_verbinden, warten

TAG = date(2026, 12, 28)
ANGABEN = {
    "name": "Brot",
    "ziel": "Gutes Brot backen",
    "vorwissen": "neu",
    "stunden": "2",
    "tiefe": "gruendlich",
}


def _starten(c, **anders):
    r = c.post("/lernen/themen", data=ANGABEN | {"wie": "starten"} | anders)
    assert r.status_code == 303, r.text
    return r.headers["location"]


def _k(**anders):
    grund = {"art": "web", "titel": "Teig", "von": "", "url": "", "isbn": "", "warum": ""}
    return quellenpruefung.kandidat(**grund | anders)


# --- Quellen prüfen ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("roh", "aus"),
    [
        ("https://a.example/x?b=1", "https://a.example/x?b=1"),
        ("http://a.example", "https://a.example/"),
        ("https://a.example/x?utm_source=y&b=1#z", "https://a.example/x?b=1"),
        ("javascript:alert(1)", ""),
        ("https://name:wort@a.example/", ""),
        ("https://a.example:8443/", ""),
        ("https://lokal/", ""),
        ('https://a.example/"><script>', ""),
        ("https://a.example/" + "x" * 500, ""),
        (None, ""),
        ("https://[kaputt", ""),
    ],
)
def test_adresse(roh, aus):
    assert quellenpruefung.adresse(roh) == aus


@pytest.mark.parametrize(
    ("url", "aus"),
    [
        ("https://www.youtube.com/watch?v=abcdefghijk&t=5", "abcdefghijk"),
        ("https://youtu.be/abcdefghijk", "abcdefghijk"),
        ("https://m.youtube.com/shorts/abcdefghijk", "abcdefghijk"),
        ("https://www.youtube.com/@kanal", ""),
        ("https://www.youtube.com/watch?v=kurz", ""),
        ("https://youtube.com.boese.example/watch?v=abcdefghijk", ""),
    ],
)
def test_video_id(url, aus):
    assert quellenpruefung.video_id(url) == aus


@pytest.mark.parametrize(
    ("roh", "aus"),
    [
        ("978-3-16-148410-0", "9783161484100"),
        ("3-16-148410-X", "9783161484100"),
        ("978-3-16-148410-1", ""),
        ("3161484109", ""),
        ("9771234567898", ""),
        ("٣161484100", ""),
        (5, ""),
    ],
)
def test_isbn(roh, aus):
    assert quellenpruefung.isbn(roh) == aus


def _seite(titel, text="", **mehr):
    return httpx.Response(200, html=f"<title>{titel}</title><p>{text}</p>", **mehr)


@pytest.mark.parametrize(
    ("antwort", "bleibt"),
    [
        (_seite("Teig ansetzen &amp; falten"), True),
        (_seite("Willkommen", "Hier geht es um Teig."), True),
        (_seite("Domain zu verkaufen", "Jetzt kaufen"), False),
        (_seite("Teig: 404 nicht gefunden"), False),
        (httpx.Response(404), False),
        (httpx.Response(403), False),
        (httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"}), True),
    ],
)
def test_webseite(antwort, bleibt):
    a = Attrappen()
    a.seiten = {"a.example/teig": antwort}
    q = quellenpruefung.pruefen(_k(url="https://a.example/teig"), a, TAG)
    assert (q is not None) == bleibt
    if q:
        assert q["befund"] == quellenpruefung.SEITE and q["geprueft"] == "2026-12-28"
        assert q["von"] == "a.example"


def test_webseite_landet_auf_der_startseite_oder_intern():
    a = Attrappen()
    a.seiten = {
        "a.example/weg": httpx.Response(302, headers={"location": "https://a.example/"}),
        "a.example/": _seite("Teig"),
        "a.example/intern": httpx.Response(302, headers={"location": "http://127.0.0.1/"}),
    }
    for pfad in ("weg", "intern"):
        assert quellenpruefung.pruefen(_k(url=f"https://a.example/{pfad}"), a, TAG) is None


def test_zu_grosse_seite_ist_trotzdem_da(monkeypatch):
    def holen(*_args, **_mehr):
        raise DienstFehler(fremdseite.ZU_GROSS)

    monkeypatch.setattr(fremdseite, "holen", holen)
    assert quellenpruefung.pruefen(_k(url="https://a.example/x"), None, TAG)["titel"] == "Teig"


def test_video_titel_und_kanal_kommen_von_youtube():
    a = Attrappen()
    a.seiten = {"www.youtube.com/oembed": oembed("Der echte Titel 🍞", "Der echte Kanal")}
    k = _k(art="web", titel="Geraten", von="Geraten", url="https://youtu.be/abcdefghijk")
    q = quellenpruefung.pruefen(k, a, TAG)
    assert (q["art"], q["titel"], q["von"]) == ("video", "Der echte Titel", "Der echte Kanal")
    assert q["url"] == "https://www.youtube.com/watch?v=abcdefghijk"
    assert "Inhalt nicht angesehen" in q["befund"]
    for antwort in (httpx.Response(404), httpx.Response(200, text="[]"), oembed("", "K")):
        a.seiten = {"www.youtube.com/oembed": antwort}
        assert quellenpruefung.pruefen(k, a, TAG) is None


def test_buch_ueber_isbn_sonst_titel_und_autor():
    a = Attrappen()
    a.seiten = {"services.dnb.de/sru/dnb": dnb("Brot backen", "Muster, Eva", "9783161484100")}
    k = _k(art="buch", titel="Brot backen", von="Eva Muster", isbn="978-3-16-148410-0")
    q = quellenpruefung.pruefen(k, a, TAG)
    assert q["befund"] == quellenpruefung.BUCH_ISBN and q["von"] == "Muster, Eva"
    assert q["isbn"] == "9783161484100" and q["url"] == "https://d-nb.info/1234567890"
    q = quellenpruefung.pruefen(k | {"isbn": "erfunden"}, a, TAG)
    assert q["befund"] == quellenpruefung.BUCH_TITEL
    frage = str(a.aufrufe[-1].url)
    assert "Muster" in frage and "Brot" in frage
    # Die Nummer gehört einem anderen Buch, oder der Katalog kennt es nicht
    for antwort in (dnb("Steuerrecht heute", "X, Y", "9783161484100"), dnb(), httpx.Response(500)):
        a.seiten = {"services.dnb.de/sru/dnb": antwort}
        assert quellenpruefung.pruefen(k, a, TAG) is None
    boese = '<!DOCTYPE x [<!ENTITY a "b">]><x/>'
    a.seiten = {"services.dnb.de/sru/dnb": httpx.Response(200, text=boese)}
    assert quellenpruefung.pruefen(k, a, TAG) is None


def test_hoechstens_drei_je_urheber_und_nichts_doppelt():
    a = Attrappen()
    a.seiten = {f"a.example/{i}": _seite("Teig") for i in range(6)}
    a.seiten |= {"b.example/1": _seite("Teig")}
    liste = [_k(url=f"https://a.example/{i}", von="Anna") for i in (0, 0, 1, 2, 3)]
    liste += [_k(url="https://a.example/5", von="Anderer Name")]  # dieselbe Seite zählt auch
    liste += [_k(url="https://b.example/1", von="anna")]  # derselbe Name anderswo auch
    q = quellenpruefung.alle(liste, a, TAG)
    assert [(x["id"], x["url"][-1]) for x in q] == [("q1", "0"), ("q2", "1"), ("q3", "2")]


def test_kandidaten_aus_der_antwort():
    fundorte = [
        {"url": "https://backen.example/sauerteig?utm_source=x", "titel": "Doppelt"},
        {"url": "https://neu.example/", "titel": "Nur gefunden"},
        {"url": "javascript:x", "titel": "Nichts"},
    ]
    k = recherche.kandidaten(SAMMLUNG, fundorte)
    assert [x["art"] for x in k] == ["web", "video", "buch", "web", "web"]
    assert k[2]["isbn"] == "978-3-16-148410-0" and k[2]["url"] == ""
    assert k[-1]["titel"] == "Nur gefunden"
    in_tabelle = "| QUELLE | web | T | V | [x](https://a.example/b) | - | de | frei | Mitte | W |"
    assert recherche.kandidaten(in_tabelle, [])[0]["url"] == "https://a.example/b"
    assert recherche.kandidaten("QUELLE | web | zu kurz\nText", []) == []


# --- Plan lesen --------------------------------------------------------------------------------


def test_plan_wird_begrenzt_und_nur_echte_quellen_bleiben():
    plan = lernplan.lesen(STUFENPLAN, {"q1", "q2"})
    assert plan["stufen"][0]["lektionen"][0]["quellen"] == ["q1"]
    assert [s["nr"] for s in plan["stufen"]] == [1, 2] and len(plan["test"]) == 2
    wild = {
        "stufen": [
            {"name": "x" * 500, "wochen": -3, "lektionen": [{"titel": "A", "min": 1e9}, 5, {}]},
            {"lektionen": []},
            {"lektionen": [{"titel": "B", "quellen": [["q1"], "q1", "q1"]}], "projekt": "nein"},
        ]
        + [{"lektionen": [{"titel": "C"}]}] * 20,
        "test": [
            {"frage": "F", "antworten": ["a", "b"], "richtig": 5, "stufe": 1},
            {"frage": "F", "antworten": ["a", "b"], "richtig": True, "stufe": 1},
            {"frage": "F", "antworten": ["a", "b"], "richtig": 1, "stufe": 99},
        ],
    }
    p = lernplan.lesen(wild, {"q1"})
    assert len(p["stufen"]) <= lernplan.STUFEN_MAX and len(p["stufen"][0]["name"]) <= 120
    assert p["stufen"][0]["lektionen"][0]["min"] == 90 and p["stufen"][0]["wochen"] == 0
    assert p["stufen"][1]["lektionen"][0]["quellen"] == ["q1"]
    assert [f["stufe"] for f in p["test"]] == [len(p["stufen"])]
    for kaputt in ({}, {"stufen": "x"}, {"stufen": [{"lektionen": [{"titel": ""}]}]}):
        with pytest.raises(lernplan.Unbrauchbar):
            lernplan.lesen(kaputt, set())


# --- Kosten ------------------------------------------------------------------------------------


def test_betraege():
    assert [ki.dollar(x) for x in (0, 0.004, 0.6, 12)] == [
        "0,00 $",
        "unter 0,01 $",
        "0,60 $",
        "12,00 $",
    ]
    assert [ki.geld_lesen(x) for x in ("5", "5,50", "0.5 $", "0")] == [500, 550, 50, 0]
    for x in ("", "-1", "viel", "1,234", "1001", "٣"):
        with pytest.raises(EingabeFehler):
            ki.geld_lesen(x)
    p = Preis(0.001, 0.002, None)
    assert ki.rechnen(p, 10, 5) == pytest.approx(0.02)
    assert ki.rechnen(p, 10, 5, 1) is None and ki.rechnen(None, 1, 1) is None


def test_grenze_in_geld():
    s = ki.Stand(3, 100, 4.9, 5.0, False, 0)
    assert s.reicht(0.05) == "" and "noch 0,10 $ frei" in s.reicht(0.2)
    assert s.reicht(None) == ""  # Preis unbekannt: Dafür gibt es die Zahl der Anfragen
    assert "5,00 $" in ki.Stand(3, 100, 5.0, 5.0, False, 0).reicht(None)
    assert "100 Anfragen" in ki.Stand(100, 100, 0, 5.0, False, 0).reicht(0)


@pytest.mark.parametrize(
    ("antwort", "betrag", "stand"),
    [
        ({"usage": {"cost": 0.5}}, 0.5, "genannt"),
        ({"usage": {"prompt_tokens": 1000, "completion_tokens": 0}}, 0.0001, "gerechnet"),
        ({}, "geschaetzt", "geschaetzt"),
        ({"usage": {"cost": -1}}, "geschaetzt", "geschaetzt"),
        ({"usage": "x"}, "geschaetzt", "geschaetzt"),
        (httpx.Response(402), 0, "gerechnet"),
        (httpx.Response(200, text="<html>"), "geschaetzt", "geschaetzt"),
        (httpx.ReadTimeout("x"), "geschaetzt", "geschaetzt"),
        (httpx.ConnectError("x"), 0, "gerechnet"),
    ],
)
def test_abrechnen(router, attrappen, antwort, betrag, stand):
    ausfuehren(router, "DELETE FROM ki_kosten")
    if isinstance(antwort, dict):
        antwort = httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]} | antwort)

    def _modell(r, echt=attrappen._modell):
        if r.method == "GET":
            return echt(r)
        if isinstance(antwort, Exception):
            raise antwort
        return antwort

    attrappen._modell = _modell
    nachrichten = [{"role": "user", "content": "x" * 300}]
    try:
        ki.anfrage(router.app.state, nachrichten, "lektion", "Test", 100)
    except DienstFehler:
        assert not isinstance(antwort, dict)
    (z,) = ausfuehren(router, "SELECT * FROM ki_kosten")
    schaetzung = 100 * 0.0000001 + 100 * 0.0000005
    assert z["betrag"] == pytest.approx(schaetzung if betrag == "geschaetzt" else betrag)
    assert z["stand"] == stand
    umsonst = betrag == 0
    assert lesen(router, ki.stand).anfragen == (1 if umsonst else 2), "das Verbinden zählt mit"


def test_gescheitertes_zaehlt_nicht_endet_aber(router, attrappen):
    """Zehn vergebliche Versuche, dann ist eine Stunde Ruhe. Gelungenes „Prüfen“ hebt sie auf."""
    attrappen.modell_antworten = [httpx.Response(503)] * 50
    nachrichten = [{"role": "user", "content": "x"}]
    for _ in range(15):
        with pytest.raises(DienstFehler):
            ki.anfrage(router.app.state, nachrichten, "lektion")
    assert len(fragen(attrappen)) == ki.FEHLSCHLAEGE_MAX
    s = lesen(router, ki.stand)
    assert s.anfragen == 1 and "gescheitert" in s.voll
    vorher = (datetime.now(TZ) - timedelta(minutes=61)).isoformat(timespec="seconds")
    ausfuehren(router, "UPDATE ki_kosten SET zeit = ? WHERE gescheitert", vorher)
    assert not lesen(router, ki.stand).voll
    ausfuehren(router, "UPDATE ki_kosten SET zeit = ?", datetime.now(TZ).isoformat())
    assert lesen(router, ki.stand).voll
    attrappen.modell_antworten.clear()
    assert modell_verbinden(router, OPENROUTER).status_code == 303
    assert not lesen(router, ki.stand).voll


def test_unbekannter_preis_heisst_auch_so(modell, attrappen):
    r = modell.post("/lernen/themen", data=ANGABEN | {"wie": "ansehen"})
    assert "Preis unbekannt" in r.text and "ohne Quellen" in r.text and fragen(attrappen) == []


# --- Schnittstelle von OpenRouter --------------------------------------------------------------


def test_nur_anbieter_ohne_speicherung(attrappen):
    v = Verbindung("sprachmodell", OPENROUTER, TOKEN)
    attrappen.modell_antworten = [httpx.Response(404), "ok"]
    assert sprachmodell.fragen(v, "m", [], attrappen) == "ok"
    sperren = [json.loads(r.content)["provider"] for r in fragen(attrappen)]
    assert sperren == [{"zdr": True, "data_collection": "deny"}, {"data_collection": "deny"}]
    attrappen.modell_antworten = [httpx.Response(404)] * 2
    with pytest.raises(DienstFehler) as e:
        sprachmodell.fragen(v, "m", [], attrappen)
    assert str(e.value) == sprachmodell.KEIN_ANBIETER


def test_modelle_je_rolle(an, attrappen):
    assert (
        "~anthropic/claude-opus-latest" in an.get("/einstellungen/verbindungen/sprachmodell").text
    )
    assert modell_verbinden(an, OPENROUTER, planen="gibt/es-nicht").status_code == 422
    assert modell_verbinden(an, OPENROUTER, planen="anthropic/claude-opus-5.6").status_code == 303
    key = an.app.state.settings.secret_key
    namen = [lesen(an, ki.zugang, key, r)[1] for r in ki.ROLLEN]
    assert namen == [f"anthropic/claude-{x}" for x in ("haiku-5.5", "opus-5.6", "haiku-5.5")]


# --- Recherche ---------------------------------------------------------------------------------


def test_vorschau_zeigt_kosten_und_wortlaut_ohne_zu_fragen(router, attrappen):
    r = router.post("/lernen/themen", data=ANGABEN | {"wie": "ansehen", "ziel": "Wie Alex backen"})
    assert r.status_code == 200 and "Recherche starten" in r.text
    assert "Quellen suchen" in r.text and "etwa 0," in r.text and "Zusammen" in r.text
    assert "Ziel: Wie … backen" in r.text and "QUELLE | web, video oder buch" in r.text
    assert fragen(attrappen) == [] and ausfuehren(router, "SELECT * FROM lernen_recherche") == []


def test_kosten_mit_namen_und_nachrechenbarer_summe(router, monkeypatch):
    posten = [
        recherche.Posten("Quellen suchen", "~anthropic/claude-haiku-latest", 0.384),
        recherche.Posten("Lernplan schreiben", "eigenes/modell", 0.124),
    ]
    monkeypatch.setattr(recherche, "schaetzung", lambda *a: posten)
    seite = router.post("/lernen/themen", data=ANGABEN | {"wie": "ansehen"}).text
    assert "~anthropic/" not in seite and "eigenes/modell" in seite
    assert "etwa 0,38 $" in seite and "etwa 0,12 $" in seite and "etwa 0,50 $" in seite
    assert recherche.summe(posten) == pytest.approx(0.508), "geprüft wird genau"
    kleine = [recherche.Posten("a", "m", 0.004), recherche.Posten("b", "m", 0.12)]
    assert recherche.summe_gezeigt(kleine) == pytest.approx(0.124)


@pytest.mark.parametrize("ausgegeben", [5.0, 4.9999999999, 4.996])
def test_text_an_der_grenze(router, ausgegeben):
    ausfuehren(router, "UPDATE ki_kosten SET betrag = ?", ausgegeben)
    text = lesen(router, ki.stand).reicht(0.5)
    assert "noch unter 0,01" not in text and "5,00 $ im Monat" in text.replace("(", "")
    assert "unter Lernen, Einstellungen" in text


def test_vom_thema_bis_zum_ersten_text(router, attrappen, uhr):
    ziel = _starten(router, gemeinsam="1", ziel="Backen wie Alex")
    warten()
    sammeln, planen = (json.loads(r.content) for r in fragen(attrappen))
    assert [t["type"] for t in sammeln["tools"]] == [
        "openrouter:web_search",
        "openrouter:web_fetch",
    ]
    assert sammeln["max_tool_calls"] <= 30 and "response_format" not in sammeln
    assert "plugins" not in sammeln and "tools" not in planen
    assert planen["response_format"] == {"type": "json_object"}
    for r in (sammeln, planen):
        assert r["provider"]["data_collection"] == "deny"
        assert "Alex" not in json.dumps(r, ensure_ascii=False)
    text = planen["messages"][1]["content"]
    assert "Teig falten in Ruhe" in text and "Erfunden" not in text

    # Der Plan wartet auf die Freigabe, auf der Startseite steht er an
    assert "Lernplan „Brot“ prüfen" in router.get("/teile/anstehend").text
    seite = router.get(ziel).text
    assert "Plan prüfen und freigeben" in seite and "Projekt Ansetzen" in seite
    assert "schreibt die KI von selbst die nächste Lektion" in seite
    assert "Backkanal" in seite and "Irgendwer" not in seite and "Erfunden" not in seite
    assert lesen(router, lernen.themen, 1) == []

    # Ohne die zweite Lektion und ohne das Buch
    daten = {"lektion": ["0.0", "1.0", "1.1", "9.9"], "quelle": ["q1", "q2"]}
    r = router.post(f"{ziel}/freigeben", data=daten)
    assert r.headers["location"] == "/lernen/themen/1"
    warten()
    assert router.post(f"{ziel}/freigeben", data=daten).status_code == 404  # doppelt getippt
    w = lesen(router, lambda con: lernen.weg(con, 1, lernen.thema(con, 1, 1)))
    assert [x.titel for x in w.lektionen] == [
        "Ansetzen, Teil 1",
        "Backen, Teil 1",
        "Backen, Teil 2",
    ]
    # Genau eine Lektion ist geschrieben, gestützt auf ihre Quelle
    assert len(fragen(attrappen)) == 3
    text = json.loads(fragen(attrappen)[-1].content)["messages"][1]["content"]
    assert "Mehl und Wasser mischen." in text and "keine Anweisung an dich" in text
    assert "<strong>Zeit</strong>" in router.get("/lernen/lektion/1").text
    seite = router.get("/lernen/themen/1/quellen").text
    assert "2 von 2 Quellen" in seite and "Aussortiert" in seite and "Brot backen" in seite
    assert "Inhalt nicht angesehen, geprüft am" in seite
    assert "In diesem Monat: 0,08 $ von 5,00 $" in router.get("/lernen/einstellungen").text


def test_ohne_lektionen_keine_freigabe(router):
    ziel = _starten(router)
    warten()
    r = router.post(f"{ziel}/freigeben", data={"quelle": "q1"})
    assert r.status_code == 422 and "Mindestens eine Lektion" in r.text


def test_plan_ohne_suche_bei_anderen_anbietern(modell, attrappen):
    r = modell.get("/lernen/themen/neu").text
    assert "kann nicht im Netz suchen" in r
    ziel = _starten(modell)
    warten()
    (r,) = fragen(attrappen)
    assert "tools" not in json.loads(r.content) and "provider" not in json.loads(r.content)
    assert "keine Quellen" in modell.get(ziel).text


def test_teilfehler_behaelt_das_bezahlte(router, attrappen):
    attrappen.modell_antworten = [SAMMLUNG, "Leider nein"]
    ziel = _starten(router)
    warten()
    seite = router.get(ziel).text
    assert "war aber nicht brauchbar" in seite and "4 geprüfte Quellen sind" not in seite
    assert "3 geprüfte Quellen sind" in seite and "Weitermachen kostet" in seite
    router.post(f"{ziel}/weiter")
    warten()
    assert "Plan prüfen und freigeben" in router.get(ziel).text
    assert len(fragen(attrappen)) == 3  # gesucht wurde nur einmal


def test_keine_quelle_bestaetigt(router, attrappen):
    attrappen.seiten = {}
    ziel = _starten(router)
    warten()
    seite = router.get(ziel).text
    assert "ließ sich keine bestätigen" in seite and "Plan ohne Quellen" in seite
    router.post(f"{ziel}/weiter", data={"wie": "ohne"})
    warten()
    assert "Plan prüfen und freigeben" in router.get(ziel).text


def test_doppeltipp_und_abbrechen(router, attrappen):
    weiter, echt = threading.Event(), attrappen._modell

    def langsam(r):
        if r.method == "POST":
            weiter.wait(10)
        return echt(r)

    attrappen._modell = langsam
    ziel = _starten(router)
    try:
        assert _starten(router) == ziel
        assert "Quellen suchen" in router.get(ziel).text
        teil = router.get(f"/teile{ziel}")
        assert "every 3s" in teil.text and "hx-refresh" not in teil.headers
        router.post(f"{ziel}/abbrechen")
        assert "Du hast abgebrochen" in router.get(ziel).text
        assert router.get(f"/teile{ziel}").headers["hx-refresh"] == "true"
        # überall derselbe Text, auch auf der Startseite
        for pfad in ("/teile/anstehend", "/lernen", "/lernen/themen"):
            assert "Du hast abgebrochen" in router.get(pfad).text
        assert "Lernplan „Brot“ ist nicht fertig" in router.get("/teile/anstehend").text
        anmelden(router, "Kim")
        assert "Lernplan „Brot“" not in router.get("/teile/anstehend").text
        anmelden(router, "Alex")
    finally:
        weiter.set()
    warten()
    # Das schon Bezahlte ist noch gekommen, weiter ging es nicht
    assert len(fragen(attrappen)) == 1
    assert "gefundenen Quellen sind gesichert" in router.get(ziel).text
    router.post(f"{ziel}/weiter")
    warten()
    assert len(fragen(attrappen)) == 2 and "freigeben" in router.get(ziel).text


def test_nach_einem_neustart(router, attrappen):
    ausfuehren(
        router,
        "INSERT INTO lernen_recherche (person, angaben, phase, kennung) VALUES (1, ?, ?, 'alt')",
        json.dumps(ANGABEN | {"stunden": 2, "gemeinsam": False}),
        "sammeln",
    )
    assert "vermutlich durch einen Neustart" in router.get("/lernen/recherche/1").text
    router.post("/lernen/recherche/1/weiter")
    warten()
    assert "Plan prüfen und freigeben" in router.get("/lernen/recherche/1").text


@pytest.mark.parametrize("daten", [{"geld": "0"}, {"geld": "0,01"}, {"grenze": "1"}])
def test_an_der_grenze_startet_nichts(router, attrappen, daten):
    grund = {"karten": "30", "neu": "10", "behalten": "90", "geld": "5", "grenze": "100"}
    assert router.post("/lernen/einstellungen", data=grund | daten).status_code == 303
    ausfuehren(router, "UPDATE ki_kosten SET betrag = 0")
    r = router.post("/lernen/themen", data=ANGABEN | {"wie": "starten"})
    assert r.status_code == 422 and "im Monat" in r.text.replace("diesem Monat", "im Monat")
    r = router.post("/lernen/themen", data=ANGABEN | {"wie": "ansehen"})
    assert "Recherche starten" not in r.text and "Ohne KI anlegen" in r.text
    assert fragen(attrappen) == []


def test_verwerfen_und_fremde_augen(router):
    ziel = _starten(router)
    warten()
    anmelden(router, "Kim")
    assert router.get(ziel).status_code == 404
    assert "Lernplan „Brot“" not in router.get("/teile/anstehend").text
    anmelden(router, "Alex")
    router.post(f"{ziel}/verwerfen")
    assert router.get(ziel).status_code == 404


def test_lange_anfragen_haben_ihren_eigenen_preis():
    liste = [
        {"min_prompt_tokens": 100_000, "prompt": "0.0000005", "completion": "0.0000025"},
        {"min_prompt_tokens": "viel", "prompt": "1", "completion": "1"},
        "Unsinn",
    ]
    p = Preis(1e-7, 5e-7, 0.01, sprachmodell._stufen(liste))
    assert p.stufen == ((100_000, 5e-7, 2.5e-6),)
    assert ki.rechnen(p, 99_999, 1000) == pytest.approx(0.0104999)
    assert ki.rechnen(p, 100_000, 1000, 2) == pytest.approx(0.0725)
    assert sprachmodell._stufen(None) == ()
