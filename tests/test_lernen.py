"""Lernen: Abstände, die Einheit für heute, Themen und das Sprachmodell."""

import json
import threading
from datetime import datetime, timedelta

import httpx
import pytest

from app import einstellungen, lernauftrag, lernen
from app.config import TZ
from app.dienste import sprachmodell
from app.dienste.abruf import DienstFehler
from app.einstellungen import Verbindung
from tests.attrappen import LEKTION, LERNPLAN, MODELL, TOKEN, Attrappen
from tests.conftest import SCHLUESSEL, anmelden

MONTAG = datetime(2026, 12, 28, 7, tzinfo=TZ)


@pytest.fixture
def uhr(monkeypatch):
    zeit = {"jetzt": MONTAG}

    def jetzt():
        zeit["jetzt"] += timedelta(seconds=1)
        return zeit["jetzt"]

    monkeypatch.setattr("app.routes.lernen._jetzt", jetzt)
    return zeit


@pytest.fixture
def an(c, uhr):
    c.post("/einstellungen/bereiche", data={"bereich": ["lernen"]})
    return c


def _modell_verbinden(c, **anders):
    daten = {"adresse": MODELL, "schluessel": TOKEN, "modell": "beispiel/klein", **anders}
    return c.post("/einstellungen/verbindungen/sprachmodell", data=daten)


@pytest.fixture
def modell(an, attrappen):
    assert _modell_verbinden(an).status_code == 303
    attrappen.aufrufe.clear()
    return an


def _warten():
    """Bis alle Aufträge fertig sind; ein Plan zieht die erste Lektion nach."""
    while faeden := [t for t in threading.enumerate() if t.name == "lernauftrag"]:
        for t in faeden:
            t.join(10)
            assert not t.is_alive()


def _lesen(c, f, *args):
    with c.app.state.db.lesen() as con:
        return f(con, *args)


def _heute(c, uhr, person=1):
    return _lesen(c, lernen.heute, person, uhr["jetzt"].date())


def _bewerten(c, kid, note):
    assert c.post(f"/lernen/karte/{kid}/note", data={"note": note}).status_code == 303


def _karten(c, n, tid=1):
    for i in range(n):
        r = c.post(f"/lernen/themen/{tid}/karte", data={"frage": f"Frage {i}", "antwort": "A"})
        assert r.status_code == 303


def _thema(c, **anders):
    daten = {"name": "Brot", "ziel": "Gutes Brot backen", "vorwissen": "neu", **anders}
    r = c.post("/lernen/themen", data=daten)
    _warten()
    return r


# --- Rechnung ----------------------------------------------------------------------------------


def test_abstaende_wachsen_und_fallen_zurueck():
    stufe, tage = 0, []
    for _ in range(9):
        stufe = lernen.neue_stufe(stufe, "gewusst")
        tage.append(lernen.ABSTAENDE[stufe])
    assert tage == [1, 3, 7, 16, 35, 90, 180, 180, 180]
    assert [lernen.neue_stufe(s, "ging") for s in (0, 1, 5)] == [1, 1, 4]
    assert lernen.neue_stufe(6, "nochmal") == 0


def test_startplaene_sind_vollstaendig():
    assert set(lernen.PLAENE) == {"linux", "astrofotografie"}
    for p in lernen.PLAENE.values():
        lektionen = [x for e in p["etappen"] for x in e["lektionen"]]
        assert len(lektionen) == 6 and p["vorwissen"] in lernen.VORWISSEN
        for x in lektionen:
            assert len(x["titel"]) <= lernen.TITEL_MAX and 2 <= len(x["karten"]) <= 3
            text = lernen.formatiert("\n\n".join(x["inhalt"]))
            assert "**" not in text and "```" not in text


def test_text_wird_nie_zu_html():
    text = (
        "Eins **fett** und `a < b`\nweiter\n\n<script>x</script> **<i>**\n- a\n- b\n  mehr\n"
        "1. eins\n\n## Titel\n```\n<b> **x**\n- y\n"
    )
    assert lernen.formatiert(text).split("\n<") == [
        "<p>Eins <strong>fett</strong> und <code>a &lt; b</code> weiter</p>",
        "p>&lt;script&gt;x&lt;/script&gt; <strong>&lt;i&gt;</strong></p>",
        "ul><li>a</li><li>b mehr</li></ul>",
        "ol><li>eins</li></ol>",
        "p><strong>Titel</strong></p>",
        'pre tabindex="0"><code>&lt;b&gt; **x**\n- y</code></pre>',
    ]
    assert lernen.formatiert("") == ""


# --- Eine Einheit ------------------------------------------------------------------------------


def test_ausgeschaltet_und_abgemeldet(c):
    for pfad in ("/lernen", "/teile/lernen", "/lernen/themen/neu", "/lernen/einstellungen"):
        assert c.get(pfad).status_code == 404
    assert c.post("/lernen/plan", data={"plan": "linux"}).status_code == 404
    c.cookies.clear()
    assert c.get("/lernen").headers["location"] == "/login?weiter=/lernen"


def test_eine_einheit_vom_start_bis_zum_naechsten_tag(an, uhr):
    assert "Womit möchtest du anfangen" in an.get("/lernen").text
    assert "Thema aussuchen" in an.get("/teile/lernen").text
    assert an.post("/lernen/plan", data={"plan": "linux"}).status_code == 303
    an.post("/lernen/plan", data={"plan": "linux"})  # doppelt getippt
    assert len(_heute(an, uhr).themen) == 1
    seite = an.get("/lernen").text
    assert "Pfade: wo du bist" in seite and 'href="/lernen/lektion/1"' in seite
    assert "Pfade: wo du bist" in an.get("/teile/lernen").text
    assert "<code>pwd</code>" in an.get("/lernen/lektion/1").text

    _bewerten(an, 1, "gewusst")  # vor dem Lesen zählt das nicht
    assert _heute(an, uhr).fragen == 0
    an.post("/lernen/lektion/1/gelesen")
    assert "Fragen zur Lektion, noch 3" in an.get("/lernen").text
    assert "Noch 3 Fragen zur Lektion" in an.get("/teile/lernen").text
    for kid, note in ((1, "gewusst"), (2, "ging"), (3, "nochmal")):
        _bewerten(an, kid, note)
    h = _heute(an, uhr)
    assert (h.schritt, h.karte["id"], h.offen) == ("karte", 3, 1)  # „nochmal“ kommt gleich wieder
    _bewerten(an, 3, "gewusst")
    assert "Für heute geschafft" in an.get("/lernen").text
    assert "Eine Karte wiederholt und eine Lektion gelesen" in an.get("/lernen").text
    assert "Für heute geschafft" in an.get("/teile/lernen").text
    assert _heute(an, uhr).bestand == {"sitzt": 0, "aufbau": 2, "wackelt": 1, "neu": 0}
    assert "gelesen</span>" in an.get("/lernen/themen/1").text

    uhr["jetzt"] += timedelta(days=1)
    h = _heute(an, uhr)
    assert (h.schritt, h.offen) == ("karte", 3) and h.lektion[1]["id"] == 2


def test_eine_pause_fuehrt_nicht_zu_einem_berg(an, uhr):
    _thema(an)
    _karten(an, 25)
    for tag in range(3):
        h = _heute(an, uhr)
        assert (h.offen, h.warten) == [(10, 15), (10, 5), (5, 0)][tag]
        while k := _heute(an, uhr).karte:
            _bewerten(an, k["id"], "gewusst")
            _bewerten(an, k["id"], "gewusst")  # der zweite Tipp zählt nicht
        seite = an.get("/lernen").text
        assert "Karten wiederholt" in seite and ("verteil" in seite) == (tag < 2)
        # Damit die Karten von heute den Test nicht stören, sind sie erst in Wochen dran
        with an.app.state.db.schreiben() as con:
            con.execute("UPDATE lernen_karte SET faellig = '2027-03-01' WHERE stufe > 0")
        uhr["jetzt"] += timedelta(days=1)
    assert _heute(an, uhr).schritt == "leer"


def test_karte_sitzt_erst_nach_abstand(an, uhr):
    _thema(an)
    _karten(an, 1)
    for _ in range(4):
        assert _heute(an, uhr).bestand["sitzt"] == 0
        _bewerten(an, 1, "gewusst")
        uhr["jetzt"] += timedelta(days=20)
    assert _heute(an, uhr).bestand["sitzt"] == 1
    _bewerten(an, 1, "ging")
    assert _heute(an, uhr).bestand["wackelt"] == 1


def test_unbekannte_note_aendert_nichts(an, uhr):
    _thema(an)
    _karten(an, 1)
    _bewerten(an, 1, "erfunden")
    assert _heute(an, uhr).wiederholt == 0 and "gibt es nicht" in an.get("/lernen").text


def test_themen_wechseln_sich_ab_und_pausieren(an, uhr):
    an.post("/lernen/plan", data={"plan": "linux"})
    an.post("/lernen/plan", data={"plan": "astrofotografie"})
    assert "Lieber etwas anderes?" in an.get("/lernen").text
    an.post("/lernen/lektion/1/gelesen")
    for k in range(1, 4):
        _bewerten(an, k, "gewusst")
    uhr["jetzt"] += timedelta(days=1)
    assert _heute(an, uhr).lektion[0]["vorlage"] == "astrofotografie"
    daten = {"name": "Linux", "ziel": "Können", "vorwissen": "grundlagen", "pause": "1"}
    an.post("/lernen/themen/1/bearbeiten", data=daten)
    h = _heute(an, uhr)
    assert h.offen == 0 and [t["name"] for t, _ in h.vorschlaege] != ["Linux"]
    assert "pausiert" in an.get("/lernen").text


# --- Selbst anlegen ----------------------------------------------------------------------------


def test_ohne_sprachmodell(an, uhr):
    assert "legst du danach selbst an" in an.get("/lernen/themen/neu").text
    assert _thema(an, erzeugen="1").headers["location"] == "/lernen/themen/1"
    assert "Noch keine Lektionen" in an.get("/lernen/themen/1").text
    r = an.post(
        "/lernen/themen/1/lektion", data={"titel": "Artikel", "link": "https://brot.example/a"}
    )
    assert 'href="https://brot.example/a"' in an.get(r.headers["location"]).text
    an.post("/lernen/themen/1/karte", data={"frage": "Wie?", "antwort": "So.", "lektion": 1})
    assert _heute(an, uhr).schritt == "lektion"
    an.post("/lernen/lektion/1/gelesen")
    assert _heute(an, uhr).frage["frage"] == "Wie?"
    _bewerten(an, 1, "gewusst")
    daten = {"titel": "Neu", "inhalt": "Zeile\r\n\r\n- a", "link": ""}
    an.post("/lernen/lektion/1/bearbeiten", data=daten)
    assert "<ul><li>a</li></ul>" in an.get("/lernen/lektion/1").text
    an.post("/lernen/karte/1", data={"frage": "Wie nun?", "antwort": "Anders."})
    an.post("/lernen/lektion/1/entfernen")  # die gelernte Karte bleibt
    assert "Wie nun?" in an.get("/lernen/themen/1").text
    an.post("/lernen/karte/1/entfernen")
    an.post("/lernen/themen/1/entfernen")
    assert _heute(an, uhr).themen == []


@pytest.mark.parametrize(
    ("pfad", "daten"),
    [
        ("/lernen/themen", {"name": "", "ziel": "x", "vorwissen": "neu"}),
        ("/lernen/themen", {"name": "Bleibt stehen", "ziel": "", "vorwissen": "neu"}),
        ("/lernen/themen", {"name": "x" * 81, "ziel": "x", "vorwissen": "neu"}),
        ("/lernen/themen", {"name": "Bleibt stehen", "ziel": "x", "vorwissen": "erfunden"}),
        ("/lernen/themen/1/bearbeiten", {"name": "Bleibt stehen"}),
        ("/lernen/themen/1/lektion", {"titel": "Bleibt stehen"}),
        ("/lernen/themen/1/lektion", {"titel": "Bleibt stehen", "link": "javascript:alert(1)"}),
        ("/lernen/themen/1/lektion", {"titel": "", "inhalt": "Bleibt stehen"}),
        ("/lernen/lektion/1/bearbeiten", {"titel": "Bleibt stehen", "inhalt": "x" * 12001}),
        ("/lernen/themen/1/karte", {"frage": "Bleibt stehen"}),
        ("/lernen/karte/1", {"frage": "Bleibt stehen", "antwort": "x" * 1001}),
        ("/lernen/einstellungen", {"karten": "2", "grenze": "10"}),
        ("/lernen/einstellungen", {"karten": "10", "grenze": "viele"}),
        ("/lernen/einstellungen", {"karten": "", "grenze": "²"}),
    ],
)
def test_falsche_eingaben(an, pfad, daten):
    an.post("/lernen/plan", data={"plan": "linux"})
    r = an.post(pfad, data=daten)
    assert r.status_code == 422 and 'role="alert"' in r.text
    assert "Bleibt stehen" in r.text or "Bleibt stehen" not in daten.values()


def test_unbekanntes(an):
    for pfad in ("themen/9", "lektion/9", "karte/9", "themen/9/karte", "lektion/9/bearbeiten"):
        assert an.get(f"/lernen/{pfad}").status_code == 404
    assert an.get("/teile/lernen/auftrag/9").status_code == 404
    assert an.post("/lernen/plan", data={"plan": "../x"}).status_code == 404
    _thema(an)
    assert an.post("/lernen/themen/1/erzeugen", data={"art": "x"}).status_code == 404
    assert an.get("/lernen/themen/1/karte?lektion=9").status_code == 404


def test_jede_person_hat_ihre_eigenen_themen(an, uhr):
    an.post("/lernen/plan", data={"plan": "linux"})
    an.post("/lernen/einstellungen", data={"karten": "5", "grenze": "50"})
    assert an.get("/teile/lernen").text == ""  # abgeschaltet, nur für diese Person
    anmelden(an, "Kim")
    assert "Thema aussuchen" in an.get("/teile/lernen").text
    for pfad in ("themen/1", "lektion/1", "karte/1", "themen/1/bearbeiten"):
        assert an.get(f"/lernen/{pfad}").status_code == 404
    for pfad in ("themen/1/entfernen", "lektion/1/gelesen", "karte/1/note", "karte/1/entfernen"):
        assert an.post(f"/lernen/{pfad}").status_code == 404
    assert len(_heute(an, uhr, 1).themen) == 1


def test_person_entfernen_nimmt_das_gelernte_mit(an):
    with an.app.state.db.schreiben() as con:
        lernen.plan_uebernehmen(con, 2, "linux")
        lernen.wahl_setzen(con, 2, lernen.Wahl())
    assert an.post("/einstellungen/personen/2/entfernen").status_code == 303
    zaehlen = "SELECT (SELECT COUNT(*) FROM lernen_thema) + (SELECT COUNT(*) FROM lernen_karte)"
    assert _lesen(an, lambda con: con.execute(zaehlen).fetchone()[0]) == 0


# --- Sprachmodell ------------------------------------------------------------------------------


def test_verbinden_prueft_mit_einer_kleinen_anfrage(an, attrappen):
    seite = an.get("/einstellungen/verbindungen").text
    assert "https://openrouter.ai/api/v1" in seite and "nie Namen" in seite
    assert _modell_verbinden(an).status_code == 303
    assert len(attrappen.aufrufe) == 1
    seite = an.get("/einstellungen/verbindungen").text
    assert 'value="beispiel/klein"' in seite and TOKEN not in seite
    assert "1 Anfrage in diesem Monat" in an.get("/lernen/einstellungen").text


@pytest.mark.parametrize(
    ("anders", "antwort", "text"),
    [
        ({"modell": ""}, None, "Namen des Modells"),
        ({"modell": "mit leerzeichen"}, None, "Modellname"),
        ({"schluessel": "falsch"}, None, "lehnt den Schlüssel ab"),
        ({}, httpx.Response(402), "Guthaben"),
        ({}, httpx.Response(429), "später"),
        ({}, httpx.Response(200, json={"error": {"code": 400}}), "kein Sprachmodell"),
        ({}, httpx.Response(200, text="<html>"), "kein Sprachmodell"),
        ({"adresse": f"{MODELL}/falsch"}, None, "gibt es dieses Modell nicht"),
    ],
)
def test_verbinden_scheitert_verstaendlich(an, attrappen, anders, antwort, text):
    if antwort:
        attrappen.modell_antworten = [antwort]
    r = _modell_verbinden(an, **anders)
    assert r.status_code == 422 and text in r.text
    assert _lesen(an, einstellungen.verbindung, "sprachmodell", SCHLUESSEL) is None


def test_modell_ohne_json_modus():
    a = Attrappen()
    a.modell_antworten = [httpx.Response(400), "ok"]
    v, frage = Verbindung("sprachmodell", MODELL, TOKEN), [{"role": "user", "content": "Hallo"}]
    assert sprachmodell.fragen(v, "m", frage, a) == "ok"
    erste, zweite = (json.loads(x.content) for x in a.aufrufe)
    assert "response_format" in erste and "response_format" not in zweite


def test_lernplan_und_erste_lektion_entstehen(modell, attrappen, uhr):
    assert _thema(modell, erzeugen="1").status_code == 303
    assert len(attrappen.aufrufe) == 2  # der Plan und genau eine Lektion im Voraus
    seite = modell.get("/lernen/themen/1").text
    assert "Etappe 2" in seite and seite.count("geplant") == 2
    seite = modell.get("/lernen/lektion/1").text
    assert "<strong>Zeit</strong>" in seite and "&lt;b&gt;Kein HTML" in seite
    assert "Es kann sich irren" in seite
    modell.post("/lernen/lektion/1/gelesen")
    _warten()
    modell.post("/lernen/lektion/1/gelesen")  # doppelt getippt kostet nichts
    _warten()
    assert len(attrappen.aufrufe) == 3
    assert _heute(modell, uhr).fragen == 2
    assert "Mehl und Wasser" in json.loads(attrappen.aufrufe[-1].content)["messages"][1]["content"]
    # Eine spätere Lektion wartet, bis sie dran ist
    assert "sobald sie als Nächstes dran ist" in modell.get("/lernen/lektion/3").text
    modell.post("/lernen/themen/1/erzeugen", data={"art": "lektion"})
    _warten()
    assert len(attrappen.aufrufe) == 3


def test_das_modell_erfaehrt_nichts_persoenliches(modell, attrappen):
    _thema(modell, erzeugen="1")
    for r in attrappen.aufrufe:
        text = json.dumps(json.loads(r.content), ensure_ascii=False)
        assert "Brot" in text and "Alex" not in text and "Kim" not in text


GUT = json.dumps(LERNPLAN)
KAPUTT = [
    "",
    "Gern, hier ist dein Plan",
    "[]",
    '{"etappen": []}',
    '{"etappen": [{"name": "A"}]}',
    '{"etappen": [{"name": "A", "lektionen": [1]}]}',
    '{"etappen": [{"name": "A", "lektionen": ["' + "x" * 200 + '"]}]}',
    '{"etappen": "x"}',
    "[" * 100000,
]


@pytest.mark.parametrize("text", KAPUTT)
def test_kaputte_antwort_wird_einmal_wiederholt(modell, attrappen, text):
    attrappen.modell_antworten = [text, f"```json\n{GUT}\n```"]
    _thema(modell, erzeugen="1")
    assert "Hitze und Dampf" in modell.get("/lernen/themen/1").text
    assert len(attrappen.aufrufe) == 3


def test_zweimal_kaputt_ist_schluss(modell, attrappen):
    leer = {"choices": [{"message": {"content": None}}]}
    attrappen.modell_antworten = ["x", httpx.Response(200, json=leer)]
    _thema(modell, erzeugen="1")
    seite = modell.get("/lernen/themen/1").text
    assert "zweimal keine brauchbare Antwort" in seite and "Noch einmal versuchen" in seite
    assert len(attrappen.aufrufe) == 2
    r = modell.post("/lernen/themen/1/erzeugen", data={"art": "plan", "zurueck": "//x.example"})
    assert r.headers["location"] == "/"
    _warten()
    assert "Hitze und Dampf" in modell.get("/lernen/themen/1").text


@pytest.mark.parametrize(
    "falsch",
    [
        {"inhalt": "zu kurz"},
        {"inhalt": 5},
        {"fragen": []},
        {"fragen": LEKTION["fragen"][:1]},
        {"fragen": [{"frage": "Nur eine Frage?"}] * 2},
        {"fragen": LEKTION["fragen"] * 2},
    ],
)
def test_lektion_streng_geprueft(falsch):
    with pytest.raises(lernauftrag.Unbrauchbar):
        lernauftrag.lektion_lesen(json.dumps(LEKTION | falsch))


def test_ausfall_wird_nicht_wiederholt(modell, attrappen):
    attrappen.aus = {"modell.example"}
    _thema(modell, erzeugen="1")
    assert "nicht erreichbar" in modell.get("/lernen/themen/1").text
    assert len(attrappen.aufrufe) == 1
    assert modell.get("/lernen").status_code == 200


def test_obergrenze_im_monat(modell, attrappen):
    modell.post("/lernen/einstellungen", data={"karten": "10", "startseite": "1", "grenze": "2"})
    _thema(modell, erzeugen="1")  # eine Anfrage hat schon das Verbinden gebraucht
    assert len(attrappen.aufrufe) == 1
    assert "Obergrenze von 2 Anfragen" in modell.get("/lernen/themen/1").text
    assert "2 Anfragen in diesem Monat" in modell.get("/lernen/einstellungen").text


def test_waehrend_etwas_laeuft(modell, attrappen):
    weiter = threading.Event()
    attrappen_antwort = attrappen._modell
    attrappen._modell = lambda r: (weiter.wait(10), attrappen_antwort(r))[1]
    modell.post(
        "/lernen/themen",
        data={"name": "Brot", "ziel": "Backen", "vorwissen": "neu", "erzeugen": "1"},
    )
    try:
        assert "Der Lernplan entsteht gerade" in modell.get("/lernen/themen/1").text
        assert "entsteht gerade" in modell.get("/lernen").text
        teil = modell.get("/teile/lernen/auftrag/1")
        assert "every 3s" in teil.text and "hx-refresh" not in teil.headers
        modell.post("/lernen/themen/1/erzeugen", data={"art": "plan"})  # kein zweiter Auftrag
        faeden = [t for t in threading.enumerate() if t.name == "lernauftrag"]
        assert len(faeden) == 1
        modell.post("/lernen/themen/1/entfernen")  # niemand braucht das Ergebnis mehr
    finally:
        weiter.set()
        _warten()
    assert _lesen(modell, lernen.lektionen, 1) == []


def test_nach_einem_neustart_geht_es_weiter(modell, attrappen):
    _thema(modell)
    with modell.app.state.db.schreiben() as con:
        con.execute("INSERT INTO lernen_auftrag VALUES (1, 'plan', 'alt', 0, '')")
    assert "unterbrochen" in modell.get("/lernen/themen/1").text
    assert modell.get("/teile/lernen/auftrag/1").headers["hx-refresh"] == "true"


def test_eigener_text_geht_vor(modell, attrappen, uhr):
    """Wer eine Lektion schreibt, während das Modell daran arbeitet, behält den eigenen Text."""
    _thema(modell)
    with modell.app.state.db.schreiben() as con:
        lid = lernen.lektion_anlegen(con, 1, "A", "Geplant")
    antwort = attrappen._modell

    def dazwischen(r):
        with modell.app.state.db.schreiben() as con:
            lernen.lektion_speichern(con, 1, lid, "Geplant", "Mein Text", "")
        return antwort(r)

    attrappen._modell = dazwischen
    modell.post("/lernen/themen/1/erzeugen", data={"art": "lektion"})
    _warten()
    assert "Mein Text" in modell.get(f"/lernen/lektion/{lid}").text


def test_fehler_ohne_schluessel():
    a = Attrappen()
    with pytest.raises(DienstFehler) as e:
        sprachmodell.fragen(Verbindung("sprachmodell", MODELL, "geheim-falsch"), "m", [], a)
    assert "geheim" not in str(e.value)
