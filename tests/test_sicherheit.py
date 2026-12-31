"""Geht alle registrierten Routen durch, damit eine Lücke in einer neuen Route auffällt."""

import json
import logging
import re
from datetime import timedelta

import httpx
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.routing import Mount, Route

from app import dokumente, essen, finanzen, haushalt, lernen, lernplan, projekte, rezeptauftrag
from app.dienste.paperless import Dok
from app.einstellungen import alle_bereiche
from app.rezeptseite import Fund
from app.web import heute
from tests.attrappe_paperless import PAPERLESS
from tests.attrappen import HA, IMMICH, MODELL, STUFENPLAN, TOKEN
from tests.conftest import PASSWORT, anlegen, anmelden

OHNE_ANMELDUNG = {
    ("GET", "/health"),
    ("GET", "/login"),
    ("POST", "/login"),
    ("POST", "/login/passkey/anfang"),
    ("POST", "/login/passkey"),
    ("GET", "/einrichten"),
    ("POST", "/einrichten"),
    ("POST", "/abmelden"),
}
OHNE_FREIGABE = {("GET", "/finanzen/entsperren"), ("POST", "/finanzen/entsperren")}
OHNE_FREIGABE |= {("POST", "/finanzen/sperren")}
TEXTE = {
    "kennung": "beispiel",
    "bereich": "beispiel",
    "dienst": "homeassistant",
    "aktion": "entfernen",
    "tun": "entfernen",
    "was": "vertraege",
    "name": "angebote",
    "tag": heute().isoformat(),
    "sorte": "einfach",
}


def routen(liste) -> list[tuple[str, str]]:
    """Methode und Adresse, überall mit der Nummer 1."""
    out = []
    for x in liste:
        if isinstance(x, APIRoute):
            pfad = re.sub(r"\{(\w+)(?::\w+)?\}", lambda m: TEXTE.get(m[1], "1"), x.path)
            out += [(m, pfad) for m in x.methods]
        elif hasattr(x, "original_router"):
            out += routen(x.original_router.routes)
        else:  # Dateien und Bausteine
            assert isinstance(x, Mount) or (isinstance(x, Route) and x.path == "/beispiel"), x
    return out


def _alle(c, *anfaenge: str) -> list[tuple[str, str]]:
    liste = [x for x in routen(c.app.routes) if x[1].startswith(anfaenge or "/")]
    assert liste
    return liste


def _inhalt(c) -> list[str]:
    with c.app.state.db.lesen() as con:
        return [z for z in con.iterdump() if "lernen_anfragen" not in z and "ki_kosten" not in z]


def _lernplattform(con) -> None:
    """Ein Plan mit Stufen und Quellen, einer wartet auf die Freigabe, dazu Tutor und Stapel."""
    lernen.plan_uebernehmen(con, 1, "astrofotografie-stufen")
    lernen.lektion_fertig(con, 1, lernen.lektion(con, 1, 1), "sitzt", heute())
    quelle = {"id": "q1", "art": "web", "titel": "Teig", "von": "Backstube", "sprache": "de"}
    quelle |= {"url": "https://backen.example", "isbn": "", "jahr": 2024, "kosten": "frei"}
    quelle |= {"warum": "Gut", "niveau": "Mitte", "befund": "Da", "geprueft": "2026-12-01"}
    angaben = {"name": "Brot", "ziel": "Backen", "vorwissen": "neu", "stunden": 2}
    angaben |= {"tiefe": "guenstig", "gemeinsam": False}
    con.execute(
        "INSERT INTO lernen_recherche (person, angaben, phase, kennung, quellen, plan, fertig)"
        " VALUES (1, ?, 'fertig', '', ?, ?, '2026-12-01')",
        (
            *(json.dumps(angaben), json.dumps([quelle])),
            json.dumps(lernplan.lesen(STUFENPLAN, {"q1"})),
        ),
    )
    con.execute(
        "INSERT INTO lernen_tutor (person, lektion, art, frage, antwort, kennung)"
        " VALUES (1, 1, 'frage', 'Warum?', 'Darum.', '')"
    )


def fuellen(c) -> None:
    """In jedem Bereich ein Eintrag mit der Nummer 1, Lernen gehört Alex."""
    bereiche = [b.kennung for b in alle_bereiche(c.app.state.bausteine)]
    c.post("/einstellungen/bereiche", data={"bereich": bereiche})
    tag = heute()
    with c.app.state.db.schreiben() as con:
        haushalt.geraet_speichern(con, None, {"name": "Trockner", "art": "geraet"})
        w = {"name": "Filter", "art": "wartung", "faellig": tag.isoformat(), "geraet": "1"}
        aid = haushalt.aufgabe_speichern(con, None, w | {"einheit": "wochen"})
        con.execute(
            "INSERT INTO haushalt_verlauf (id, aufgabe_id, person_id, tag, zeit, faellig,"
            " person_vorher) VALUES (1, ?, 2, '2026-01-01', '', ?, 2)",
            (aid, tag.isoformat()),
        )
        f = {"art": "ausgabe", "name": "Strom", "betrag": "87,65", "rhythmus": "monatlich"}
        f |= {"naechste": tag.isoformat(), "frist": "1m", "ende": tag.isoformat()}
        finanzen.posten_speichern(con, finanzen.posten_pruefen(f, tag))
        finanzen.ausgabe_eintragen(con, {"gruppe": "freizeit", "betrag": "4"}, tag)
        finanzen.ziel_speichern(con, finanzen.ziel_pruefen({"name": "Rad", "betrag": "900"}))
        k = {"name": "Haus", "rest": "1000", "zins": "3", "rate": "50", "stand": tag.isoformat()}
        finanzen.kredit_speichern(con, finanzen.kredit_pruefen(k, tag))
        finanzen.konto_anlegen(con, "Giro", 500, tag)
        dokumente.speichern(con, dokumente.neu("auto", Dok(1, "Brief", "Amt", tag), "arbeit"))
        dokumente.regel_speichern(con, "absender", "Werkstatt", "auto")
        projekte.anlegen(con, "Bad", "bad")
        projekte.angebot_speichern(con, 1, None, {"firma": "Fliesen", "betrag": "10"})
        rechnung = {"firma": "Fliesen", "betrag": "10", "datum": tag.isoformat()}
        projekte.rechnung_speichern(con, 1, None, rechnung, tag)
        lernen.plan_uebernehmen(con, 1, "linux")
        _lernplattform(con)
        r = {"name": "Suppe", "portionen": "2", "zutaten": "1 Lauch", "anleitung": "Kochen."}
        essen.speichern(con, None, essen.pruefen(r))
        essen.planen(con, tag, 1)
        fund = Fund("Brei", ("100 g Hafer",), ("Rühren.",), 2, "", None, False, ())
        mehr = {"text": "Brei mit 100 g Hafer", "rezept": fund.als_json(), "modell": 1}
        rezeptauftrag._anlegen(con, "text", **mehr)
    c.post("/einstellungen/links", data={"name": "x", "adresse": "x.example", "symbol": "haus"})
    c.post("/einstellungen/ansehen", data={"bereich": "beispiel", "name": "Oma"})


@pytest.fixture
def voll(c):
    fuellen(c)
    return c


# --- Zugang ------------------------------------------------------------------------------------


def test_jede_route_verlangt_eine_anmeldung(voll, app):
    vorher = _inhalt(voll)
    # Auch wer als Leser eines Bausteins dessen Cookie hat, kommt hier nicht hinein
    with TestClient(app, follow_redirects=False, cookies={"beispiel_leser": "1-0"}) as fremd:
        for methode, pfad in set(_alle(fremd)) - OHNE_ANMELDUNG:
            for kopf in ({}, {"HX-Request": "true"}):
                r = fremd.request(methode, pfad, headers=kopf)
                ziel = r.headers.get("location") or r.headers.get("hx-redirect", "")
                assert r.status_code in (303, 401) and ziel.startswith("/login"), (methode, pfad)
                assert not r.content, (methode, pfad)
    assert _inhalt(voll) == vorher


def test_finanzen_verlangen_ueberall_die_frische_freigabe(voll):
    voll.post("/finanzen/sperren")
    vorher = _inhalt(voll)
    for methode, pfad in set(_alle(voll, "/finanzen")) - OHNE_FREIGABE:
        r = voll.request(methode, pfad, data={"betrag": "5"} if methode == "POST" else None)
        if methode == "GET":
            assert r.headers.get("location", "").startswith("/finanzen/entsperren"), pfad
        else:
            assert "gib noch einmal dein Passwort ein" in r.text, pfad
        assert "87,65" not in r.text and "Strom" not in r.text, pfad
        r = voll.request(methode, pfad, headers={"HX-Request": "true"})
        assert r.status_code == 401 and not r.content, pfad
    assert _inhalt(voll) == vorher


def test_nichts_aus_finanzen_mit_betrag_ausserhalb(voll):
    voll.post("/finanzen/sperren")
    for pfad in ("/", "/teile/anstehend", "/suche?q=strom"):
        assert "87,65" not in voll.get(pfad).text


def test_jede_route_lehnt_formulare_fremder_seiten_ab(voll):
    vorher = _inhalt(voll)
    for methode, pfad in _alle(voll):
        if methode != "POST":
            continue
        for fremd in ("https://boese.example", "null"):
            r = voll.post(pfad, headers={"Origin": fremd})
            assert r.status_code == 403, pfad
    assert _inhalt(voll) == vorher


def test_nur_verwalter(voll, app):
    """Alles unter Einstellungen außer den Links, der eigenen Startseite und dem eigenen Zugang."""
    vorher = _inhalt(voll)
    offen = ("/einstellungen/links", "/einstellungen/start", "/einstellungen/zugang")
    with TestClient(app, follow_redirects=False) as kim:
        anmelden(kim, "Kim")
        for methode, pfad in _alle(kim, "/einstellungen/"):
            if not pfad.startswith(offen):
                assert kim.request(methode, pfad).status_code == 403, pfad
    assert _inhalt(voll) == vorher


def test_lernen_gehoert_einer_person(voll, app):
    vorher = _inhalt(voll)
    with TestClient(app, follow_redirects=False) as kim:
        anmelden(kim, "Kim")
        daten = {"art": "lektion", "note": "3", "name": "x", "ziel": "x", "titel": "x"}
        for methode, pfad in _alle(kim, "/lernen", "/teile/lernen"):
            if "/1" in pfad:
                r = kim.request(methode, pfad, data=daten if methode == "POST" else None)
                assert r.status_code == 404, pfad
        assert "Linux" not in kim.get("/suche?q=linux").text.replace("„linux“", "")
    assert _inhalt(voll) == vorher


def test_unmoegliche_nummern_sind_nicht_gefunden(voll):
    for methode, pfad in _alle(voll):
        if "/1" in pfad:
            r = voll.request(methode, pfad.replace("/1", "/" + "9" * 30, 1))
            assert r.status_code < 500, pfad


# --- Eingaben ----------------------------------------------------------------------------------


def test_zu_grosse_anfragen_schon_vor_der_anmeldung(leer):
    anlegen(leer, "Alex", True)
    r = leer.post("/login", data={"name": "x" * 3_000_000})
    assert r.status_code == 413 and "Content-Security-Policy" in r.headers
    datei = {"datei": ("x.csv", b"x" * 11_000_000)}
    assert leer.post("/finanzen/import", files=datei).status_code == 413
    assert leer.post("/login", content=iter([b"name=x"])).status_code == 411


@pytest.mark.parametrize(
    "adresse",
    [
        "javascript:alert(1)",
        "JavaScript://x/%0aalert(1)",
        "\x01javascript://x",
        "data:text/html,x",
        "java\nscript:alert(1)",
        "/\t/boese.example",
    ],
)
def test_links_fuehren_nie_zu_skripten(voll, adresse):
    f = {"art": "ausgabe", "name": "Neu", "betrag": "1", "rhythmus": "monatlich"}
    f |= {"naechste": "2027-01-01", "dokument": adresse}
    a = {"firma": "F", "betrag": "1", "link": adresse}
    for pfad, daten in (
        ("/einstellungen/links", {"name": "x", "adresse": adresse, "symbol": "haus"}),
        ("/haushalt/geraete/neu", {"name": "x", "art": "geraet", "link": adresse}),
        ("/lernen/themen/1/lektion", {"titel": "x", "link": adresse}),
        ("/finanzen/vertraege/neu", f),
        ("/projekte/1/angebote/neu", a),
        ("/projekte/1/rechnungen/neu", {**a, "datum": "2027-01-01"}),
        ("/essen/holen", {"link": adresse}),
        ("/essen/rezepte/neu", {"name": "x", "portionen": "2", "zutaten": "x", "link": adresse}),
    ):
        assert voll.post(pfad, data=daten).status_code == 422, pfad


BOESE = "<img src=x onerror=alert(1)>\"'><script>alert(1)</script>"


def test_kein_html_aus_eingaben(voll):
    """Jeden Text in der Datenbank ersetzen und alle Seiten ansehen."""
    fest = {"person": ("name_schluessel", "passwort_hash", "sitzung")}
    spalten = ("name", "notiz", "anbieter", "titel", "absender", "firma", "wofuer", "wunsch")
    spalten += ("verbaut", "ziel", "etappe", "inhalt", "frage", "antwort", "enthaelt")
    spalten += ("zutaten", "anleitung", "text", "fehler")
    spalten += ("kern", "uebung", "warum", "koennen", "befund", "niveau")
    in_json = ("projekt", "pruefung", "test", "angaben", "quellen", "plan")
    bleibt = ("id", "art", "vorwissen", "tiefe", "geprueft")

    def boese(wert, name=""):
        if isinstance(wert, dict):
            return {k: boese(x, k) for k, x in wert.items()}
        if isinstance(wert, list):
            return [boese(x, name) for x in wert]
        return BOESE if isinstance(wert, str) and name not in bleibt else wert

    with voll.app.state.db.schreiben() as con:
        tabellen = [z[0] for z in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for t in tabellen:
            for z in con.execute(f"PRAGMA table_info({t})").fetchall():
                if z["name"] in spalten and z["name"] not in fest.get(t, ()):
                    con.execute(f"UPDATE {t} SET {z['name']} = ?", (BOESE,))  # noqa: S608
                elif t.startswith("lernen_") and z["name"] in in_json:
                    con.create_function("boese", 1, lambda x: json.dumps(boese(json.loads(x))))
                    con.execute(
                        f"UPDATE {t} SET {z['name']} = boese({z['name']})"  # noqa: S608
                        f" WHERE json_valid({z['name']})"
                    )
        con.execute("UPDATE lernen_quelle SET von = ?, url = ?", (BOESE, BOESE))
    gesehen = 0
    for methode, pfad in _alle(voll):
        if methode == "GET":
            r = voll.get(pfad)
            seite = r.text if "html" in r.headers.get("content-type", "") else ""
            assert "<img src=x" not in seite and "<script>" not in seite, pfad
            gesehen += "&lt;img src=x" in seite
    assert gesehen > 20
    assert "<script>" not in voll.get("/suche", params={"q": BOESE}).text


# --- Schlüssel ---------------------------------------------------------------------------------


def _alles_verbinden(c) -> None:
    for dienst, adresse in (
        ("homeassistant", HA),
        ("immich", IMMICH),
        ("paperless", PAPERLESS),
        ("sprachmodell", MODELL),
    ):
        daten = {"adresse": adresse, "schluessel": TOKEN, "modell": "beispiel/klein"}
        r = c.post(f"/einstellungen/verbindungen/{dienst}", data=daten)
        assert r.status_code == 303, r.text
    with c.app.state.db.schreiben() as con:
        for k, w in (
            ("kalender_muell", '"calendar.muell"'),
            ("haushalt_einkauf", '{"kennung": "todo.einkauf", "name": "Einkauf"}'),
            ("energie", '{"sonne": "sensor.haus_solar_generated_power"}'),
            ("astro", '{"ort": [50.123456, 9.987654], "handy": "mobile_app_handy"}'),
        ):
            con.execute("INSERT OR REPLACE INTO einstellung VALUES (?, ?)", (k, w))


@pytest.mark.parametrize(
    "antwort",
    [
        None,
        httpx.Response(200, text=f"kein JSON {TOKEN}"),
        httpx.Response(401, text=TOKEN),
        httpx.Response(500, text=TOKEN),
        httpx.Response(302, headers={"location": f"https://boese.example/?k={TOKEN}"}),
    ],
)
def test_schluessel_verlassen_den_server_nur_zum_eigenen_dienst(voll, attrappen, caplog, antwort):
    caplog.set_level(logging.DEBUG)
    _alles_verbinden(voll)
    voll.app.state.speicher.leeren()
    attrappen.aufrufe.clear()
    if antwort is not None:

        def kaputt(r):
            attrappen.aufrufe.append(r)
            return httpx.Response(antwort.status_code, headers=antwort.headers, text=antwort.text)

        attrappen.handler = kaputt
    for methode, pfad in _alle(voll):
        if methode == "GET":
            r = voll.get(pfad)
            assert r.status_code != 500, pfad
            if "/bild" not in pfad:
                assert TOKEN not in r.text and TOKEN not in str(r.headers), pfad
    assert TOKEN not in caplog.text
    eigene = {httpx.URL(x).host for x in (HA, IMMICH, PAPERLESS, MODELL)}
    assert attrappen.aufrufe
    for r in attrappen.aufrufe:
        if r.url.host == "api.open-meteo.com":
            assert r.url.params["latitude"] == "50.1" and r.url.params["longitude"] == "10.0"
            assert TOKEN not in str(r.headers.raw)
        else:
            assert r.url.host in eigene and TOKEN not in str(r.url)


# --- Person entfernen --------------------------------------------------------------------------


def test_person_entfernen_laesst_gemeinsames_stehen(voll):
    with voll.app.state.db.schreiben() as con:
        lernen.plan_uebernehmen(con, 2, "linux")
        for art in ("person", "wechsel"):
            w = {"name": art, "art": "putzen", "faellig": heute().isoformat(), "einheit": "wochen"}
            haushalt.aufgabe_speichern(con, None, w | {"zustaendig": f"{art}-2"})
    seite = voll.get("/einstellungen/personen").text
    assert "nicht rückgängig" in seite  # Rückfrage, was verloren geht
    assert voll.post("/einstellungen/personen/2/entfernen").status_code == 303
    with voll.app.state.db.lesen() as con:
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
        assert [t["person"] for t in con.execute("SELECT person FROM lernen_thema")] == [1, 1]
        assert len(haushalt.aufgaben(con)) == 3
        assert haushalt.verlauf(con)[0].person == ""
        assert len(finanzen.posten(con)) == 1
        wechsel = next(a for a in haushalt.aufgaben(con) if a.name == "wechsel")
        # niemand zugeordnet heißt: Alle verbliebenen werden daran erinnert
        assert "person" in haushalt.faelliges(con, 1, heute())
    assert voll.post(f"/haushalt/aufgaben/{wechsel.id}/erledigt").status_code == 303
    with voll.app.state.db.lesen() as con:
        danach = haushalt.aufgabe(con, wechsel.id)
    assert danach.person_id == 1 and danach.faellig == heute() + timedelta(days=7)
    for pfad in ("/haushalt", "/haushalt/verlauf", "/", "/teile/anstehend", "/lernen"):
        assert voll.get(pfad).status_code == 200


def test_passwort_steht_nie_in_der_nachfrage(voll):
    voll.post("/finanzen/sperren")
    r = voll.post("/finanzen/budget/ausgabe", data={"finanz_passwort": "geheim-falsch"})
    assert r.status_code == 422 and "geheim-falsch" not in r.text and PASSWORT not in r.text
