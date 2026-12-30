"""Haushalt: Rhythmus, Seiten, Einkaufsliste und die Nachricht am Morgen."""

import json
import re
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from app import anstehend, einstellungen, haushalt, melder, personen, suche
from app.config import TZ
from app.db import MIGRATIONEN
from app.haushalt import plus, wann
from app.web import heute
from tests.attrappen import HA, TOKEN

HEUTE = date(2027, 3, 10)  # ein Mittwoch
JETZT = datetime(2027, 3, 10, 8, tzinfo=UTC)
ALEX, KIM = 1, 2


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
        {"faellig": ""},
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
HTMX = {"HX-Request": "true"}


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
    daten |= {"lernen": False, "adresse": "http://testserver/"}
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
