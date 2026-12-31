"""Lernen: Themen, Lernkarte, Lektionen, Projekt, Prüfung, zu zweit, und das Sprachmodell."""

import json
import threading
from datetime import timedelta

import httpx
import pytest

from app import einstellungen, ki, lernauftrag, lernen, lernkarten, lernplan, woche
from app.dienste import sprachmodell
from app.dienste.abruf import DienstFehler
from app.einstellungen import Verbindung
from tests.attrappen import LEKTION, LERNPLAN, MODELL, TOKEN, Attrappen
from tests.conftest import SCHLUESSEL, anmelden
from tests.lernhilfe import (
    ASTRO,
    ausfuehren,
    bewerten,
    fragen,
    heute,
    lesen,
    modell_verbinden,
    stapel,
    thema,
    warten,
)


def _weg(c, person=1, tid=1):
    return lesen(c, lambda con: lernen.weg(con, person, lernen.thema(con, person, tid)))


def _fertig(c, lid, urteil="sitzt"):
    return c.post(f"/lernen/lektion/{lid}/fertig", data={"urteil": urteil})


def _erzeugen(c, art="plan", **mehr):
    r = c.post("/lernen/themen/1/erzeugen", data={"art": art} | mehr)
    warten()
    return r


# --- Startpläne und Text -----------------------------------------------------------------------


def test_startplaene_sind_vollstaendig():
    assert set(lernen.PLAENE) == {"linux", ASTRO}
    for e in lernen.PLAENE["linux"]["etappen"]:
        for x in e["lektionen"]:
            assert len(x["titel"]) <= lernen.TITEL_MAX and 2 <= len(x["karten"]) <= 3
            text = lernen.formatiert("\n\n".join(x["inhalt"]))
            assert "**" not in text and "```" not in text
    p = lernen.PLAENE[ASTRO]
    # Der mitgelieferte Plan hält dieselben Regeln ein wie einer vom Modell, ohne Verlust
    kennungen = {q["id"] for q in p["quellen"]}
    gelesen = lernplan.lesen(p, kennungen)
    assert gelesen["stufen"] == [{k: s[k] for k in gelesen["stufen"][0]} for s in p["stufen"]]
    assert len(p["stufen"]) == 5 and {f["stufe"] for f in p["test"]} == {1, 2, 3, 4, 5}
    for q in p["quellen"]:
        assert q["befund"] and q["geprueft"] and q["url"].startswith("https://")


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
    for pfad in ("/lernen", "/teile/lernen", "/lernen/themen/neu", "/lernen/karten"):
        assert c.get(pfad).status_code == 404
    assert c.post("/lernen/plan", data={"plan": "linux"}).status_code == 404
    c.cookies.clear()
    assert c.get("/lernen").headers["location"] == "/login?weiter=/lernen"


def test_eine_einheit_vom_start_bis_zum_naechsten_tag(an, uhr):
    assert "Womit möchtest du anfangen" in an.get("/lernen").text
    assert "Thema aussuchen" in an.get("/teile/lernen").text
    assert an.post("/lernen/plan", data={"plan": "linux"}).status_code == 303
    an.post("/lernen/plan", data={"plan": "linux"})  # doppelt getippt
    assert len(heute(an, uhr).wege) == 1
    seite = an.get("/lernen").text
    assert "Pfade: wo du bist" in seite and 'href="/lernen/lektion/1"' in seite
    assert "Pfade: wo du bist" in an.get("/teile/lernen").text
    assert "<code>pwd</code>" in an.get("/lernen/lektion/1").text
    assert "sobald du die Lektion abschließt" in an.get("/lernen/lektion/1?schritt=karten").text

    _fertig(an, 1)
    assert "gelernt. 3 Karten sind im Stapel" in an.get("/lernen").text
    assert "3 Karten" in an.get("/teile/lernen").text
    for note in (3, 2, 1):
        bewerten(an, uhr, note)
    h = heute(an, uhr)
    assert (h.schritt, h.stapel.offen) == ("karte", 1)  # „Nochmal“ kommt gleich wieder
    bewerten(an, uhr, 3)
    seite = an.get("/lernen").text
    assert (
        "Für heute geschafft" in seite and "3 Karten wiederholt und eine Lektion gelernt" in seite
    )
    assert "Für heute geschafft" in an.get("/teile/lernen").text
    uhr["jetzt"] += timedelta(days=1)
    h = heute(an, uhr)
    assert h.schritt == "karte" and h.weiter[1].nr == 2


def test_was_wackelt_kommt_morgen_noch_einmal(an, uhr):
    an.post("/lernen/plan", data={"plan": ASTRO})
    assert _fertig(an, 2, "").status_code == 303
    assert "Bitte wählen" in an.get("/lernen/lektion/2").text
    _fertig(an, 2, "wackelt")
    assert heute(an, uhr).wackelt == []
    uhr["jetzt"] += timedelta(days=1)
    assert heute(an, uhr).schritt == "wackelt" and "Noch einmal ansehen" in an.get("/lernen").text
    _fertig(an, 2, "wackelt")  # heute noch einmal angesehen, das reicht für heute
    assert heute(an, uhr).wackelt == []
    uhr["jetzt"] += timedelta(days=1)
    _fertig(an, 2)
    assert _weg(an).lektionen[1].stand == "sitzt" and heute(an, uhr).wackelt == []


def test_themen_wechseln_sich_ab_und_pausieren(an, uhr):
    an.post("/lernen/plan", data={"plan": "linux"})
    an.post("/lernen/plan", data={"plan": ASTRO})
    _fertig(an, 1)
    uhr["jetzt"] += timedelta(days=1)
    assert heute(an, uhr).weiter[0].thema["vorlage"] == ASTRO
    daten = {"name": "Linux", "ziel": "Können", "vorwissen": "grundlagen", "pause": "1"}
    an.post("/lernen/themen/1/bearbeiten", data=daten)
    h = heute(an, uhr)
    assert h.stapel.offen == 0 and [w.thema["name"] for w, _ in h.vorschlaege] != ["Linux"]
    assert "pausiert" in an.get("/lernen").text


# --- Lernkarte ---------------------------------------------------------------------------------


def test_lernkarte_mit_stufen(an, uhr):
    an.post("/lernen/plan", data={"plan": ASTRO})
    seite = an.get("/lernen/themen/1").text
    w = _weg(an)
    assert [s.nr for s in w.stufen] == [1, 2, 3, 4, 5]
    assert "Stufe 1: " in seite and "Stufenprüfung" in seite and "Praxisprojekt" in seite
    assert "Noch nicht eingestuft" in seite and "station-vorschlag" in seite
    projekt = next(s for s in w.stationen if s.art == "projekt")
    seite = an.get(f"/lernen/themen/1?station=projekt-{projekt.nr}").text
    assert "station-blatt" in seite and f'href="/lernen/projekt/{projekt.nr}"' in seite
    assert "station-vorschlag" in an.get("/lernen/themen/1?station=unsinn").text


def test_projekt_und_pruefung(an, uhr):
    an.post("/lernen/plan", data={"plan": ASTRO})
    s = lesen(an, lernen.stufe, 1, 1)
    alle = [str(i) for i in range(len(s["projekt"]["fertig_wenn"]))]
    r = an.post(
        "/lernen/projekt/1", data={"haken": ["0", "99", "x"], "notiz": "Kalt", "was": "fertig"}
    )
    assert r.headers["location"] == "/lernen/projekt/1"
    seite = an.get("/lernen/projekt/1").text
    assert "sobald alle Punkte abgehakt" in seite and "Kalt" in seite
    assert lesen(an, lernen.stufe, 1, 1)["haken"] == [0]
    an.post("/lernen/projekt/1", data={"haken": alle, "notiz": "Kalt", "was": "fertig"})
    assert "Abgeschlossen am 28.12.2026" in an.get("/lernen/projekt/1").text
    an.post("/lernen/projekt/1", data={"was": "offen"})
    s = lesen(an, lernen.stufe, 1, 1)
    assert s["fertig"] is None and s["notiz"] == "Kalt" and len(s["haken"]) == len(alle)

    fragen_ = {f"f{i}": "ja" for i in range(len(s["pruefung"]))}
    an.post("/lernen/pruefung/1", data=fragen_ | {"f0": "nein"})
    assert lesen(an, lernen.stufe, 1, 1)["bestanden"] is None
    an.post("/lernen/pruefung/1", data={"f0": "ja"})  # nicht alles beantwortet
    assert lesen(an, lernen.stufe, 1, 1)["bestanden"] is None
    an.post("/lernen/pruefung/1", data=fragen_)
    assert "Bestanden am" in an.get("/lernen/pruefung/1").text
    assert lesen(an, lernen.woche, 1, uhr["jetzt"].date()).stufen == 1


def test_vorschlag_der_einstufung():
    f = [{"richtig": 1, "stufe": n} for n in (1, 2, 3)]
    assert lernen.vorschlag(f, [1, 1, 1]) == 3
    assert lernen.vorschlag(f, [1, None, 0]) == 2
    assert lernen.vorschlag(f, [0, 1, 1]) == 1
    assert lernen.vorschlag([], []) == 1


def test_einstufung_ueberspringt_und_laesst_offen(an, uhr):
    an.post("/lernen/plan", data={"plan": ASTRO})
    f = lernen.PLAENE[ASTRO]["test"]
    pfad = "/lernen/themen/1/einstufung"
    assert "Frage 1 von 5" in an.get(pfad).text
    seite = an.get(f"{pfad}?a={f[0]['richtig']}").text
    assert "Richtig." in seite and "Frage 2 von 5" in seite
    seite = an.get(f"{pfad}?a={f[0]['richtig']}x").text
    assert "Kein Problem." in seite and "Richtig ist:" in seite
    seite = an.get(f"{pfad}?a={f[0]['richtig']}{f[1]['richtig']}xxx&b=1").text
    assert "Vorschlag: Stufe 3" in seite
    assert an.get(f"{pfad}?a=²9<b>99999").status_code == 200
    assert an.post(pfad, data={"ab": "9"}).status_code == 404
    an.post(pfad, data={"ab": "3"})
    w = _weg(an)
    assert w.dran.titel == w.stufen[2].stationen[0].titel and w.stufen[0].uebersprungen
    assert "übersprungen" in an.get("/lernen/themen/1").text
    _fertig(an, 1)  # übersprungene Lektionen bleiben offen
    assert _weg(an).lektionen[0].stand == "sitzt"


def test_quellen_filtern_und_aussortieren(an):
    an.post("/lernen/plan", data={"plan": ASTRO})
    pfad = "/lernen/themen/1/quellen"
    alle = lesen(an, lernen.quellen, 1)
    buecher = [q for q in alle if q["art"] == "buch"]
    assert f"{len(alle)} von {len(alle)} Quellen" in an.get(pfad).text
    assert f"{len(buecher)} von {len(alle)} Quellen" in an.get(f"{pfad}?art=buch").text
    q = lesen(an, lernen.quellen, 1, 1)[0]
    assert q["titel"] in an.get("/lernen/lektion/1").text.replace("&#39;", "'").replace(
        "&amp;", "&"
    )
    an.post(f"{pfad}/{q['id']}", data={"raus": "1", "zurueck": "//boese.example"})
    assert q["id"] not in [x["id"] for x in lesen(an, lernen.quellen, 1, 1)]
    assert "Aussortiert" in an.get(pfad).text
    an.post(f"{pfad}/{q['id']}", data={"raus": ""})
    assert "Aussortiert" not in an.get(pfad).text
    assert an.post(f"{pfad}/999", data={"raus": "1"}).status_code == 404


# --- Selbst anlegen ----------------------------------------------------------------------------


def test_ohne_sprachmodell(an, uhr):
    assert "legst du danach selbst an" in an.get("/lernen/themen/neu").text
    r = an.post(
        "/lernen/themen", data={"name": "B", "ziel": "B", "vorwissen": "neu", "wie": "starten"}
    )
    assert r.status_code == 422 and "kein Sprachmodell verbunden" in r.text
    assert thema(an).headers["location"] == "/lernen/themen/1"
    assert "Noch keine Lektionen" in an.get("/lernen/themen/1").text
    daten = {"titel": "Artikel", "link": "https://brot.example/a", "uebung": "Backe **eins**."}
    r = an.post("/lernen/themen/1/lektion", data=daten)
    assert 'href="https://brot.example/a"' in an.get(r.headers["location"]).text
    an.post("/lernen/themen/1/karte", data={"frage": "Wie?", "antwort": "So.", "lektion": 1})
    assert heute(an, uhr).schritt == "weiter"
    assert "<strong>eins</strong>" in an.get("/lernen/lektion/1?schritt=ueben").text
    an.post("/lernen/lektion/1/uebung", data={"notiz": "Etwas flach"})
    assert "Etwas flach" in an.get("/lernen/lektion/1?schritt=ueben").text
    _fertig(an, 1)
    bewerten(an, uhr, 3)
    daten = {"titel": "Neu", "inhalt": "Zeile\r\n\r\n- a", "link": ""}
    an.post("/lernen/lektion/1/bearbeiten", data=daten)
    assert "<ul><li>a</li></ul>" in an.get("/lernen/lektion/1").text
    an.post("/lernen/karte/1", data={"frage": "Wie nun?", "antwort": "Anders."})
    an.post("/lernen/lektion/1/entfernen")  # die gelernte Karte bleibt
    assert "Wie nun?" in an.get("/lernen/karten/alle?thema=1").text
    an.post("/lernen/karte/1/entfernen")
    an.post("/lernen/themen/1/entfernen")
    assert heute(an, uhr).wege == []


EINSTELLUNGEN = {"karten": "30", "neu": "10", "behalten": "90", "grenze": "100", "geld": "5"}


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
        ("/lernen/karte/1", {"frage": "Bleibt stehen", "antwort": "x" * 2001}),
        (
            "/lernen/themen",
            {"name": "Bleibt stehen", "ziel": "x", "vorwissen": "neu", "stunden": "9"},
        ),
        ("/lernen/karte/1", {"frage": "Bleibt stehen {{c1:x}}", "antwort": "x"}),
        ("/lernen/einstellungen", EINSTELLUNGEN | {"karten": "501"}),
        ("/lernen/einstellungen", EINSTELLUNGEN | {"neu": "-1"}),
        ("/lernen/einstellungen", EINSTELLUNGEN | {"behalten": "79"}),
        ("/lernen/einstellungen", EINSTELLUNGEN | {"behalten": "96"}),
        ("/lernen/einstellungen", EINSTELLUNGEN | {"grenze": "viele"}),
        ("/lernen/einstellungen", EINSTELLUNGEN | {"karten": "²"}),
        ("/lernen/einstellungen", EINSTELLUNGEN | {"geld": "viel"}),
    ],
)
def test_falsche_eingaben(an, pfad, daten):
    an.post("/lernen/plan", data={"plan": "linux"})
    r = an.post(pfad, data=daten)
    assert r.status_code == 422 and 'role="alert"' in r.text
    assert "Bleibt stehen" in r.text or not any("Bleibt" in x for x in daten.values())


def test_unbekanntes(an):
    for pfad in (
        "projekt/9",
        "pruefung/9",
        "recherche/9",
        "karten/alle?thema=9",
        "themen/9/quellen",
    ):
        assert an.get(f"/lernen/{pfad}").status_code == 404
    for pfad in ("themen/9", "lektion/9", "karte/9", "themen/9/karte", "lektion/9/bearbeiten"):
        assert an.get(f"/lernen/{pfad}").status_code == 404
    assert an.get("/teile/lernen/auftrag/9").status_code == 404
    assert an.post("/lernen/plan", data={"plan": "../x"}).status_code == 404
    thema(an)
    assert an.post("/lernen/themen/1/erzeugen", data={"art": "x"}).status_code == 404
    assert an.get("/lernen/themen/1/karte?lektion=9").status_code == 404


# --- Zu zweit ----------------------------------------------------------------------------------


def test_jede_person_hat_ihre_eigenen_themen(an, uhr):
    an.post("/lernen/plan", data={"plan": "linux"})
    an.post("/lernen/einstellungen", data=EINSTELLUNGEN)
    assert an.get("/teile/lernen").text == ""  # abgeschaltet, nur für diese Person
    anmelden(an, "Kim")
    assert "Thema aussuchen" in an.get("/teile/lernen").text
    for pfad in ("themen/1", "lektion/1", "karte/1", "themen/1/bearbeiten"):
        assert an.get(f"/lernen/{pfad}").status_code == 404
    assert an.post("/lernen/themen/1/mitlernen").status_code == 404  # nicht geteilt
    assert "lernt das und teilt" not in an.get("/lernen/themen").text
    assert len(heute(an, uhr, 1).wege) == 1


def test_gemeinsam_lernen_mit_eigenem_stand(an, uhr):
    an.post("/lernen/plan", data={"plan": ASTRO})
    t = {"name": "Sterne", "ziel": "Fotos", "vorwissen": "neu"}
    an.post("/lernen/themen/1/bearbeiten", data=t | {"gemeinsam": "1"})
    _fertig(an, 1)
    _fertig(an, 2)
    anmelden(an, "Kim")
    assert "Alex lernt das und teilt es mit dir" in an.get("/lernen/themen").text
    an.post("/lernen/themen/1/mitlernen")
    an.post("/lernen/themen/1/mitlernen")  # doppelt getippt
    assert _weg(an, 2).gelernt == 0 and stapel(an, 2) == []
    assert "Alex ist hier" in an.get("/lernen/themen/1").text
    an.post("/lernen/lektion/1/uebung", data={"notiz": "Geheim von Kim"})
    _fertig(an, 1, "wackelt")
    anmelden(an, "Alex")
    assert "Geheim von Kim" not in an.get("/lernen/lektion/1?schritt=ueben").text
    assert _weg(an).lektionen[0].stand == "sitzt"
    assert "Kim ist hier" in an.get("/lernen/themen/1").text
    r = an.post("/lernen/themen/1/bearbeiten", data=t)  # nicht mehr teilen
    assert r.status_code == 422 and "Kim lernt hier mit" in r.text
    assert "Thema verlassen" in an.get("/lernen/themen/1/bearbeiten").text
    an.post("/lernen/themen/1/entfernen")
    assert lesen(an, lernen.themen, 1) == [] and stapel(an, 1) == []
    assert _weg(an, 2).gelernt == 1
    assert lesen(an, lernen.thema, 2, 1)["person"] == 2


def test_person_entfernen_nimmt_nur_das_eigene_mit(an):
    with an.app.state.db.schreiben() as con:
        for gemeinsam in (0, 1):
            a = {"name": "T", "ziel": "Z", "vorwissen": "neu", "stunden": 2}
            tid = lernen.thema_anlegen(con, 2, a, bool(gemeinsam))
            lernkarten.anlegen(con, tid, "F", "A")
            lernkarten.verteilen(con, tid)
        lernen.mitlernen(con, 1, tid)
        lernkarten.wahl_setzen(con, 2, lernkarten.Wahl())
    assert an.post("/einstellungen/personen/2/entfernen").status_code == 303
    assert [tuple(z) for z in ausfuehren(an, "SELECT id, person FROM lernen_thema")] == [(tid, 1)]
    assert len(ausfuehren(an, "SELECT * FROM lernen_karte")) == len(stapel(an, 1)) == 1


def test_wochenrueckblick_nennt_nur_das_eigene(an, uhr):
    an.post("/lernen/plan", data={"plan": "linux"})
    _fertig(an, 1)
    bewerten(an, uhr, 3)
    sonntag = uhr["jetzt"] + timedelta(days=6)
    assert "Gelernt: 1 Lektion, 1 Karte" in woche.text(an.app.state, 1, sonntag)
    assert "Gelernt" not in woche.text(an.app.state, 2, sonntag)
    assert "Gelernt" not in woche.text(an.app.state, 1, sonntag + timedelta(days=7))


def test_suche_findet_quellen_und_eigenes(an):
    an.post("/lernen/plan", data={"plan": ASTRO})
    q = next(q for q in lesen(an, lernen.quellen, 1) if q["art"] == "buch")
    ziele = [t.ziel for t in lesen(an, lernen.suchen, q["titel"][:20], 1)]
    assert "/lernen/themen/1/quellen" in ziele
    assert lesen(an, lernen.suchen, q["titel"][:20], 2) == []


# --- Sprachmodell ------------------------------------------------------------------------------


def test_verbinden_prueft_mit_einer_kleinen_anfrage(an, attrappen):
    seite = an.get("/einstellungen/verbindungen/sprachmodell").text
    assert "https://openrouter.ai/api/v1" in seite and "nie Namen" in seite
    assert modell_verbinden(an).status_code == 303
    assert len(fragen(attrappen)) == 1
    seite = an.get("/einstellungen/verbindungen/sprachmodell").text
    assert 'value="beispiel/klein"' in seite and TOKEN not in seite
    assert "1 von 100 Anfragen" in an.get("/lernen/einstellungen").text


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
    r = modell_verbinden(an, **anders)
    assert r.status_code == 422 and text in r.text
    assert lesen(an, einstellungen.verbindung, "sprachmodell", SCHLUESSEL) is None


def test_modell_ohne_json_modus():
    a = Attrappen()
    a.modell_antworten = [httpx.Response(400), "ok"]
    v, frage = Verbindung("sprachmodell", MODELL, TOKEN), [{"role": "user", "content": "Hallo"}]
    assert sprachmodell.fragen(v, "m", frage, a) == "ok"
    erste, zweite = (json.loads(x.content) for x in a.aufrufe)
    assert "response_format" in erste and "response_format" not in zweite


def test_etappen_und_erste_lektion_entstehen(modell, attrappen, uhr):
    thema(modell)
    assert _erzeugen(modell).status_code == 303
    assert len(fragen(attrappen)) == 2  # der Plan und genau eine Lektion im Voraus
    seite = modell.get("/lernen/themen/1").text
    assert "Hitze und Dampf" in seite and seite.count("noch nicht geschrieben") == 2
    seite = modell.get("/lernen/lektion/1").text
    assert "<strong>Zeit</strong>" in seite and "&lt;b&gt;Kein HTML" in seite
    assert "Es kann sich irren" in seite
    _fertig(modell, 1)
    warten()
    _fertig(modell, 1)  # doppelt getippt kostet nichts
    warten()
    assert len(fragen(attrappen)) == 3
    assert [z["teil"] for z in stapel(modell)] == [0, 1, 2]
    assert "Mehl und Wasser" in json.loads(fragen(attrappen)[-1].content)["messages"][1]["content"]
    # Eine spätere Lektion wartet, bis sie dran ist, oder entsteht auf Wunsch
    seite = modell.get("/lernen/lektion/3").text
    assert "Schreiben lassen, Preis unbekannt" in seite and "Das geht an die KI" in seite
    _erzeugen(modell, "lektion", lektion="3")
    assert len(fragen(attrappen)) == 4
    _erzeugen(modell, "lektion", lektion="3")
    assert len(fragen(attrappen)) == 4


def test_das_modell_erfaehrt_nichts_persoenliches(modell, attrappen):
    thema(modell, ziel="Backen wie Alex, ruf an: 0151 23456789 oder a@b.example")
    _erzeugen(modell)
    modell.post("/lernen/lektion/1/tutor", data={"art": "frage", "text": "Kims Teig klebt, wieso?"})
    warten()
    assert len(fragen(attrappen)) == 3
    for r in fragen(attrappen):
        text = json.dumps(json.loads(r.content), ensure_ascii=False)
        assert "Alex" not in text and "Kim" not in text and "2345" not in text and "@" not in text


GUT = json.dumps(LERNPLAN)
KAPUTT = [
    "",
    "Gern, hier ist dein Plan",
    "[]",
    '{"etappen": []}',
    '{"etappen": [{"name": "A"}]}',
    '{"etappen": [{"name": "A", "lektionen": [1]}]}',
    '{"etappen": "x"}',
    "[" * 100000,
]


@pytest.mark.parametrize("text", KAPUTT)
def test_kaputte_antwort_wird_einmal_wiederholt(modell, attrappen, text):
    attrappen.modell_antworten = [text, f"```json\n{GUT}\n```"]
    thema(modell)
    _erzeugen(modell)
    assert "Hitze und Dampf" in modell.get("/lernen/themen/1").text
    assert len(fragen(attrappen)) == 3


def test_zweimal_kaputt_ist_schluss(modell, attrappen):
    leer = {"choices": [{"message": {"content": None}}]}
    attrappen.modell_antworten = ["x", httpx.Response(200, json=leer)]
    thema(modell)
    _erzeugen(modell)
    seite = modell.get("/lernen/themen/1").text
    assert "zweimal keine brauchbare Antwort" in seite and "Noch einmal versuchen" in seite
    assert len(fragen(attrappen)) == 2
    r = modell.post("/lernen/themen/1/erzeugen", data={"art": "plan", "zurueck": "//x.example"})
    assert r.headers["location"] == "/"
    warten()
    assert "Hitze und Dampf" in modell.get("/lernen/themen/1").text


@pytest.mark.parametrize(
    "falsch",
    [
        {"inhalt": "zu kurz"},
        {"inhalt": 5},
        {"karten": []},
        {"karten": [{"frage": "Nur eine Frage?"}] * 2},
        {"karten": "viele"},
    ],
)
def test_lektion_streng_geprueft(falsch):
    with pytest.raises(lernauftrag.Unbrauchbar):
        lernauftrag.lektion_lesen(json.dumps(LEKTION | falsch))


def test_ausfall_wird_nicht_wiederholt(modell, attrappen):
    attrappen.aus = {"modell.example"}
    thema(modell)
    _erzeugen(modell)
    assert "nicht erreichbar" in modell.get("/lernen/themen/1").text
    assert len(fragen(attrappen)) == 1
    assert modell.get("/lernen").status_code == 200


def test_obergrenze_im_monat(modell, attrappen):
    modell.post("/lernen/einstellungen", data=EINSTELLUNGEN | {"grenze": "2"})
    thema(modell)
    _erzeugen(modell)  # eine Anfrage hat schon das Verbinden gebraucht
    assert len(fragen(attrappen)) == 1
    assert "Obergrenze von 2 Anfragen" in modell.get("/lernen/themen/1").text
    assert "2 von 2 Anfragen" in modell.get("/lernen/einstellungen").text


def test_mitlernende_aendern_das_thema_nicht(an):
    an.post("/lernen/plan", data={"plan": ASTRO})
    t = {"name": "Sterne", "ziel": "Fotos", "vorwissen": "neu", "stunden": "2"}
    an.post("/lernen/themen/1/bearbeiten", data=t | {"gemeinsam": "1"})
    vorher = dict(lesen(an, lernen.thema, 1, 1))
    anmelden(an, "Kim")
    an.post("/lernen/themen/1/mitlernen")
    seite = an.get("/lernen/themen/1/bearbeiten").text
    assert 'name="ziel"' not in seite and 'name="pause"' in seite and "Thema verlassen" in seite
    neu = {"name": "Meins", "ziel": "X", "vorwissen": "grundlagen", "stunden": "5", "pause": "1"}
    assert an.post("/lernen/themen/1/bearbeiten", data=neu).status_code == 303
    assert dict(lesen(an, lernen.thema, 1, 1)) == vorher, "auch Alex’ Pause bleibt, wie sie war"
    assert _weg(an, 2).thema["pause"] and _weg(an, 2).thema["name"] == "Sterne"


def test_texte_der_lektion(an):
    """Einzahl, Beschriftung des Textfelds, Fehler beim Link, lesbarer Lückentext."""
    thema(an)
    seite = an.get("/lernen/themen/1/lektion").text
    assert '<label for="lektionstext">Text</label>' in seite and seite.count('id="inhalt"') == 1
    r = an.post("/lernen/themen/1/lektion", data={"titel": "Kurz", "link": "http://a b"})
    assert r.status_code == 422 and "Link: Bitte" in r.text and "8123" not in r.text
    an.post("/lernen/themen/1/lektion", data={"titel": "Kurz", "inhalt": "Ein Satz."})
    seite = an.get("/lernen/lektion/1").text
    assert "etwa 1 Minute<" in seite and "1 Minuten" not in an.get("/lernen/themen/1").text
    daten = {"frage": "Hinein kommen {{c1::Mehl}} und {{c2::Wasser}}.", "lektion": "1"}
    assert an.post("/lernen/themen/1/karte", data=daten).status_code == 303
    seite = an.get("/lernen/lektion/1?schritt=karten").text
    assert "Hinein kommen Mehl und Wasser." in seite and "{{c1" not in seite


def test_nur_verwalter_aendern_die_grenzen(modell):
    modell.post("/lernen/einstellungen", data=EINSTELLUNGEN | {"grenze": "7", "geld": "3"})
    anmelden(modell, "Kim")
    seite = modell.get("/lernen/einstellungen").text
    assert 'name="geld"' not in seite and 'name="grenze"' not in seite
    assert "3,00 $" in seite, "wie viel frei ist, sehen alle"
    r = modell.post(
        "/lernen/einstellungen", data=EINSTELLUNGEN | {"grenze": "900", "geld": "90", "karten": "7"}
    )
    s = lesen(modell, ki.stand)
    assert (r.status_code, s.grenze, s.geld) == (303, 7, 3)
    eigenes = {k: w for k, w in EINSTELLUNGEN.items() if k not in ("grenze", "geld")}
    assert modell.post("/lernen/einstellungen", data=eigenes | {"karten": "8"}).status_code == 303
    assert lesen(modell, lernkarten.wahl, 2).karten == 8


def test_waehrend_etwas_laeuft(modell, attrappen):
    weiter = threading.Event()
    attrappen_antwort = attrappen._modell
    attrappen._modell = lambda r: (weiter.wait(10), attrappen_antwort(r))[1]
    thema(modell)
    modell.post("/lernen/themen/1/erzeugen", data={"art": "plan"})
    try:
        assert "Die nächsten Etappen entstehen gerade" in modell.get("/lernen/themen/1").text
        assert ">schreibt<" in modell.get("/lernen/themen").text
        teil = modell.get("/teile/lernen/auftrag/1")
        assert "every 3s" in teil.text and "hx-refresh" not in teil.headers
        modell.post("/lernen/themen/1/erzeugen", data={"art": "plan"})  # kein zweiter Auftrag
        faeden = [t for t in threading.enumerate() if t.name == "lernauftrag"]
        assert len(faeden) == 1
        modell.post("/lernen/themen/1/entfernen")  # niemand braucht das Ergebnis mehr
    finally:
        weiter.set()
        warten()
    assert ausfuehren(modell, "SELECT * FROM lernen_lektion") == []


def test_nach_einem_neustart_geht_es_weiter(modell, attrappen):
    thema(modell)
    with modell.app.state.db.schreiben() as con:
        con.execute(
            "INSERT INTO lernen_auftrag (thema, art, kennung, beginn, fehler)"
            " VALUES (1, 'plan', 'alt', 0, '')"
        )
    assert "unterbrochen" in modell.get("/lernen/themen/1").text
    assert modell.get("/teile/lernen/auftrag/1").headers["hx-refresh"] == "true"


def test_eigener_text_geht_vor(modell, attrappen, uhr):
    """Wer eine Lektion schreibt, während das Modell daran arbeitet, behält den eigenen Text."""
    thema(modell)
    with modell.app.state.db.schreiben() as con:
        lid = lernen.lektion_anlegen(con, 1, "A", "Geplant")
    antwort = attrappen._modell

    def dazwischen(r):
        with modell.app.state.db.schreiben() as con:
            x = lernen.lektion(con, 1, lid)
            lernen.lektion_speichern(con, 1, 1, x, "Geplant", "Mein Text", "")
        return antwort(r)

    attrappen._modell = dazwischen
    _erzeugen(modell, "lektion", lektion=lid)
    assert "Mein Text" in modell.get(f"/lernen/lektion/{lid}").text


def test_fehler_ohne_schluessel():
    a = Attrappen()
    with pytest.raises(DienstFehler) as e:
        sprachmodell.fragen(Verbindung("sprachmodell", MODELL, "geheim-falsch"), "m", [], a)
    assert "geheim" not in str(e.value)


# --- Tutor -------------------------------------------------------------------------------------


@pytest.fixture
def lektion(modell, attrappen):
    modell.post("/lernen/plan", data={"plan": "linux"})
    return modell


def test_tutor_antwortet_maskiert(lektion, attrappen):
    attrappen.modell_antworten = ["Denk an **Ordner**. <script>x</script>"]
    lektion.post("/lernen/lektion/1/tutor", data={"art": "einfach"})
    warten()
    seite = lektion.get("/lernen/lektion/1").text
    assert "Einfacher erklärt" in seite and "<strong>Ordner</strong>. &lt;script&gt;" in seite
    lektion.post("/lernen/lektion/1/tutor", data={"art": "eigen", "text": "pwd zeigt den Ordner"})
    warten()
    text = json.loads(fragen(attrappen)[-1].content)["messages"]
    assert "In eigenen Worten: pwd zeigt den Ordner" in text[1]["content"]
    for daten in ({"art": "frage", "text": ""}, {"art": "frage", "text": "x" * 1001}, {"art": "x"}):
        lektion.post("/lernen/lektion/1/tutor", data=daten)
        assert 'role="alert"' in lektion.get("/lernen/lektion/1").text
    assert len(fragen(attrappen)) == 2
    anmelden(lektion, "Kim")
    assert lektion.post("/lernen/lektion/1/tutor", data={"art": "einfach"}).status_code == 404


def test_tutor_bleibt_beim_schritt(lektion):
    for schritt, ziel in (("fertig", "?schritt=fertig#tutor"), ("x", "#tutor"), ("", "#tutor")):
        r = lektion.post("/lernen/lektion/1/tutor", data={"art": "x", "schritt": schritt})
        assert r.headers["location"] == f"/lernen/lektion/1{ziel}"


def test_tutor_doppeltipp_neustart_und_ausfall(lektion, attrappen):
    weiter, echt = threading.Event(), attrappen._modell
    attrappen._modell = lambda r: (weiter.wait(10), echt(r))[1]
    for _ in range(2):
        lektion.post("/lernen/lektion/1/tutor", data={"art": "beispiel"})
    try:
        assert "Der Tutor denkt nach" in lektion.get("/lernen/lektion/1").text
        assert "every 3s" in lektion.get("/teile/lernen/tutor/1").text
    finally:
        weiter.set()
        warten()
    assert len(fragen(attrappen)) == 1
    assert lektion.get("/teile/lernen/tutor/1").headers["hx-refresh"] == "true"
    ausfuehren(lektion, "UPDATE lernen_tutor SET antwort = ''")  # als wäre die App neu gestartet
    assert "vermutlich durch einen Neustart" in lektion.get("/lernen/lektion/1").text
    attrappen.aus = {"modell.example"}
    lektion.post("/lernen/lektion/1/tutor", data={"art": "beispiel"})
    warten()
    assert "nicht erreichbar" in lektion.get("/lernen/lektion/1").text
    lektion.post("/lernen/lektion/1/tutor", data={"art": "beispiel"})
    warten()
    assert len(ausfuehren(lektion, "SELECT * FROM lernen_tutor")) == 1, "Gescheitertes geht"
    assert "Frühere Antworten" not in lektion.get("/lernen/lektion/1").text


def test_karte_vom_tutor_aufteilen(lektion, attrappen, uhr):
    _fertig(lektion, 1)
    warten()
    bewerten(lektion, uhr, 1)
    kid = stapel(lektion)[0]["karte"]
    ausfuehren(lektion, "UPDATE lernen_stapel SET aus = 1, patzer = 8 WHERE karte = ?", kid)
    attrappen.aufrufe.clear()
    lektion.post(f"/lernen/karte/{kid}/tutor", data={"art": "teilen"})
    warten()
    seite = lektion.get(f"/lernen/karte/{kid}").text
    assert "Was braucht ein Teig?" in seite and "Durch diese Karten ersetzen" in seite
    assert stapel(lektion)[0]["aus"] == 1  # noch ist nichts geändert
    nr = ausfuehren(lektion, "SELECT id FROM lernen_tutor")[0][0]
    ziel = f"/lernen/karte/{kid}/vorschlag"
    assert lektion.post(ziel, data={"nummer": 99}).status_code == 404
    assert lektion.post(ziel, data={"nummer": nr}).status_code == 303
    neu = [z for z in stapel(lektion) if "Teig" in z["frage"] or "{{c1::Mehl}}" in z["frage"]]
    assert len(neu) == 3 and all(z["stabil"] is None and not z["aus"] for z in neu)
    assert lektion.post(ziel, data={"nummer": nr}).status_code == 404  # doppelt getippt
    lektion.post(f"/lernen/karte/{kid}/tutor", data={"art": "frage"})
    assert "gibt es nicht" in lektion.get("/lernen/karten").text


def test_grenze_haelt_auch_den_tutor_auf(lektion, attrappen):
    lektion.post("/lernen/einstellungen", data=EINSTELLUNGEN | {"geld": "0"})
    lektion.post("/lernen/lektion/1/tutor", data={"art": "einfach"})
    warten()
    assert "Obergrenze von 0,00 $" in lektion.get("/lernen/lektion/1").text
    assert fragen(attrappen) == [] and lesen(lektion, ki.stand).anfragen == 1
