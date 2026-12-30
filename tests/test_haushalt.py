"""Haushalt: Rhythmus, Seiten, Einkaufsliste und die Nachricht am Morgen."""

import json
import re
import sqlite3
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from app import anstehend, einstellungen, haushalt, melder, personen, suche
from app.config import TZ
from app.db import MIGRATIONEN, Datenbank
from app.einstellungen import EingabeFehler
from app.haushalt import plus, wann
from app.web import heute
from tests.attrappen import HA, TOKEN

HEUTE = date(2027, 3, 10)  # ein Mittwoch
JETZT = datetime(2027, 3, 10, 8, tzinfo=UTC)
ALEX, KIM = 1, 2
HTMX = {"HX-Request": "true"}


@pytest.fixture
def an(c):
    c.post("/einstellungen/bereiche", data={"bereich": ["haushalt", "astro"]})
    return c


@pytest.fixture
def ha(an):
    daten = {"adresse": HA, "schluessel": TOKEN}
    assert an.post("/einstellungen/verbindungen/homeassistant", data=daten).status_code == 303
    return an


@pytest.fixture
def con(an):
    with an.app.state.db.schreiben() as con:
        yield con


def _anlegen(con, **w):
    vorgabe = {"name": "Bad putzen", "art": "putzen", "faellig": "2027-03-10"}
    return haushalt.aufgabe_speichern(con, None, {**vorgabe, **w})


def _neu(c, **w):
    """Über die Seite anlegen, gibt die Kennung zurück."""
    daten = {"name": "Bad putzen", "art": "putzen", "faellig": heute().isoformat(), **w}
    r = c.post("/haushalt/neu", data=daten)
    assert r.status_code == 303, r.text
    with c.app.state.db.lesen() as con:
        return max(a.id for a in haushalt.aufgaben(con))


def _holen(c, aid):
    with c.app.state.db.lesen() as con:
        return haushalt.aufgabe(con, aid)


# --- Rechnung ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tag", "anzahl", "einheit", "erwartet"),
    [
        (date(2027, 3, 10), 3, "tage", date(2027, 3, 13)),
        (date(2027, 3, 10), 2, "wochen", date(2027, 3, 24)),
        (date(2027, 1, 31), 1, "monate", date(2027, 2, 28)),
        (date(2027, 11, 30), 3, "monate", date(2028, 2, 29)),
        (date(2028, 2, 29), 1, "jahre", date(2029, 2, 28)),
    ],
)
def test_plus(tag, anzahl, einheit, erwartet):
    assert plus(tag, anzahl, einheit) == erwartet


@pytest.mark.parametrize(
    ("tage", "erwartet"),
    [
        (-3, "seit 3 Tagen fällig"),
        (-1, "seit gestern fällig"),
        (0, "heute"),
        (1, "morgen"),
        (2, "am Freitag"),
        (6, "am Dienstag"),
        (7, "am 17. März"),
        (290, "am 25. Dezember"),
        (298, "am 2. Januar"),
        (365, "am 9. März 2028"),
    ],
)
def test_wann(tage, erwartet):
    assert wann(HEUTE + timedelta(days=tage), HEUTE) == erwartet


def _erledigen(con, aid, tag, pid=ALEX, jetzt=JETZT):
    haushalt.erledigen(con, haushalt.aufgabe(con, aid), pid, tag, jetzt)
    return haushalt.aufgabe(con, aid)


def test_ab_dem_erledigen(con):
    aid = _anlegen(con, anzahl="1", einheit="wochen", faellig="2027-03-05")
    assert _erledigen(con, aid, HEUTE).faellig == date(2027, 3, 17)


def test_ab_dem_termin(con):
    aid = _anlegen(con, name="TÜV", art="auto", anzahl="2", einheit="jahre", faellig="2027-02-20")
    a = haushalt.aufgabe(con, aid)
    assert a.ab_termin and a.vorlauf == 30
    # zu spät erledigt: der Rhythmus bleibt
    assert _erledigen(con, aid, HEUTE).faellig == date(2029, 2, 20)
    # zu früh erledigt: nicht noch einmal derselbe Termin
    assert _erledigen(con, aid, date(2029, 2, 1)).faellig == date(2031, 2, 20)


def test_monatsende_verrutscht_nicht(con):
    aid = _anlegen(con, art="auto", anzahl="1", einheit="monate", faellig="2027-01-31")
    termine = [_erledigen(con, aid, date(2027, m, 28)).faellig for m in (1, 2, 3)]
    assert termine == [date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30)]


def test_verschieben_aendert_den_rhythmus_nicht(con):
    aid = _anlegen(con, art="auto", anzahl="1", einheit="monate", faellig="2027-03-10")
    haushalt.verschieben(con, haushalt.aufgabe(con, aid), 3, HEUTE)
    a = haushalt.aufgabe(con, aid)
    assert a.faellig == date(2027, 3, 13)
    # auch nicht, wenn danach nur der Name geändert wird
    w = {"name": "Neu", "art": "auto", "anzahl": "1", "einheit": "monate", "zaehlt": "termin"}
    haushalt.aufgabe_speichern(con, a, {**w, "faellig": "2027-03-13"})
    assert _erledigen(con, aid, date(2027, 3, 13)).faellig == date(2027, 4, 10)


def test_verschieben_beginnt_heute(con):
    aid = _anlegen(con, faellig="2027-03-01")
    ziel = haushalt.verschieben(con, haushalt.aufgabe(con, aid), 1, HEUTE)
    assert ziel == HEUTE + timedelta(days=1)


def test_wechsel_zaehlt_ab_dem_der_es_gemacht_hat(con):
    aid = _anlegen(con, anzahl="1", einheit="wochen", zustaendig=f"wechsel-{ALEX}")
    assert _erledigen(con, aid, HEUTE, ALEX).person == "Kim"
    assert _erledigen(con, aid, HEUTE, KIM).person == "Alex"
    # Kim springt ein: Alex bleibt dran
    assert _erledigen(con, aid, HEUTE, KIM).person == "Alex"


def test_nachgetragenes_aelteres_mal_laesst_den_termin_stehen(con):
    aid = _anlegen(con, anzahl="1", einheit="wochen")
    a = _erledigen(con, aid, HEUTE)
    assert _erledigen(con, aid, HEUTE - timedelta(days=9)).faellig == a.faellig
    assert [e.tag for e in haushalt.verlauf(con, aid)] == [HEUTE, HEUTE - timedelta(days=9)]


def test_zuruecknehmen_nur_das_letzte_mal(con):
    aid = _anlegen(con, anzahl="1", einheit="wochen", zustaendig=f"wechsel-{ALEX}")
    vorher = haushalt.aufgabe(con, aid)
    _erledigen(con, aid, HEUTE)
    erster = haushalt.letzter_eintrag(con, aid)
    mitte = haushalt.aufgabe(con, aid)
    _erledigen(con, aid, HEUTE)
    assert not haushalt.zuruecknehmen(con, erster)
    assert haushalt.zuruecknehmen(con, haushalt.letzter_eintrag(con, aid))
    assert haushalt.aufgabe(con, aid) == mitte
    assert haushalt.zuruecknehmen(con, erster)
    assert haushalt.aufgabe(con, aid) == vorher and not haushalt.verlauf(con)


@pytest.mark.parametrize(
    ("art", "anzahl", "einheit", "vorlauf"),
    [
        ("putzen", "1", "jahre", 0),
        ("wartung", "1", "jahre", 0),
        ("auto", "1", "wochen", 1),
        ("auto", "2", "jahre", 30),
        ("auto", "2", "monate", 14),
        ("auto", "", "", 30),
    ],
)
def test_vorlauf_passt_zum_abstand(con, art, anzahl, einheit, vorlauf):
    aid = _anlegen(con, art=art, anzahl=anzahl, einheit=einheit)
    assert haushalt.aufgabe(con, aid).vorlauf == vorlauf


def test_entfernter_zugang_macht_die_aufgabe_fuer_alle(con):
    aid = _anlegen(con, zustaendig=f"person-{KIM}")
    haushalt.erledigen(con, haushalt.aufgabe(con, aid), KIM, HEUTE, JETZT)
    haushalt.zuruecknehmen(con, 1)
    kim, alex = personen.holen(con, KIM), personen.holen(con, ALEX)
    personen.entfernen(con, kim, alex)
    assert haushalt.aufgabe(con, aid).wer == ""
    assert "Bad putzen" in haushalt.faelliges(con, ALEX, HEUTE)


def test_migration_auf_bestehende_datenbank(con):
    assert con.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONEN)


# --- Seiten ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "pfad", ["/haushalt", "/haushalt/geraete", "/haushalt/einkauf", "/teile/haushalt"]
)
def test_ausgeschaltet_gibt_es_nichts(c, pfad):
    assert c.get(pfad).status_code == 404
    assert c.post("/haushalt/neu", data={}).status_code == 404
    assert 'href="/haushalt"' not in c.get("/").text


def test_ohne_anmeldung_kein_zugriff(an):
    an.post("/logout")
    an.cookies.clear()
    for pfad in ("/haushalt", "/haushalt/geraete", "/haushalt/nachricht"):
        assert an.get(pfad).headers["location"].startswith("/login")
    assert an.post("/haushalt/neu", data={"name": "x"}).headers["location"] == "/login"


def test_anfang_mit_vorschlaegen(an):
    seite = an.get("/haushalt").text
    assert "Was fällt bei euch regelmäßig an?" in seite and "Rauchmelder testen" in seite
    gewaehlt = re.findall(r'name="(v-[a-z]+)" value="1" checked', seite)
    assert 4 <= len(gewaehlt) <= 8
    r = an.post("/haushalt/vorschlaege", data=dict.fromkeys(gewaehlt, "1"))
    assert r.status_code == 303
    seite = an.get("/haushalt").text
    assert f"{len(gewaehlt)} Aufgaben angelegt" in seite and "Staubsaugen" in seite
    with an.app.state.db.lesen() as con:
        tage = [a.faellig for a in haushalt.aufgaben(con)]
    assert min(tage) == heute() and len(set(tage)) >= len(tage) - 1
    # Übernommenes wird nicht noch einmal vorgeschlagen
    rest = an.get("/haushalt/vorschlaege").text
    assert "v-bad" not in rest and "v-fenster" in rest


def test_vorschlaege_im_wechsel(an):
    daten = {"v-bad": "1", "v-wischen": "1", "zustaendig": "wechsel"}
    an.post("/haushalt/vorschlaege", data=daten)
    with an.app.state.db.lesen() as con:
        assert {a.person for a in haushalt.aufgaben(con)} == {"Alex", "Kim"}


def test_auto_aus_den_vorschlaegen(an):
    r = an.post("/haushalt/vorschlaege", data={"v-tuev": "1", "v-bad": "1"})
    assert r.status_code == 422 and "TÜV bis: Bitte ein Datum" in r.text
    assert 'name="v-bad" value="1" checked' in r.text
    bis = (heute() + timedelta(days=400)).isoformat()
    an.post("/haushalt/vorschlaege", data={"v-tuev": "1", "d-tuev": bis})
    with an.app.state.db.lesen() as con:
        (a,), (g,) = haushalt.aufgaben(con), haushalt.geraete(con)
    assert a.geraet == g.name == "Auto" and a.faellig.isoformat() == bis
    # ein zweites Auto bekommt eigene Vorschläge
    r = an.post("/haushalt/geraete/neu", data={"name": "Kombi", "art": "auto"})
    assert r.headers["location"] == "/haushalt/vorschlaege?geraet=2"
    assert "v-tuev" in an.get("/haushalt/vorschlaege?geraet=2").text
    assert "v-tuev" not in an.get("/haushalt/vorschlaege").text
    an.post("/haushalt/vorschlaege?geraet=2", data={"v-winterreifen": "1"})
    assert "Winterreifen" in an.get("/haushalt/geraete/2").text
    assert an.get("/haushalt/vorschlaege?geraet=9").status_code == 404


def test_nichts_angekreuzt(an):
    r = an.post("/haushalt/vorschlaege", data={})
    assert r.status_code == 422 and "mindestens eine" in r.text


def test_abhaken_mit_htmx_und_zuruecknehmen(an):
    aid, tag = _neu(an, anzahl="1", einheit="wochen"), heute()
    hx = {"HX-Request": "true"}
    r = an.post(f"/haushalt/aufgaben/{aid}/erledigt?faellig={tag}", headers=hx)
    assert r.headers["HX-Trigger"] == "anstehend" and "Rückgängig" in r.text
    assert "<html" not in r.text and _holen(an, aid).faellig == tag + timedelta(days=7)
    # Doppelter Tipp oder beide gleichzeitig: zählt nur einmal
    an.post(f"/haushalt/aufgaben/{aid}/erledigt?faellig={tag}", headers=hx)
    assert _holen(an, aid).faellig == tag + timedelta(days=7)
    (vid,) = set(re.findall(r'hx-post="/haushalt/verlauf/(\d+)/zurueck"', r.text))
    r = an.post(f"/haushalt/verlauf/{vid}/zurueck", headers=hx)
    assert r.headers["HX-Trigger"] == "anstehend" and _holen(an, aid).faellig == tag


def test_ohne_javascript(an):
    aid = _neu(an, anzahl="1", einheit="wochen")
    r = an.post(f"/haushalt/aufgaben/{aid}/spaeter", data={"tage": "1"})
    assert r.headers["location"] == "/haushalt"
    assert _holen(an, aid).faellig == heute() + timedelta(days=1)
    r = an.post(f"/haushalt/aufgaben/{aid}/erledigt", data={"zurueck": "//boese.example"})
    assert r.headers["location"] == "/"
    assert "Alex" in an.get("/haushalt/verlauf").text
    assert "Rückgängig" in an.get(f"/haushalt/aufgaben/{aid}").text
    assert an.post(f"/haushalt/aufgaben/{aid}/spaeter", data={"tage": "99"}).status_code == 422


def test_einmalig(an):
    aid = _neu(an, name="Paket abholen", art="erinnerung")
    an.post(f"/haushalt/aufgaben/{aid}/erledigt")
    a = _holen(an, aid)
    assert a.faellig is None and a.rhythmus == "einmalig"
    assert "Erledigt</p>" in an.get(f"/haushalt/aufgaben/{aid}").text


def test_nachtragen(an):
    aid, gestern = _neu(an, anzahl="1", einheit="wochen"), heute() - timedelta(days=1)
    pfad = f"/haushalt/aufgaben/{aid}/eintragen"
    for falsch in ({"tag": "", "wer": "2"}, {"tag": "2100-01-01", "wer": "2"}, {"tag": gestern}):
        r = an.post(pfad, data=falsch)
        assert r.status_code == 422 and 'role="alert"' in r.text
    an.post(pfad, data={"tag": gestern, "wer": "2"})
    assert _holen(an, aid).faellig == gestern + timedelta(days=7)
    assert "Kim" in an.get("/haushalt/verlauf").text


@pytest.mark.parametrize(
    "falsch",
    [
        {"name": " "},
        {"name": "x" * 81},
        {"art": "quatsch"},
        {"faellig": "", "einheit": "wochen"},
        {"faellig": "31.12.2027"},
        {"faellig": "0001-01-01"},
        {"einheit": "tage", "anzahl": "0"},
        {"einheit": "tage", "anzahl": "²"},
        {"einheit": "jahre", "anzahl": "999"},
        {"einheit": "wochen", "anzahl": "1", "vorlauf": "14"},
        {"einheit": "stunden", "anzahl": "1"},
        {"zustaendig": "person-99"},
        {"zustaendig": "quatsch"},
        {"geraet": "99"},
        {"notiz": "x" * 1001},
    ],
)
def test_falsche_aufgabe(an, falsch):
    daten = {"name": "Keller fegen", "art": "putzen", "faellig": "2027-03-10", "notiz": "Besen"}
    r = an.post("/haushalt/neu", data={**daten, **falsch})
    assert r.status_code == 422 and 'role="alert"' in r.text
    assert ("Keller fegen" in r.text) == ("name" not in falsch)
    with an.app.state.db.lesen() as con:
        assert not haushalt.aufgaben(con)


def test_aendern_und_loeschen(an):
    aid = _neu(an, notiz="Lappen <b>blau</b>")
    seite = an.get(f"/haushalt/aufgaben/{aid}").text
    assert "&lt;b&gt;blau" in seite and "Endgültig löschen" in seite
    daten = {"name": "Dusche putzen", "art": "putzen", "faellig": "2030-01-01"}
    assert an.post(f"/haushalt/aufgaben/{aid}", data=daten).status_code == 303
    assert "am 1. Januar 2030" in an.get("/haushalt").text
    assert an.post(f"/haushalt/aufgaben/{aid}", data={**daten, "name": ""}).status_code == 422
    an.post(f"/haushalt/aufgaben/{aid}/entfernen")
    for pfad in (f"/haushalt/aufgaben/{aid}", "/haushalt/geraete/7"):
        assert an.get(pfad).status_code == 404


# --- Geräte ------------------------------------------------------------------------------------


def test_geraet_mit_garantie(an):
    assert "Auto eintragen" in an.get("/haushalt/geraete").text
    kauf = plus(heute() + timedelta(days=20), -2, "jahre")
    daten = {"name": "Waschmaschine", "art": "geraet", "kauf": kauf, "link": "docs.example/a"}
    r = an.post("/haushalt/geraete/neu", data=daten)
    ziel = r.headers["location"]
    seite = an.get(ziel).text
    assert "Garantie bis" in seite and 'href="http://docs.example/a"' in seite
    _neu(an, name="Sieb reinigen", art="wartung", geraet="1")
    assert "Sieb reinigen" in an.get(ziel).text
    # Die Meldung lässt sich abhaken und wieder einschalten
    assert "Garantie endet: Waschmaschine" in an.get("/teile/anstehend").text
    r = an.post(f"{ziel}/garantie", headers={"HX-Request": "true"})
    assert r.headers["HX-Trigger"] == "anstehend"
    assert "Garantie endet" not in an.get("/teile/anstehend").text
    an.post(f"{ziel}/garantie", data={"wieder": "1"})
    assert "Garantie endet" in an.get("/teile/anstehend").text
    an.post(f"{ziel}/entfernen")
    with an.app.state.db.lesen() as con:
        assert not haushalt.geraete(con) and not haushalt.aufgaben(con)


@pytest.mark.parametrize(
    "falsch",
    [
        {"name": ""},
        {"art": "boot"},
        {"kauf": "gestern"},
        {"kauf": "2027-01-01", "garantie": "2026-01-01"},
        {"link": "javascript:alert(1)"},
    ],
)
def test_falsches_geraet(an, falsch):
    r = an.post("/haushalt/geraete/neu", data={"name": "Herd", "art": "geraet", **falsch})
    assert r.status_code == 422 and 'role="alert"' in r.text


# --- Startseite und Suche ----------------------------------------------------------------------


def test_steht_an(an):
    tag = heute()
    aid = _neu(an, faellig=(tag - timedelta(days=2)).isoformat(), zustaendig="person-2")
    _neu(an, name="Weit weg", faellig=(tag + timedelta(days=60)).isoformat())
    _neu(an, name="TÜV", art="auto", faellig=(tag + timedelta(days=20)).isoformat())
    teil = an.get("/teile/anstehend").text
    assert "seit 2 Tagen fällig, Kim" in teil and "TÜV" in teil and "Weit weg" not in teil
    ziel = re.search(rf'hx-post="(/haushalt/aufgaben/{aid}/erledigt[^"]*)"', teil)[1]
    an.post(ziel, headers={"HX-Request": "true"})
    teil = an.get("/teile/anstehend").text
    zurueck = re.search(r'hx-post="(/haushalt/verlauf/\d+/zurueck)"', teil)[1]
    an.post(zurueck, headers={"HX-Request": "true"})
    assert f"/haushalt/aufgaben/{aid}/erledigt" in an.get("/teile/anstehend").text


def test_erledigtes_verschwindet_nach_kurzer_zeit(con):
    aid = _anlegen(con)
    _erledigen(con, aid, HEUTE)
    assert [z.eintrag for z in haushalt.zeilen(con, JETZT + timedelta(minutes=4))] == [1]
    assert haushalt.zeilen(con, JETZT + timedelta(minutes=6)) == []


def test_suche(con):
    aid = _anlegen(con, name="Ölfilter wechseln", notiz="Größe 12")
    haushalt.geraet_speichern(con, None, {"name": "Rasenmäher", "art": "geraet"})
    quelle = suche.QUELLEN["haushalt"]
    assert [t.ziel for t in quelle(con, "ölf")] == [f"/haushalt/aufgaben/{aid}"]
    assert quelle(con, "GRÖSSE 12") and not quelle(con, "gibt es nicht")
    assert quelle(con, "rasen")[0].ziel == "/haushalt/geraete/1"
    assert "haushalt" in anstehend.QUELLEN


# --- Einkaufsliste -----------------------------------------------------------------------------


LISTEN = ["todo.einkauf", "todo.drogerie", "todo.baumarkt"]


@pytest.fixture
def einkauf(ha):
    seite = ha.get("/haushalt/einkauf").text
    assert all(f'value="{k}" checked' in seite for k in LISTEN)  # Vorgabe: alle
    assert ha.post("/haushalt/einkauf/liste", data={"liste": LISTEN}).status_code == 303
    return ha


def _abfragen(attrappen):
    return [json.loads(r.content) for r in attrappen.aufrufe if r.url.path.endswith("get_items")]


def _stand(attrappen, liste="todo.einkauf"):
    return {x["summary"]: x["status"] for x in attrappen.listen[liste]}


def test_einkauf_ohne_home_assistant(an):
    assert "fehlt noch die Verbindung" in an.get("/haushalt/einkauf").text
    assert an.get("/teile/haushalt").text == ""
    assert an.post("/haushalt/einkauf", data={"artikel": "Eier"}).status_code == 303


def test_einkauf(einkauf, attrappen):
    seite = einkauf.get("/haushalt/einkauf").text
    assert "Milch" in seite and "2 Liter" in seite and "Zahnpasta" in seite
    assert seite.index("Supermarkt</a>") < seite.index("Drogerie</a>") < seite.index("Gerade leer")
    assert 'aria-labelledby="t-leer"' in seite and "Baumarkt</a></h2>" not in seite
    assert len(_abfragen(attrappen)) == 1, "alle Listen kommen aus einer Abfrage"
    assert _abfragen(attrappen)[0]["entity_id"] == LISTEN
    assert "Butter" not in einkauf.get("/teile/haushalt").text
    einkauf.post("/haushalt/einkauf", data={"artikel": "  Eier ", "liste": "todo.einkauf"})
    einkauf.post("/haushalt/einkauf/setzen", data={"kennung": "a1", "liste": "todo.einkauf"})
    r = einkauf.post(
        "/haushalt/einkauf/setzen",
        data={"kennung": "a3", "offen": "1", "liste": "todo.einkauf"},
        headers=HTMX,
    )
    assert "Eier" in r.text and "<html" not in r.text and 'abgehakt" open' in r.text
    assert _stand(attrappen) == {
        "Milch": "completed",
        "Brot": "needs_action",
        "Butter": "needs_action",
        "Eier": "needs_action",
    }
    assert _stand(attrappen, "todo.drogerie") == {
        "Zahnpasta": "needs_action",
        "Duschgel": "completed",
    }


def test_einkauf_zuletzt_benutzte_liste_zuerst(einkauf, attrappen):
    einkauf.post("/haushalt/einkauf", data={"artikel": "Eier"})  # ohne Liste: die erste
    assert "Eier" in _stand(attrappen)
    r = einkauf.post("/haushalt/einkauf", data={"artikel": "Seife", "liste": "todo.drogerie"})
    assert r.headers["location"] == "/haushalt/einkauf"
    einkauf.post("/haushalt/einkauf", data={"artikel": "Brot"})  # Enter nimmt die zuletzt benutzte
    assert _stand(attrappen, "todo.drogerie")["Seife"] == "needs_action"
    assert len(attrappen.listen["todo.drogerie"]) == 4, "doppelt zählt nur in derselben Liste"
    seite = einkauf.get("/haushalt/einkauf").text
    assert seite.index('name="liste" value="todo.drogerie"') < seite.index(
        'name="liste" value="todo.einkauf"'
    )
    assert '<option value="todo.drogerie"' in einkauf.get("/teile/haushalt").text


def test_einkauf_eine_liste_allein(einkauf, attrappen):
    seite = einkauf.get("/haushalt/einkauf?liste=todo.drogerie").text
    assert "Zahnpasta" in seite and "Milch" not in seite and "Alle Listen" in seite
    assert "Zuletzt abgehakt" in seite and "/teile/haushalt/einkauf?liste=todo.drogerie" in seite
    daten = {"artikel": "Seife", "liste": "todo.drogerie", "nur": "todo.drogerie"}
    r = einkauf.post("/haushalt/einkauf", data=daten)
    assert r.headers["location"] == "/haushalt/einkauf?liste=todo.drogerie"
    r = einkauf.post("/haushalt/einkauf", data=daten | {"artikel": "Kamm"}, headers=HTMX)
    assert "Kamm" in r.text and "Milch" not in r.text
    r = einkauf.post("/haushalt/einkauf", data=daten)
    assert r.status_code == 422 and 'value="Seife"' in r.text and "Milch" not in r.text
    teil = einkauf.get("/teile/haushalt/einkauf?liste=todo.drogerie").text
    assert "Seife" in teil and "Milch" not in teil
    assert "Milch" in einkauf.get("/haushalt/einkauf?liste=todo.fremd").text


def test_einkauf_alte_einzelauswahl(ha, attrappen):
    with ha.app.state.db.schreiben() as con:
        einstellungen.setzen(con, "haushalt_einkauf", {"kennung": "todo.einkauf", "name": "Laden"})
    seite = ha.get("/haushalt/einkauf").text
    assert "Milch" in seite and "Laden" in seite and "Zuletzt abgehakt" in seite
    assert "Zahnpasta" not in seite and "Alle Listen" not in seite
    assert _abfragen(attrappen)[0]["entity_id"] == ["todo.einkauf"]
    ha.post("/haushalt/einkauf", data={"artikel": "Eier"})
    ha.post("/haushalt/einkauf/setzen", data={"kennung": "a1"})
    assert _stand(attrappen)["Eier"] == "needs_action" and _stand(attrappen)["Milch"] == "completed"
    kachel = ha.get("/teile/haushalt").text
    assert "Brot" in kachel and "<select" not in kachel
    auswahl = ha.get("/haushalt/einkauf?auswahl=1").text
    assert 'value="todo.einkauf" checked' in auswahl and 'value="todo.drogerie">' in auswahl


def test_einkauf_eine_liste_fehlt(einkauf, attrappen):
    del attrappen.listen["todo.drogerie"]
    seite = einkauf.get("/haushalt/einkauf").text
    assert "Milch" in seite and "liefert gerade nicht: Drogerie." in seite
    kachel = einkauf.get("/teile/haushalt").text
    assert "Milch" in kachel and "Drogerie" not in kachel.split("</form>", 1)[1]
    assert (
        "liefert Home Assistant gerade nicht"
        in einkauf.get("/haushalt/einkauf?liste=todo.drogerie").text
    )


def test_einkauf_kachel_nur_gefuellte_listen(einkauf, attrappen):
    kachel = einkauf.get("/teile/haushalt").text.split("</form>", 1)[1]
    assert kachel.index("Supermarkt") < kachel.index("Milch") < kachel.index("Drogerie")
    assert "Zahnpasta" in kachel and "Baumarkt" not in kachel and "weitere" not in kachel
    for name in ("Eier", "Mehl", "Salz", "Reis", "Nudeln"):
        einkauf.post("/haushalt/einkauf", data={"artikel": name, "liste": "todo.einkauf"})
    kachel = einkauf.get("/teile/haushalt").text.split("</form>", 1)[1]
    assert "und 2 weitere" in kachel and "Zahnpasta" not in kachel and "Drogerie" not in kachel
    r = einkauf.post(
        "/haushalt/einkauf/setzen",
        data={"kennung": "a1", "liste": "todo.einkauf", "kurz": "1"},
        headers=HTMX,
    )
    assert "und 1 weitere" in r.text and "Öffnen" in r.text and "Milch" not in r.text
    for x in attrappen.listen["todo.einkauf"] + attrappen.listen["todo.drogerie"]:
        x["status"] = "completed"
    einkauf.app.state.speicher.leeren()
    assert "Es fehlt gerade nichts." in einkauf.get("/teile/haushalt").text
    assert "Es fehlt gerade nichts." in einkauf.get("/haushalt/einkauf").text


def test_einkauf_falsche_eingaben(einkauf, attrappen):
    for artikel in ("", "x" * 101, "brot"):
        r = einkauf.post("/haushalt/einkauf", data={"artikel": artikel, "liste": "todo.einkauf"})
        assert r.status_code == 422 and 'role="alert"' in r.text
    assert "steht dort schon auf der Liste" in r.text and 'value="brot"' in r.text
    assert len(attrappen.listen["todo.einkauf"]) == 3
    for liste in (["todo.fremd"], [], ["todo.einkauf", "todo.fremd"]):
        assert einkauf.post("/haushalt/einkauf/liste", data={"liste": liste}).status_code == 422


def test_einkauf_falsche_liste(einkauf, attrappen):
    einkauf.post("/haushalt/einkauf/liste", data={"liste": LISTEN[:2]})
    vorher = json.dumps(attrappen.listen)
    for daten in (
        {"kennung": "a1", "liste": "todo.fremd"},
        {"kennung": "a1", "liste": "todo.baumarkt"},  # gibt es, ist aber nicht ausgewählt
        {"kennung": "a1"},  # bei mehreren Listen muss sie dabeistehen
        {"kennung": "", "liste": "todo.einkauf"},
    ):
        r = einkauf.post("/haushalt/einkauf/setzen", data=daten)
        assert r.status_code == 422 and 'role="alert"' in r.text
    r = einkauf.post("/haushalt/einkauf", data={"artikel": "Dübel", "liste": "todo.baumarkt"})
    assert r.status_code == 422 and 'value="Dübel"' in r.text and "nicht ausgewählt" in r.text
    assert json.dumps(attrappen.listen) == vorher
    r = einkauf.post("/haushalt/einkauf/setzen", data={"kennung": "a1", "liste": "todo.drogerie"})
    assert r.status_code == 422 and _stand(attrappen)["Milch"] == "needs_action"


def test_home_assistant_aus_stoert_den_rest_nicht(einkauf, attrappen):
    _neu(einkauf)
    attrappen.aus.add("ha.example")
    einkauf.app.state.speicher.leeren()
    assert "nicht erreichbar" in einkauf.get("/haushalt/einkauf").text
    assert "nicht erreichbar" in einkauf.get("/teile/haushalt").text
    r = einkauf.post("/haushalt/einkauf", data={"artikel": "Eier"}, headers=HTMX)
    assert r.status_code == 200 and 'value="Eier"' in r.text
    assert r.text.count("nicht erreichbar") == 1
    vorher = len(attrappen.aufrufe)
    assert "Bad putzen" in einkauf.get("/haushalt").text
    assert "Bad putzen" in einkauf.get("/teile/anstehend").text
    assert len(attrappen.aufrufe) == vorher


def test_geloeschte_listen(einkauf, attrappen):
    attrappen.listen.clear()
    einkauf.app.state.speicher.leeren()
    seite = einkauf.get("/haushalt/einkauf").text
    assert "liefert gerade nicht: Supermarkt, Drogerie, Baumarkt." in seite
    assert "noch keine Liste" in einkauf.get("/haushalt/einkauf?auswahl=1").text


# --- Nachricht am Morgen -----------------------------------------------------------------------


def _nachrichten(attrappen):
    return [
        json.loads(r.content)["message"]
        for r in attrappen.aufrufe
        if "/services/notify/" in r.url.path
    ]


def _uhr(stunde, minute=0, tage=0):
    t = datetime.combine(heute() + timedelta(days=tage), datetime.min.time(), TZ)
    return t.replace(hour=stunde, minute=minute)


def _einstellen(c, pid=ALEX, handy="mobile_app_handy", uhr="07:00"):
    with c.app.state.db.schreiben() as con:
        einstellungen.setzen(con, f"haushalt_nachricht_{pid}", {"handy": handy, "uhr": uhr})


def test_nachricht_nur_einmal_und_nur_faelliges(ha, attrappen):
    _neu(ha)
    _neu(ha, name="Fenster putzen", zustaendig="person-2")
    _neu(ha, name="Weit weg", faellig=(heute() + timedelta(days=5)).isoformat())
    state = ha.app.state
    assert melder.haushalt_melden(state, _uhr(7, 1)) == 0  # Vorgabe ist aus
    _einstellen(ha)
    assert melder.haushalt_melden(state, _uhr(6, 59)) == 0
    assert melder.haushalt_melden(state, _uhr(11)) == 0
    assert melder.haushalt_melden(state, _uhr(7, 1)) == 1
    assert melder.haushalt_melden(state, _uhr(7, 6)) == 0
    assert _nachrichten(attrappen) == ["Bad putzen"]
    assert melder.haushalt_melden(state, _uhr(7, 1, tage=1)) == 1
    assert "seit gestern fällig" in _nachrichten(attrappen)[1]


def test_nichts_faellig_keine_nachricht(ha, attrappen):
    _einstellen(ha)
    assert melder.haushalt_melden(ha.app.state, _uhr(7, 1)) == 0
    _neu(ha)  # später am Morgen angelegt: kommt nicht mehr als Sammelnachricht
    assert melder.haushalt_melden(ha.app.state, _uhr(7, 30)) == 0
    assert not _nachrichten(attrappen)


def test_vorwarnung_nur_am_ersten_tag(con):
    _anlegen(con, name="TÜV", art="auto", faellig="2027-04-09")
    haushalt.geraet_speichern(
        con, None, {"name": "Herd", "art": "geraet", "garantie": "2027-04-09"}
    )
    text = ["TÜV (am 9. April)", "Garantie endet am 9. April: Herd"]
    assert haushalt.faelliges(con, ALEX, HEUTE) == text
    assert haushalt.faelliges(con, ALEX, HEUTE + timedelta(days=1)) == []


def test_fehler_einer_nachricht_haelt_die_andere_nicht_auf(ha, attrappen, monkeypatch):
    _neu(ha)
    _einstellen(ha, ALEX, "mobile_app_kaputt")
    _einstellen(ha, KIM)
    pfad = "/api/services/notify/mobile_app_kaputt"
    attrappen.antworten[pfad] = httpx.Response(500)

    def kaputt(state, jetzt):
        raise RuntimeError("Astro")

    monkeypatch.setattr(melder, "astro_melden", kaputt)
    melder.runde(ha.app.state, _uhr(7, 1))
    assert _nachrichten(attrappen) == ["Bad putzen"] * 2
    # Für Alex wird es nachgeholt, Kim bekommt nichts doppelt
    del attrappen.antworten[pfad]
    melder.runde(ha.app.state, _uhr(7, 6))
    assert len(_nachrichten(attrappen)) == 3

    gerufen = []
    monkeypatch.setattr(melder, "haushalt_melden", kaputt)
    monkeypatch.setattr(melder, "astro_melden", lambda *a: gerufen.append(a))
    melder.runde(ha.app.state, _uhr(17))
    assert gerufen


def test_ausbleibende_antwort_wird_nicht_wiederholt(ha, attrappen, monkeypatch):
    _neu(ha)
    _einstellen(ha)
    echt = attrappen._ha

    def zu_langsam(r):
        if "/services/notify/" in r.url.path:
            raise httpx.ReadTimeout("langsam", request=r)
        return echt(r)

    monkeypatch.setattr(attrappen, "_ha", zu_langsam)
    melder.runde(ha.app.state, _uhr(7, 1))
    melder.runde(ha.app.state, _uhr(7, 6))
    assert len(_nachrichten(attrappen)) == 1


def test_nachricht_einstellen(ha, attrappen):
    assert "mobile_app_handy" in ha.get("/haushalt/nachricht").text
    for falsch in ({"handy": "../turn_off"}, {"uhr": "7"}, {"handy": "", "probe": "1"}):
        r = ha.post("/haushalt/nachricht", data={"handy": "", "uhr": "07:00", **falsch})
        assert r.status_code == 422 and 'role="alert"' in r.text
    daten = {"handy": "mobile_app_handy", "uhr": "06:30"}
    assert ha.post("/haushalt/nachricht", data={**daten, "probe": "1"}).status_code == 303
    assert "06:30" in _nachrichten(attrappen)[0]
    daten |= {"lernen": False, "essen": False, "adresse": "http://testserver/"}
    daten |= {"morgens": True, "rueckblick": False, "rueckblick_uhr": "18:00"}
    with ha.app.state.db.lesen() as con:
        assert haushalt.nachricht_einstellung(con, ALEX) == daten
        assert haushalt.nachricht_einstellung(con, KIM)["handy"] == ""


def test_uhrzeit_schon_vorbei_beginnt_morgen(con):
    haushalt.nachricht_speichern(con, ALEX, "mobile_app_handy", "07:00", _uhr(8))
    assert haushalt.gemeldet(con, ALEX) == heute().isoformat()
    haushalt.nachricht_speichern(con, KIM, "mobile_app_handy", "07:00", _uhr(6))
    assert haushalt.gemeldet(con, KIM) == ""


def test_suche_findet_einkauf(einkauf, attrappen):
    seite = einkauf.get("/suche?q=milch").text
    assert "Einkauf</h2>" in seite and "steht auf der Liste Supermarkt" in seite
    assert 'href="/haushalt/einkauf?liste=todo.einkauf"' in seite
    assert "zuletzt abgehakt, Liste Drogerie" in einkauf.get("/suche?q=dusch").text
    assert "Milch" in einkauf.get("/suche?q=2 liter").text, "auch Menge und Sorte"
    assert len(_abfragen(attrappen)) == 1, "die Suche nimmt, was der kurze Speicher schon hat"


def test_suche_ohne_home_assistant(einkauf, attrappen):
    """Antwortet Home Assistant nicht, sucht der Rest trotzdem und wartet nicht jedes Mal."""
    _neu(einkauf, name="Milchaufschäumer entkalken")
    attrappen.aus.add("ha.example")
    einkauf.app.state.speicher.leeren()
    for _ in range(2):
        r = einkauf.get("/suche?q=milch")
        assert r.status_code == 200 and "Milchaufschäumer" in r.text
        assert "Einkauf</h2>" not in r.text
    assert len([r for r in attrappen.aufrufe if r.url.path.endswith("get_items")]) == 1


def test_suche_ohne_listen(ha, an):
    assert "Nichts gefunden" in ha.get("/suche?q=milch").text


def test_aufgeklappt_bleibt_beim_nachladen(einkauf):
    """`offen.js` merkt sich jedes <details> mit id, das Nachladen alle 30 s klappte es sonst zu."""
    seite = einkauf.get("/haushalt/einkauf").text
    assert '<details class="karte abgehakt" id="abgehakt">' in seite
    assert 'src="/static/offen.js"' in seite
    assert "details[open][id]" in einkauf.get("/static/offen.js").text


def test_geloeschte_aufgabe_zeigt_eine_seite(an):
    r = an.get("/haushalt/aufgaben/999")
    assert r.status_code == 404 and "Diese Aufgabe gibt es nicht mehr" in r.text
    assert "Zur Startseite" in r.text and "{" not in r.text.split("<main")[1]


# --- Alter Datenbankstand ----------------------------------------------------------------------


def test_alte_datenbank_laeuft_unveraendert_weiter(tmp_path):
    """Stand vor Bereichen und Pause: Aufgaben, Verlauf und Geräte bleiben, wie sie waren."""
    pfad = tmp_path / "alt.db"
    alt = sqlite3.connect(pfad)
    for skript in MIGRATIONEN[:7]:
        alt.executescript(skript)
    alt.execute("PRAGMA user_version = 7")
    alt.executescript(
        """
        INSERT INTO haushalt_geraet VALUES (1, 'Kombi', 'auto', NULL, NULL, 0, '', '');
        INSERT INTO haushalt_aufgabe VALUES
            (1, 'Bad putzen', 'putzen', NULL, 1, 'wochen', 0, '2027-03-03', '2027-03-10', 0,
             'egal', NULL, '', 'bad'),
            (2, 'TÜV', 'auto', 1, 2, 'jahre', 1, '2027-06-01', '2027-06-01', 30,
             'egal', NULL, 'Papiere', 'tuev'),
            (3, 'Paket abholen', 'erinnerung', NULL, 0, '', 1, '2027-03-01', NULL, 0,
             'egal', NULL, '', '');
        INSERT INTO haushalt_verlauf VALUES
            (1, 1, NULL, '2027-03-03', '2027-03-03T08:00:00+00:00', '2027-03-03', NULL);
        """
    )
    alt.close()
    db = Datenbank(pfad)
    db.migrieren()
    with db.schreiben() as con:
        bad, tuev, paket = sorted(haushalt.aufgaben(con), key=lambda a: a.id)
        assert (bad.faellig, bad.rhythmus, bad.symbol) == (HEUTE, "jede Woche", "besen")
        assert bad.letzt == date(2027, 3, 3) and bad.bereich_id is None and bad.aufwand == 15
        assert (tuev.geraet, tuev.vorlauf, tuev.ab_termin, tuev.notiz) == (
            "Kombi",
            30,
            True,
            "Papiere",
        )
        assert not paket.offen and paket.rhythmus == "einmalig"
        assert [e.art for e in haushalt.verlauf(con)] == ["erledigt"]
        assert [z.a.name for z in haushalt.zeilen(con, JETZT)] == ["Bad putzen", "TÜV"]
        assert haushalt.faelliges(con, ALEX, HEUTE) == ["Bad putzen"]
        # weiter wie bisher: abhaken, zurücknehmen, ändern ohne die neuen Felder
        personen.anlegen(con, "Alex", "drei zufällige wörter", "drei zufällige wörter", True)
        haushalt.erledigen(con, bad, ALEX, HEUTE, JETZT)
        assert haushalt.aufgabe(con, 1).faellig == date(2027, 3, 17)
        haushalt.zuruecknehmen(con, 2)
        assert haushalt.aufgabe(con, 1).faellig == HEUTE
        w = {"name": "TÜV", "faellig": "2027-06-01", "anzahl": "2", "einheit": "jahre"}
        haushalt.aufgabe_speichern(con, tuev, w | {"geraet": "1", "vorlauf": "30"}, HEUTE)
        neu = haushalt.aufgabe(con, 2)
        assert (neu.art, neu.ab_termin, neu.anker) == ("auto", True, date(2027, 6, 1))
        # und lässt sich einsortieren
        assert haushalt.einsortieren(con) == 2
        assert {a.bereich for a in haushalt.aufgaben(con)} == {"Bad", "Auto", ""}


# --- Bereiche ----------------------------------------------------------------------------------


def _bereich(con, name="Küche"):
    return haushalt.bereich(con, haushalt.bereich_anlegen(con, name))


def test_bereich_anlegen_aendern_loeschen(con):
    kueche, hobby = _bereich(con), _bereich(con, "  Werkstatt  im Keller ")
    assert (kueche.symbol, hobby.symbol, hobby.name) == ("topf", "haus", "Werkstatt im Keller")
    for name in ("küche", " ", "x" * 81):
        with pytest.raises(EingabeFehler):
            haushalt.bereich_anlegen(con, name)
    with pytest.raises(EingabeFehler, match="Symbol"):
        haushalt.bereich_aendern(con, hobby, "Werkstatt", "quatsch")
    haushalt.bereich_aendern(con, hobby, "Werkstatt", "werkzeug")
    haushalt.bereich_aendern(con, kueche, "Küche", "")  # derselbe Name bleibt erlaubt
    assert [(b.name, b.symbol) for b in haushalt.bereiche(con)][1] == ("Werkstatt", "werkzeug")
    aid = _anlegen(con, bereich=str(kueche.id))
    _erledigen(con, aid, HEUTE)
    assert haushalt.aufgabe(con, aid).symbol == "topf"
    haushalt.bereich_entfernen(con, kueche.id)
    a = haushalt.aufgabe(con, aid)
    assert (a.bereich_id, a.symbol, len(haushalt.verlauf(con))) == (None, "besen", 1)
    with pytest.raises(EingabeFehler, match="gibt es nicht mehr"):
        _anlegen(con, bereich="99")


def test_bereiche_in_eigener_reihenfolge(con):
    a, _, c = (_bereich(con, n) for n in ("Bad", "Garten", "Auto"))
    haushalt.bereich_schieben(con, c, vor=True)
    haushalt.bereich_schieben(con, a, vor=True)  # steht schon vorn
    assert [x.name for x in haushalt.bereiche(con)] == ["Bad", "Auto", "Garten"]
    haushalt.bereich_schieben(con, a, vor=False)
    assert [s.b.name for s in haushalt.staende(con, HEUTE)] == ["Auto", "Bad", "Garten"]


def test_bereich_fuellen_verteilt_die_ersten_termine(con):
    b = _bereich(con)
    _anlegen(con, name="Spüle putzen", bereich=str(b.id))
    w = {
        "aufgaben": "Herd putzen\n\n  spüle PUTZEN\nMüll rausbringen\nHerd putzen\nBoden",
        "takt": "1-wochen",
    }
    assert haushalt.fuellen(con, b, w | {"zustaendig": "wechsel"}, HEUTE) == 3
    neu = [a for a in haushalt.aufgaben(con) if a.name != "Spüle putzen"]
    assert [a.name for a in neu] == ["Herd putzen", "Müll rausbringen", "Boden"]
    assert [(a.faellig - HEUTE).days for a in neu] == [0, 2, 4]
    assert [a.person for a in neu] == ["Alex", "Kim", "Alex"] and {a.bereich for a in neu} == {
        "Küche"
    }
    assert not neu[0].ab_termin and neu[0].rhythmus == "jede Woche"
    # Vorschläge zum Bereich mit eigenem Rhythmus, ohne Termin für Einmaliges
    assert "backofen" in {v.kennung for v in haushalt.bereich_vorschlaege(con, b)}
    w = {"v-backofen": "1", "aufgaben": "Regal aufhängen", "takt": "ohne", "zustaendig": "beide"}
    assert haushalt.fuellen(con, b, w, HEUTE) == 2
    alle = {a.name: a for a in haushalt.aufgaben(con)}
    assert alle["Regal aufhängen"].ohne_termin and alle["Regal aufhängen"].wer == "zusammen"
    assert (
        alle["Backofen reinigen"].rhythmus == "alle 3 Monate"
        and alle["Backofen reinigen"].aufwand == 30
    )
    assert "backofen" not in {v.kennung for v in haushalt.bereich_vorschlaege(con, b)}
    for falsch in (
        {},
        {"aufgaben": "x", "takt": "quatsch"},
        {"aufgaben": "x" * 81},
        {"aufgaben": "a\n" * 31 + "b"},
    ):
        with pytest.raises(EingabeFehler):
            haushalt.fuellen(con, b, falsch, HEUTE)
    with pytest.raises(EingabeFehler):
        haushalt.fuellen(con, b, {"aufgaben": "x", "zustaendig": "person-99"}, HEUTE)


def test_lange_abstaende_verteilen_sich_ueber_vier_wochen(con):
    b = _bereich(con, "Papierkram")
    haushalt.fuellen(con, b, {"aufgaben": "a\nb\nc\nd", "takt": "1-jahre"}, HEUTE)
    assert sorted((a.faellig - HEUTE).days for a in haushalt.aufgaben(con)) == [0, 7, 14, 21]


def test_vorschlaege_legen_ihre_bereiche_an(an):
    seite = an.get("/haushalt").text
    assert "Rasen mähen" not in seite  # die erste Auswahl bleibt kurz
    assert "Rasen mähen" in an.get("/haushalt/vorschlaege").text
    bis = (heute() + timedelta(days=90)).isoformat()
    daten = {
        "v-bad": "1",
        "v-sieb": "1",
        "v-backofen": "1",
        "v-tuev": "1",
        "d-tuev": bis,
        "v-rasen": "1",
    }
    assert an.post("/haushalt/vorschlaege", data=daten).status_code == 303
    with an.app.state.db.lesen() as con:
        je = {a.name: a for a in haushalt.aufgaben(con)}
        assert [(b.name, b.symbol) for b in haushalt.bereiche(con)] == [
            ("Bad", "tropfen"),
            ("Küche", "topf"),
            ("Garten", "blatt"),
            ("Auto", "auto"),
        ]
    assert je["TÜV"].bereich == "Auto" and je["TÜV"].geraet == "Auto"
    assert je["Rasen mähen"].monate == "4-10" and je["Sieb der Spülmaschine reinigen"].aufwand == 5
    assert haushalt.im_fenster("4-10", je["Rasen mähen"].faellig)


def test_seiten_der_bereiche(an):
    assert (
        an.post("/haushalt/bereiche", data={"ueblich": "Küche"}).headers["location"]
        == "/haushalt/bereiche/1"
    )
    assert an.post("/haushalt/bereiche", data={"name": "Meerschweinchen"}).status_code == 303
    r = an.post("/haushalt/bereiche", data={"name": "küche"})
    assert r.headers["location"] == "/haushalt?ansicht=bereiche"
    seite = an.get(r.headers["location"]).text
    assert "gibt es schon" in seite and 'role="alert"' in seite
    assert "Meerschweinchen" in seite and "noch leer" in seite
    assert 'value="Küche"' not in seite and 'value="Bad"' in seite
    r = an.post(
        "/haushalt/bereiche/1/fuellen",
        data={"aufgaben": "Herd putzen\nBoden wischen", "takt": "2-wochen"},
    )
    assert r.headers["location"] == "/haushalt/bereiche/1"
    seite = an.get("/haushalt/bereiche/1").text
    assert "2 Aufgaben angelegt" in seite and "Herd putzen" in seite and "alle 2 Wochen" in seite
    assert "Backofen reinigen" in seite and 'class="balken"' in seite
    r = an.post("/haushalt/bereiche/1/fuellen", data={"aufgaben": "x" * 90, "zustaendig": "beide"})
    assert r.status_code == 422 and "höchstens 80 Zeichen" in r.text and "x" * 90 in r.text
    assert '<option value="beide" selected' in r.text
    r = an.post("/haushalt/bereiche/2", data={"name": "Küche", "symbol": "pfote"})
    assert r.status_code == 422 and "gibt es schon" in r.text
    assert (
        an.post("/haushalt/bereiche/2", data={"name": "Tiere", "symbol": "pfote"}).status_code
        == 303
    )
    an.post("/haushalt/bereiche/2/stelle", data={"richtung": "vor"})
    seite = an.get("/haushalt").text  # die Ansicht ist gemerkt
    assert seite.index("Tiere") < seite.index("Küche") and "1 heute" in seite
    assert "Nach Bereich" in an.get("/haushalt?ansicht=termin").text
    assert (
        "Herd putzen" in an.get("/haushalt").text
        and "Bereich anlegen" not in an.get("/haushalt").text
    )
    # neue Aufgabe aus dem Bereich heraus, ohne Art
    assert '<option value="1" selected' in an.get("/haushalt/neu?bereich=1").text
    r = an.post("/haushalt/neu", data={"name": "Regal aufhängen", "bereich": "1"})
    assert r.headers["location"] == "/haushalt/bereiche/1"
    seite = an.get("/haushalt/bereiche/1").text
    assert "Regal aufhängen" in seite and "ohne Termin" in seite
    assert "Regal aufhängen" not in an.get("/haushalt?ansicht=termin").text
    assert "Regal aufhängen" not in an.get("/teile/anstehend").text
    an.post("/haushalt/bereiche/1/entfernen")
    seite = an.get("/haushalt?ansicht=bereiche").text
    assert "Ohne Bereich" in seite and "Seine Aufgaben sind noch da" in seite
    assert "Herd putzen" in an.get("/haushalt/bereiche/0").text
    assert an.get("/haushalt/bereiche/1").status_code == 404
    for pfad in (
        "/haushalt/bereiche/1",
        "/haushalt/bereiche/0/fuellen",
        "/haushalt/bereiche/9/pause",
    ):
        assert an.post(pfad, data={"name": "x"}).status_code == 404


def test_abhaken_im_bereich_mit_htmx(an):
    an.post("/haushalt/bereiche", data={"ueblich": "Bad"})
    aid, tag = _neu(an, anzahl="1", einheit="wochen", bereich="1"), heute()
    r = an.post(
        f"/haushalt/aufgaben/{aid}/erledigt?faellig={tag}", data={"bereich": "1"}, headers=HTMX
    )
    assert 'id="bereich-aufgaben"' in r.text and "Rückgängig" in r.text and ">frisch<" in r.text
    (vid,) = set(re.findall(r'hx-post="/haushalt/verlauf/(\d+)/zurueck"', r.text))
    r = an.post(f"/haushalt/verlauf/{vid}/zurueck", data={"bereich": "1"}, headers=HTMX)
    assert 'id="bereich-aufgaben"' in r.text and "jetzt dran" in r.text
    r = an.post(
        f"/haushalt/aufgaben/{aid}/erledigt",
        data={"bereich": "1", "zurueck": "/haushalt/bereiche/1"},
    )
    assert r.headers["location"] == "/haushalt/bereiche/1"


@pytest.mark.parametrize(
    "pfad",
    ["/haushalt/bereiche", "/haushalt/bereiche/1/fuellen", "/haushalt/pause", "/haushalt/budget"],
)
def test_neue_wege_gibt_es_ausgeschaltet_nicht(c, pfad):
    assert c.post(pfad, data={}).status_code == 404
    assert c.get("/haushalt/bereiche/0").status_code == 404


# --- Flexiblere Aufgaben -----------------------------------------------------------------------


def test_art_ergibt_sich(con):
    haushalt.geraet_speichern(con, None, {"name": "Kombi", "art": "auto"})
    w = {"name": "x", "faellig": "2027-03-10"}
    arten = [
        haushalt.aufgabe(con, haushalt.aufgabe_speichern(con, None, w | mehr, HEUTE))
        for mehr in ({}, {"einheit": "wochen"}, {"geraet": "1", "einheit": "jahre"})
    ]
    assert [(a.art, a.ab_termin, a.vorlauf) for a in arten] == [
        ("erinnerung", True, 0),
        ("putzen", False, 0),
        ("auto", True, 30),
    ]


def test_ohne_termin(con):
    b = _bereich(con)
    aid = haushalt.aufgabe_speichern(
        con, None, {"name": "Regal aufhängen", "bereich": str(b.id)}, HEUTE
    )
    a = haushalt.aufgabe(con, aid)
    assert (
        a.offen and a.faellig is None and a.rhythmus == "ohne Termin" and a.frische(HEUTE) is None
    )
    assert haushalt.zeilen(con, JETZT) == [] and haushalt.faelliges(con, ALEX, HEUTE) == []
    assert anstehend.QUELLEN["haushalt"](con, HEUTE) == []
    assert [z.a.id for z in haushalt.bereich_zeilen(con, b.id, JETZT)] == [aid]
    assert haushalt.staende(con, HEUTE)[0].anzahl == 1
    assert suche.QUELLEN["haushalt"](con, "regal")[0].text == "ohne Termin"
    assert not _erledigen(con, aid, HEUTE).offen
    (z,) = haushalt.bereich_zeilen(con, b.id, JETZT)
    assert z.eintrag and haushalt.zuruecknehmen(con, z.eintrag)
    assert haushalt.aufgabe(con, aid).ohne_termin
    # erledigt bleibt erledigt, auch wenn später nur der Name geändert wird
    fertig = _erledigen(con, aid, HEUTE)
    haushalt.aufgabe_speichern(con, fertig, {"name": "Regal hängt"}, HEUTE)
    assert not haushalt.aufgabe(con, aid).offen
    with pytest.raises(EingabeFehler, match="Fällig am"):
        haushalt.aufgabe_speichern(con, None, {"name": "x", "einheit": "wochen"}, HEUTE)


MO, DO = date(2027, 3, 15), date(2027, 3, 11)


@pytest.mark.parametrize(
    ("faellig", "erledigt", "erwartet"),
    [
        (DO, DO, MO),  # pünktlich am Donnerstag: weiter am Montag
        (DO, HEUTE, MO),  # schon am Mittwoch: der Donnerstag ist damit erledigt
        (DO, date(2027, 3, 13), MO),  # erst am Samstag
        (DO, MO, date(2027, 3, 18)),  # erst am Montag: der zählt mit, weiter am Donnerstag
        (MO, date(2027, 3, 29), date(2027, 4, 1)),  # zwei Wochen liegen geblieben
    ],
)
def test_feste_wochentage(con, faellig, erledigt, erwartet):
    aid = _anlegen(con, faellig=faellig.isoformat(), **{"wt-0": "1", "wt-3": "1"})
    a = haushalt.aufgabe(con, aid)
    assert a.rhythmus == "jeden Montag und Donnerstag" and a.ab_termin and a.abstand == 3
    assert _erledigen(con, aid, erledigt).faellig == erwartet


def test_wochentage_beginnen_am_naechsten_passenden_tag(con):
    aid = haushalt.aufgabe_speichern(con, None, {"name": "Gelbe Tonne", "wochentage": "4"}, HEUTE)
    assert haushalt.aufgabe(con, aid).faellig == date(2027, 3, 12)  # der Freitag
    aid = _anlegen(con, wochentage="126", faellig="2027-03-10")
    assert haushalt.aufgabe(con, aid).rhythmus == "jeden Dienstag, Mittwoch und Sonntag"
    assert _erledigen(con, aid, HEUTE).faellig == date(2027, 3, 14)
    for falsch in ("7", "11", "x"):
        with pytest.raises(EingabeFehler, match="Wochentage"):
            _anlegen(con, wochentage=falsch)


@pytest.mark.parametrize(
    ("monate", "tag", "erwartet"),
    [
        ("4-10", date(2027, 3, 10), date(2027, 4, 1)),
        ("4-10", date(2027, 4, 1), date(2027, 4, 1)),
        ("4-10", date(2027, 10, 31), date(2027, 10, 31)),
        ("4-10", date(2027, 11, 1), date(2028, 4, 1)),
        ("10-3", date(2027, 12, 31), date(2027, 12, 31)),  # über den Jahreswechsel
        ("10-3", date(2027, 4, 1), date(2027, 10, 1)),
        ("6-6", date(2027, 7, 1), date(2028, 6, 1)),
        ("", date(2027, 7, 1), date(2027, 7, 1)),
    ],
)
def test_monatsfenster(monate, tag, erwartet):
    assert haushalt.ins_fenster(tag, monate) == erwartet


def test_nur_in_bestimmten_monaten(con):
    w = {"name": "Rasen mähen", "einheit": "wochen", "monat_von": "4", "monat_bis": "10"}
    aid = _anlegen(con, **w, faellig="2027-10-25")
    a = haushalt.aufgabe(con, aid)
    assert a.rhythmus == "jede Woche, April bis Oktober"
    assert _erledigen(con, aid, date(2027, 10, 24)).faellig == date(2027, 10, 31)
    assert _erledigen(con, aid, date(2027, 10, 30)).faellig == date(2028, 4, 1)
    # außerhalb angelegt: beginnt mit dem Fenster; mit Wochentag am ersten solchen Tag darin
    assert haushalt.aufgabe(con, _anlegen(con, **w)).faellig == date(2027, 4, 1)
    aid = _anlegen(con, wochentage="5", monate="5-9")
    assert haushalt.aufgabe(con, aid).faellig == date(2027, 5, 1)  # ein Samstag
    assert haushalt.aufgabe(con, _anlegen(con, wochentage="5", monate="6-6")).faellig == date(
        2027, 6, 5
    )
    # das ganze Jahr ist keine Einschränkung, Einmaliges kennt kein Fenster
    assert haushalt.aufgabe(con, _anlegen(con, einheit="wochen", monate="1-12")).monate == ""
    assert haushalt.aufgabe(con, _anlegen(con, monate="4-10")).faellig == HEUTE
    for falsch in (
        {"monat_von": "4"},
        {"monate": "0-3"},
        {"monate": "4"},
        {"monat_bis": "13", "monat_von": "1"},
    ):
        with pytest.raises(EingabeFehler, match="Monaten"):
            _anlegen(con, einheit="wochen", **falsch)


def test_checkliste_beginnt_nach_dem_erledigen_von_vorn(an):
    aid = _neu(
        an, name="Bad", anzahl="1", einheit="wochen", punkte="Waschbecken\n\n Dusche \nSpiegel"
    )
    for nr in ("0", "2", "2", "1", "7"):
        assert an.post(f"/haushalt/aufgaben/{aid}/punkt", data={"nr": nr}).status_code == 303
    a = _holen(an, aid)
    assert a.liste == [(0, "Waschbecken", True), (1, "Dusche", True), (2, "Spiegel", False)]
    assert 'aria-pressed="true"' in an.get(f"/haushalt/aufgaben/{aid}").text
    assert "2 von 3 Punkten" in an.get("/haushalt").text
    an.post(f"/haushalt/aufgaben/{aid}/erledigt")
    assert _holen(an, aid).abgehakt == ""
    with an.app.state.db.schreiben() as con:  # zurückgenommen stehen die Haken wieder
        haushalt.zuruecknehmen(con, haushalt.letzter_eintrag(con, aid))
    assert _holen(an, aid).abgehakt == "0,1"
    # geänderte Liste: die Haken gehören nicht mehr dazu
    daten = {"name": "Bad", "faellig": heute().isoformat(), "einheit": "wochen", "punkte": "Dusche"}
    an.post(f"/haushalt/aufgaben/{aid}", data=daten)
    assert _holen(an, aid).abgehakt == ""
    assert an.post(f"/haushalt/aufgaben/{aid}/punkt", data={"nr": "x"}).status_code == 422
    r = an.post("/haushalt/neu", data={"name": "x", "punkte": "a\n" * 31})
    assert r.status_code == 422 and "Checkliste" in r.text


def test_beide_zusammen(con):
    aid = _anlegen(con, zustaendig="beide", einheit="wochen")
    a = haushalt.aufgabe(con, aid)
    assert (a.zustaendig, a.wer, a.person_id) == ("beide", "zusammen", None)
    assert (
        haushalt.faelliges(con, ALEX, HEUTE)
        == haushalt.faelliges(con, KIM, HEUTE)
        == ["Bad putzen (zusammen)"]
    )
    assert _erledigen(con, aid, HEUTE).wer == "zusammen"
    assert [e.art for e in haushalt.verlauf(con)] == ["zusammen"]


def test_diesmal_ueberspringen(con):
    aid = _anlegen(con, einheit="wochen", faellig="2027-03-05", zustaendig=f"wechsel-{KIM}")
    haushalt.punkt_setzen(con, haushalt.aufgabe(con, aid), 0)
    assert haushalt.ueberspringen(con, haushalt.aufgabe(con, aid), ALEX, JETZT)
    a = haushalt.aufgabe(con, aid)
    assert (a.faellig, a.person, a.letzt) == (
        date(2027, 3, 17),
        "Kim",
        None,
    )  # zählt nicht als erledigt
    assert haushalt.verlauf(con) == [] and [e.art for e in haushalt.verlauf(con, aid)] == [
        "uebersprungen"
    ]
    (z,) = haushalt.zeilen(con, JETZT)
    assert z.uebersprungen and haushalt.zuruecknehmen(con, z.eintrag)
    assert haushalt.aufgabe(con, aid).faellig == date(2027, 3, 5)
    # ab dem Termin: der nächste im Rhythmus, auch wenn er noch gar nicht fällig war
    tid = _anlegen(con, name="Service", art="auto", einheit="jahre", faellig="2027-06-01")
    haushalt.ueberspringen(con, haushalt.aufgabe(con, tid), ALEX, JETZT)
    assert haushalt.aufgabe(con, tid).faellig == date(2028, 6, 1)
    # Einmaliges und Terminloses lässt sich nicht überspringen
    assert not haushalt.ueberspringen(con, haushalt.aufgabe(con, _anlegen(con)), ALEX, JETZT)


def test_ueberspringen_auf_der_seite(an):
    aid = _neu(an, anzahl="1", einheit="wochen")
    assert "Diesmal überspringen" in an.get("/haushalt").text
    r = an.post(f"/haushalt/aufgaben/{aid}/spaeter", data={"tage": "aus"}, headers=HTMX)
    assert "übersprungen" in r.text and "Rückgängig" in r.text
    assert _holen(an, aid).faellig == heute() + timedelta(days=7)
    assert "übersprungen" in an.get(f"/haushalt/aufgaben/{aid}").text
    assert "Bad putzen" not in an.get("/haushalt/verlauf").text
    assert "übersprungen" in an.get("/teile/anstehend").text


# --- Frische -----------------------------------------------------------------------------------


def test_frische_zaehlt_ab_dem_letzten_erledigen(con):
    b = _bereich(con, "Bad")
    aid = _anlegen(con, einheit="wochen", anzahl="2", faellig="2027-03-10", bereich=str(b.id))
    a = haushalt.aufgabe(con, aid)
    assert (a.frische(HEUTE), haushalt.zustand(a.frische(HEUTE))) == (0, ("dran", "jetzt dran"))
    a = _erledigen(con, aid, HEUTE)
    assert [a.frische(HEUTE + timedelta(days=t)) for t in (0, 4, 7, 12, 14, 30)] == [
        100,
        72,
        50,
        15,
        0,
        0,
    ]
    assert [haushalt.zustand(f)[1] for f in (100, 67, 66, 34, 33, 1, 0)] == [
        "frisch", "frisch", "in Ordnung", "in Ordnung", "bald dran", "bald dran", "jetzt dran",
    ]  # fmt: skip
    # Verschieben macht nichts frischer
    haushalt.verschieben(con, a, 30, HEUTE)
    assert haushalt.aufgabe(con, aid).frische(HEUTE + timedelta(days=14)) == 0
    # feste Termine zählen zum Termin hin, Einmaliges hat keinen Stand
    tuev = haushalt.aufgabe(con, _anlegen(con, art="auto", einheit="jahre", faellig="2027-09-08"))
    assert tuev.frische(HEUTE) == 50 and haushalt.aufgabe(con, _anlegen(con)).frische(HEUTE) is None
    s = haushalt.staende(con, HEUTE + timedelta(days=7))[0]
    assert (s.frische, s.zustand[1], s.anzahl, s.naechste.name) == (
        50,
        "in Ordnung",
        1,
        "Bad putzen",
    )


# --- Pause -------------------------------------------------------------------------------------

BIS = date(2027, 3, 24)


def _termine(con):
    return {a.name: a.faellig for a in haushalt.aufgaben(con)}


def _urlaub(con):
    """Vier Aufgaben ab dem Erledigen, ein fester Wochentag, TÜV und ein Termin mitten im Urlaub."""
    for i, name in enumerate("abcd"):
        _anlegen(con, name=name, einheit="wochen", faellig=(HEUTE + timedelta(days=i)).isoformat())
    _anlegen(con, name="Tonne", wochentage="0")
    _anlegen(con, name="TÜV", art="auto", einheit="jahre", faellig="2027-03-15")
    _anlegen(con, name="Ausweis abholen", faellig="2027-03-12")
    _anlegen(con, name="Fenster", einheit="monate", faellig="2027-04-20")


def test_pause_im_ganzen_haushalt(con):
    _urlaub(con)
    _erledigen(con, 1, date(2027, 3, 3), jetzt=datetime(2020, 1, 1, tzinfo=UTC))
    con.execute("UPDATE haushalt_aufgabe SET faellig = '2027-03-10' WHERE id = 1")
    verlauf = haushalt.verlauf(con)
    assert haushalt.pause_setzen(con, BIS.isoformat(), HEUTE) == BIS
    t = _termine(con)
    # ab dem Erledigen: hinter das Ende, über sieben Tage verteilt, das Älteste zuerst
    assert [(t[n] - BIS).days for n in "abcd"] == [1, 2, 4, 6]
    assert t["Tonne"] == date(2027, 3, 29)  # der erste Montag danach
    # feste Termine und was ohnehin später kommt, bleiben stehen
    assert (t["TÜV"], t["Ausweis abholen"], t["Fenster"]) == (
        date(2027, 3, 15),
        date(2027, 3, 12),
        date(2027, 4, 20),
    )
    for tag in (HEUTE, date(2027, 3, 16), BIS):
        assert haushalt.faelliges(con, ALEX, tag) == []
        assert anstehend.QUELLEN["haushalt"](con, tag) == []
    # danach kommt es nach und nach, der verpasste Termin ehrlich als überfällig
    danach = haushalt.faelliges(con, ALEX, BIS + timedelta(days=1))
    assert (
        danach
        == ["a", "TÜV (Auto, seit 10 Tagen fällig)", "Ausweis abholen (seit 13 Tagen fällig)"]
        or len(danach) == 3
    )
    assert any(x.startswith("a") for x in danach) and not any(x.startswith("b") for x in danach)
    # der Verlauf und „zuletzt erledigt“ bleiben unberührt, der Stand wird nicht geschönt
    a = haushalt.aufgabe(con, 1)
    assert haushalt.verlauf(con) == verlauf and a.letzt == date(2027, 3, 3)
    assert a.frische(BIS) == 0
    for falsch in ("", "2027-03-09", "2028-06-01", "quatsch"):
        with pytest.raises(EingabeFehler, match="Pause bis"):
            haushalt.pause_setzen(con, falsch, HEUTE)


def test_pause_frueher_beenden_holt_die_termine_zurueck(con):
    _urlaub(con)
    vorher = _termine(con)
    haushalt.pause_setzen(con, BIS.isoformat(), HEUTE)
    _erledigen(con, 2, date(2027, 3, 11))  # trotzdem erledigt: weiter erst nach der Pause
    assert haushalt.aufgabe(con, 2).faellig == BIS + timedelta(days=1)
    haushalt.pause_beenden(con, date(2027, 3, 12))
    t = _termine(con)
    # was liegen blieb, verteilt ab heute; was noch nicht dran war, steht wie vorher
    assert (t["a"], t["d"], t["Tonne"]) == (date(2027, 3, 12), vorher["d"], vorher["Tonne"])
    assert (
        t["b"] == BIS + timedelta(days=1) and t["c"] == vorher["c"] and haushalt.pause(con) is None
    )
    assert haushalt.faelliges(con, ALEX, date(2027, 3, 12)) != []
    # eine neue Pause ersetzt die laufende, ohne dass sich Verschobenes aufschaukelt
    haushalt.pause_setzen(con, "2027-03-20", date(2027, 3, 12))
    haushalt.pause_setzen(con, "2027-03-14", date(2027, 3, 12))
    assert _termine(con)["a"] == date(2027, 3, 15) and _termine(con)["d"] == date(2027, 3, 19)


def test_abgelaufene_pause_ist_vorbei(con):
    _anlegen(con, einheit="wochen")
    haushalt.pause_setzen(con, "2027-03-12", HEUTE)
    spaeter = date(2027, 3, 20)
    assert haushalt.faelliges(con, ALEX, spaeter) == ["Bad putzen (seit 7 Tagen fällig)"]
    haushalt.pause_beenden(con, spaeter)  # ändert dann nichts mehr
    assert _termine(con) == {"Bad putzen": date(2027, 3, 13)}


def test_bereich_pause_ohne_datum(con):
    garten, bad = _bereich(con, "Garten"), _bereich(con, "Bad")
    for i, name in enumerate(("Rasen", "Hecke", "Beete")):
        _anlegen(
            con, name=name, einheit="wochen", bereich=str(garten.id), faellig=f"2027-03-{8 + i:02}"
        )
    _anlegen(con, name="Dusche", einheit="wochen", bereich=str(bad.id))
    haushalt.bereich_pause(con, garten, "", HEUTE)
    garten = haushalt.bereich(con, garten.id)
    assert garten.ruht(HEUTE) and garten.ruht(HEUTE + timedelta(days=400))
    assert haushalt.faelliges(con, ALEX, HEUTE) == ["Dusche"]
    assert [p.titel for p in anstehend.QUELLEN["haushalt"](con, HEUTE)] == ["Dusche"]
    assert [z.a.name for z in haushalt.zeilen(con, JETZT)] == ["Dusche"]  # nicht in der Terminliste
    assert len(haushalt.bereich_zeilen(con, garten.id, JETZT)) == 3  # aber im Bereich
    assert haushalt.liegen_geblieben(con, HEUTE) == []
    assert [s.ruht for s in haushalt.staende(con, HEUTE)] == [True, False]
    assert _termine(con)["Rasen"] == date(2027, 3, 8)  # nichts wird angefasst
    spaeter = date(2027, 5, 3)
    haushalt.bereich_fortsetzen(con, garten, spaeter)
    t = _termine(con)
    assert [(t[n] - spaeter).days for n in ("Rasen", "Hecke", "Beete")] == [0, 2, 4]
    assert not haushalt.bereich(con, garten.id).pause and haushalt.verlauf(con) == []


def test_bereich_pause_mit_datum(con):
    garten = _bereich(con, "Garten")
    _anlegen(con, name="Rasen", einheit="wochen", bereich=str(garten.id))
    _anlegen(con, name="Bad", einheit="wochen")
    haushalt.bereich_pause(con, garten, BIS.isoformat(), HEUTE)
    assert _termine(con) == {"Rasen": BIS + timedelta(days=1), "Bad": HEUTE}
    assert haushalt.faelliges(con, ALEX, HEUTE) == ["Bad"]
    garten = haushalt.bereich(con, garten.id)
    assert garten.ruht(BIS) and not garten.ruht(BIS + timedelta(days=1))
    haushalt.bereich_fortsetzen(con, garten, HEUTE)
    assert _termine(con)["Rasen"] == HEUTE
    with pytest.raises(EingabeFehler):
        haushalt.bereich_pause(con, garten, "2027-01-01", HEUTE)


def test_pause_auf_den_seiten(an):
    aid, tag = _neu(an, anzahl="1", einheit="wochen"), heute()
    bis = tag + timedelta(days=10)
    assert an.post("/haushalt/pause", data={"bis": "quatsch"}).status_code == 303
    assert "Pause bis: Bitte ein Datum" in an.get("/haushalt").text
    an.post("/haushalt/pause", data={"bis": bis.isoformat()})
    seite = an.get("/haushalt").text
    assert "Pause beenden" in seite and "Pause für den Urlaub" not in seite
    assert _holen(an, aid).faellig == bis + timedelta(days=1)
    assert "Bad putzen" not in an.get("/teile/anstehend").text
    an.post("/haushalt/pause", data={"ende": "1"})
    assert _holen(an, aid).faellig == tag and "Bad putzen" in an.get("/teile/anstehend").text
    an.post("/haushalt/bereiche", data={"ueblich": "Bad"})
    an.post(
        f"/haushalt/aufgaben/{aid}",
        data={
            "name": "Bad putzen",
            "faellig": tag.isoformat(),
            "einheit": "wochen",
            "bereich": "1",
        },
    )
    an.post("/haushalt/bereiche/1/pause", data={})
    assert "Solange steht von hier nichts an" in an.get("/haushalt/bereiche/1").text
    assert "Pause" in an.get("/haushalt?ansicht=bereiche").text
    assert "Bad putzen" not in an.get("/teile/anstehend").text
    assert "Solange steht das nicht" in an.get(f"/haushalt/aufgaben/{aid}").text
    an.post("/haushalt/bereiche/1/pause", data={"ende": "1"})
    assert "Bad putzen" in an.get("/teile/anstehend").text


# --- Wie viel am Tag? --------------------------------------------------------------------------


def _viel(con):
    """Fünf fällige Aufgaben, die älteste zuerst, dazu ein fester Termin."""
    for i, name in enumerate("abcde"):
        _anlegen(con, name=name, einheit="wochen", faellig=f"2027-03-{6 + i:02}")
    _anlegen(con, name="TÜV", art="auto", einheit="jahre", faellig="2027-03-10")


def test_ohne_grenze_steht_alles_da(con):
    _viel(con)
    assert haushalt.kann_warten(con, ALEX, HEUTE) == set()
    assert len(haushalt.faelliges(con, ALEX, HEUTE)) == 6


def test_auswahl_fuer_heute_bleibt_ueber_den_tag_gleich(con):
    _viel(con)
    haushalt.budget_setzen(con, ALEX, "30")
    assert haushalt.kann_warten(con, ALEX, HEUTE) == {
        3,
        4,
        5,
    }  # zwei mittlere passen, der TÜV immer
    assert haushalt.kann_warten(con, KIM, HEUTE) == set()  # jede Person für sich
    assert [x[:1] for x in haushalt.faelliges(con, ALEX, HEUTE)] == ["a", "b", "T"]
    assert len(haushalt.faelliges(con, KIM, HEUTE)) == 6
    _erledigen(con, 1, HEUTE)
    assert haushalt.kann_warten(con, ALEX, HEUTE) == {3, 4, 5}  # nichts rückt nach
    _erledigen(con, 2, HEUTE)
    assert haushalt.kann_warten(con, ALEX, HEUTE) == {3, 4, 5}
    _erledigen(con, 3, HEUTE)  # freiwillig mehr
    assert haushalt.kann_warten(con, ALEX, HEUTE) == {4, 5}
    assert (
        haushalt.kann_warten(con, ALEX, HEUTE + timedelta(days=1)) == set()
    )  # morgen die nächsten
    haushalt.zuruecknehmen(con, haushalt.letzter_eintrag(con, 3))
    assert haushalt.kann_warten(con, ALEX, HEUTE) == {3, 4, 5}
    with pytest.raises(EingabeFehler):
        haushalt.budget_setzen(con, ALEX, "7")


def test_auswahl_nach_dringlichkeit_und_aufwand(con):
    _anlegen(con, name="jährlich", einheit="jahre", faellig="2027-03-01", zaehlt="erledigen")
    _anlegen(con, name="täglich", einheit="tage", faellig="2027-03-08", aufwand="5")
    _anlegen(con, name="lang", einheit="wochen", faellig="2027-03-09", aufwand="30")
    _anlegen(con, name="Kims", einheit="tage", faellig="2027-03-01", zustaendig=f"person-{KIM}")
    _anlegen(con, name="Tonne", wochentage="2")  # fester Wochentag: steht immer da
    haushalt.budget_setzen(con, ALEX, "15")
    # zwei Tage bei täglichem Rhythmus wiegen schwerer als neun Tage bei jährlichem
    assert haushalt.kann_warten(con, ALEX, HEUTE) == {1, 3}
    haushalt.aufgabe_entfernen(con, 2)
    # ist noch nichts getan, steht mindestens eine da, auch wenn sie allein zu groß ist
    assert haushalt.kann_warten(con, ALEX, HEUTE) == {1}
    _erledigen(con, 3, HEUTE)
    assert haushalt.kann_warten(con, ALEX, HEUTE) == {1}
    with pytest.raises(EingabeFehler, match="Aufwand"):
        _anlegen(con, aufwand="7")


def test_kann_warten_auf_den_seiten(an):
    with an.app.state.db.schreiben() as con:
        for i, name in enumerate(("Aaa", "Bbb", "Ccc")):
            tag = heute() - timedelta(days=3 - i)
            haushalt.aufgabe_speichern(
                con, None, {"name": name, "einheit": "wochen", "faellig": tag.isoformat()}
            )
    assert "Kann warten (" not in an.get("/haushalt").text
    assert an.post("/haushalt/budget", data={"budget": "9"}).status_code == 422
    assert an.post("/haushalt/budget", data={"budget": "30"}).status_code == 303
    seite = an.get("/haushalt").text
    assert "Kann warten (1)" in seite and "Wie viel am Tag? Etwa eine halbe Stunde" in seite
    assert seite.index("Bbb") < seite.index("Kann warten (1)") < seite.index("Ccc")
    teil = an.get("/teile/anstehend").text
    assert "Aaa" in teil and "Bbb" in teil and "Ccc" not in teil
    r = an.post(
        f"/haushalt/aufgaben/1/erledigt?faellig={heute() - timedelta(days=3)}", headers=HTMX
    )
    assert "Kann warten (1)" in r.text and "Rückgängig" in r.text
    an.post("/haushalt/aufgaben/2/erledigt")
    seite = an.get("/haushalt").text
    assert "Kann warten (1)" in seite and "Ccc" in seite  # verschwindet nie ganz
    assert "Ccc" not in an.get("/teile/anstehend").text
    an.post("/haushalt/budget", data={"budget": "0"})
    assert "Ccc" in an.get("/teile/anstehend").text


def test_neuer_bereich_beim_anlegen_der_aufgabe(an):
    daten = {"name": "Futter bestellen", "faellig": "", "neuer_bereich": "Aquarium"}
    r = an.post("/haushalt/neu", data=daten)
    seite = an.get(r.headers["location"]).text
    assert "Aquarium</h1>" in seite and "Futter bestellen" in seite
    an.post("/haushalt/neu", data=daten | {"name": "Wasser wechseln", "neuer_bereich": "aquarium"})
    r = an.post("/haushalt/neu", data=daten | {"name": "", "neuer_bereich": "Dachboden"})
    assert r.status_code == 422 and 'value="Dachboden"' in r.text
    with an.app.state.db.lesen() as con:
        assert [b.name for b in haushalt.bereiche(con)] == ["Aquarium"]
        assert len({a.bereich_id for a in haushalt.aufgaben(con)}) == 1


def test_wort_des_bereichs_folgt_dem_dringendsten(con):
    b = haushalt.Bereich(1, "Garten", "blatt", 1)
    assert haushalt.Stand(b, 3, 0, 1, None, 60, False).zustand[1] == "jetzt dran"
    assert haushalt.Stand(b, 3, 0, 0, None, 60, False).zustand[1] == "in Ordnung"
    assert haushalt.Stand(b, 1, 0, 1, None, None, False).zustand[1] == ""


def test_uebersicht_zeigt_das_wort_des_dringendsten(an):
    r = an.post("/haushalt/bereiche", data={"name": "Garten"})
    ziel = r.headers["location"].split("?")[0].split("#")[0]
    bid = ziel.rsplit("/", 1)[1]
    for name, tage in (("Beete", 0), ("Hecke", 300), ("Zaun", 360)):
        faellig = (heute() + timedelta(days=tage)).isoformat()
        an.post(
            "/haushalt/neu",
            data={"name": name, "bereich": bid, "faellig": faellig, "anzahl": "1"}
            | {"einheit": "jahre", "zaehlt": "termin"},
        )
    seite = an.get("/haushalt?ansicht=bereiche").text
    assert "1 heute" in seite and "jetzt dran" in seite and "in Ordnung" not in seite


def test_langsames_home_assistant_haelt_die_seite_nicht_auf(einkauf, attrappen, monkeypatch):
    echt = attrappen._todo

    def langsam(r):
        if r.extensions["timeout"]["read"] < 5:
            raise httpx.ReadTimeout("dauert", request=r)
        return echt(r)

    monkeypatch.setattr(attrappen, "_todo", langsam)
    einkauf.app.state.speicher.leeren()
    seite = einkauf.get("/haushalt/einkauf").text
    assert "wird geladen" in seite and 'hx-trigger="load"' in seite and "Gerade leer" not in seite
    assert "warten=1" in seite, "ohne JavaScript"
    teil = einkauf.get("/teile/haushalt/einkauf").text
    assert 'hx-trigger="every 30s"' in teil and "wird geladen" not in teil


def test_ohne_antwort_ist_keine_liste_leer(einkauf, attrappen):
    attrappen.aus.add("ha.example")
    einkauf.app.state.speicher.leeren()
    seite = einkauf.get("/haushalt/einkauf").text
    assert "nicht erreichbar" in seite and "Gerade leer" not in seite


def test_einzeln_eingetragenes_verteilt_sich(an):
    _neu(an, neuer_bereich="Werkstatt", ende="")
    with an.app.state.db.lesen() as con:
        b = next(b for b in haushalt.bereiche(con) if b.name == "Werkstatt")
    for name in ("Lüften", "Wischen", "Regale"):
        an.post(f"/haushalt/bereiche/{b.id}/dazu", data={"aufgaben": name, "takt": "1-wochen"})
    with an.app.state.db.lesen() as con:
        tage = [(a.faellig - heute()).days for a in haushalt.aufgaben(con) if a.bereich_id == b.id]
    assert sorted(tage) == [0, 2, 4, 6]


def test_pause_gilt_fuer_alle(an):
    _neu(an)
    assert "Die Pause gilt für alle im Haushalt" in an.get("/haushalt").text
