"""Essen: Wochenplan, Rezepte, Einkauf und der Weg eines geholten Rezepts. Alles erfunden."""

import base64
import json
import threading
import time
from datetime import date, timedelta

import httpx
import pytest

from app import einstellungen, essen, essen_kategorien, haushalt, ki, morgen, rezeptauftrag
from app import zutaten as zt
from app.einstellungen import EingabeFehler
from app.ki import ohne_persoenliches
from app.rezeptauftrag import vergleichen
from app.rezeptseite import Fund
from tests.attrappen import HA, MODELL, PNG, REZEPT, TOKEN
from tests.test_bilder import ORT, jpeg

MO = date(2027, 1, 4)
HTMX = {"HX-Request": "true"}
SUPPE = {
    "name": "Linsensuppe",
    "portionen": "4",
    "minuten": "40",
    "zutaten": "250 g Linsen\n3 Möhren\n1 EL Öl\nSalz",
    "anleitung": "Möhren im Öl anbraten.\nLinsen 30 Minuten kochen.",
    "vegetarisch": "1",
}
PFANNE = {
    "name": "Möhrenpfanne",
    "portionen": "2",
    "minuten": "20",
    "zutaten": "2 Möhren\n800 g Kartoffeln",
    "anleitung": "Braten.",
}


@pytest.fixture
def uhr(monkeypatch):
    """Montag, der 4. Januar 2027. Verstellbar über den Tag."""
    zeit = {"heute": MO}
    monkeypatch.setattr("app.routes.essen.heute", lambda: zeit["heute"])
    return zeit


@pytest.fixture
def e(c, uhr):
    c.post("/einstellungen/bereiche", data={"bereich": ["haushalt", "essen"]})
    return c


@pytest.fixture
def ha(e):
    daten = {"adresse": HA, "schluessel": TOKEN}
    assert e.post("/einstellungen/verbindungen/homeassistant", data=daten).status_code == 303
    with e.app.state.db.schreiben() as con:
        eine = [{"kennung": "todo.einkauf", "name": "Supermarkt"}]
        einstellungen.setzen(con, "haushalt_einkauf", {"listen": eine})
    return e


@pytest.fixture
def modell(e, attrappen):
    daten = {"adresse": MODELL, "schluessel": TOKEN, "modell": "beispiel/klein"}
    assert e.post("/einstellungen/verbindungen/sprachmodell", data=daten).status_code == 303
    attrappen.aufrufe.clear()
    return e


def _anlegen(c, *rezepte):
    for r in rezepte:
        assert c.post("/essen/rezepte/neu", data=r).status_code == 303


def _planen(c, tag, rezept=1, portionen=2):
    r = c.post(f"/essen/tag/{tag}", data={"rezept": rezept, "portionen": portionen})
    assert r.status_code == 303


def _lesen(c, f, *args):
    with c.app.state.db.lesen() as con:
        return f(con, *args)


def _einkauf(c, tag=MO):
    return {z.name: z for z in _lesen(c, essen.einkauf, essen.montag(tag), tag)}


def _tag(n):
    return MO + timedelta(days=n)


def _warten():
    for t in threading.enumerate():
        if t.name == "rezeptauftrag":
            t.join(10)
            assert not t.is_alive()


# --- Rezepte -------------------------------------------------------------------------------------


def test_leerer_bereich_fuehrt_zum_ersten_rezept(e):
    for pfad in ("/essen", "/essen/rezepte"):
        seite = e.get(pfad).text
        assert 'href="/essen/holen"' in seite and 'href="/essen/rezepte/neu"' in seite
    assert "Erstes Rezept holen" in e.get("/teile/essen").text
    assert "Rezept holen" in e.get(f"/teile/essen/tag/{MO}").text


def test_ausgeschaltet_gibt_es_nichts(c):
    c.post("/einstellungen/bereiche", data={"bereich": ["haushalt"]})
    for pfad in ("/essen", "/teile/essen", "/essen/rezepte/neu"):
        assert c.get(pfad).status_code == 404
    assert c.post("/essen/rezepte/neu", data=SUPPE).status_code == 404


def test_anlegen_aendern_loeschen(e):
    _anlegen(e, SUPPE)
    seite = e.get("/essen/rezepte/1").text
    assert "125 g" in seite and "Umgerechnet" in seite and "vegetarisch" in seite
    seite = e.get("/essen/rezepte/1?p=4").text
    assert "250 g" in seite and "Umgerechnet" not in seite
    _planen(e, MO)
    neu = SUPPE | {"name": "Eintopf", "minuten": "", "vegetarisch": ""}
    assert e.post("/essen/rezepte/1/bearbeiten", data=neu).status_code == 303
    r = _lesen(e, essen.rezept, 1, MO)
    assert (r.name, r.minuten, r.vegetarisch, r.zuletzt) == ("Eintopf", None, False, MO)
    assert "Eintopf" in e.get("/essen").text
    assert e.post("/essen/rezepte/1/entfernen").status_code == 303
    assert "Eintopf" not in e.get("/essen").text
    assert e.get("/essen/rezepte/1").status_code == 404
    assert e.post("/essen/rezepte/1/entfernen").status_code == 404


@pytest.mark.parametrize(
    "falsch",
    [
        {"name": " "},
        {"name": "x" * 121},
        {"portionen": "0"},
        {"portionen": "zwei"},
        {"portionen": "²"},
        {"portionen": ""},
        {"minuten": "-5"},
        {"minuten": "99999"},
        {"zutaten": ""},
        {"zutaten": "Für den Teig:"},
        {"zutaten": "x" * 201},
        {"zutaten": "Salz\n" * 101},
        {"anleitung": "x" * 2001},
        {"link": "javascript:alert(1)"},
    ],
)
def test_falsche_eingaben_bleiben_stehen(e, falsch):
    r = e.post("/essen/rezepte/neu", data=SUPPE | {"anleitung": "Mein Schritt."} | falsch)
    assert r.status_code == 422 and 'role="alert"' in r.text
    assert "Mein Schritt." in r.text or "anleitung" in falsch
    assert not _lesen(e, essen.rezepte, MO)


def test_filter_und_suche(e):
    _anlegen(e, SUPPE, PFANNE)
    _planen(e, MO - timedelta(days=3), 2)

    def namen(**wahl):
        text = e.get("/essen/rezepte", params=wahl).text
        return [r for r in ("Linsensuppe", "Möhrenpfanne") if f'"name">{r}' in text]

    assert namen() == ["Linsensuppe", "Möhrenpfanne"]
    assert namen(filter="kurz") == ["Möhrenpfanne"]
    assert namen(filter="lange") == ["Linsensuppe"] == namen(filter="vegetarisch")
    assert namen(q="KARTOFFEL") == ["Möhrenpfanne"]
    assert namen(q="möhren linsen") == ["Linsensuppe"]
    assert namen(q="pizza") == []
    assert namen(filter="quatsch") == ["Linsensuppe", "Möhrenpfanne"]
    suche = e.get("/suche?q=kartoffel").text
    assert 'href="/essen/rezepte/2"' in suche and "mit 800 g Kartoffeln" in suche


@pytest.mark.parametrize(
    ("tage", "text"),
    [
        (None, "noch nie"),
        (0, "heute"),
        (1, "gestern"),
        (6, "vor 6 Tagen"),
        (7, "letzte Woche"),
        (14, "vor 2 Wochen"),
        (59, "vor 8 Wochen"),
        (60, "vor 2 Monaten"),
    ],
)
def test_zuletzt(tage, text):
    assert essen.zuletzt_text(None if tage is None else MO - timedelta(days=tage), MO) == text


# --- Kochen --------------------------------------------------------------------------------------


def test_kochansicht(e):
    r = SUPPE | {"anleitung": "Vorbereiten:\nMöhren schneiden.\nLinsen 30 bis 40 Minuten kochen."}
    _anlegen(e, r)
    seite = e.get("/essen/rezepte/1/kochen?p=8").text
    assert "Schritt 1 von 2: Vorbereiten" in seite and "Schritt 2 von 2" in seite
    assert 'data-minuten="30"' in seite and 'data-minuten="40"' not in seite
    assert "500 g" in seite and "8 Portionen" in seite
    assert "/static/kochen.js" in seite


def test_zutaten_je_schritt():
    alle = zt.liste("1 Zwiebel\n400 g Lachsfilet\n200 ml Sahne\n1 EL Öl\nSalz und Pfeffer")

    def namen(schritt):
        return [z.name for z in essen.gebraucht(schritt, alle)]

    assert namen("Die Zwiebeln im Öl anbraten.") == ["Zwiebel", "Öl"]
    assert namen("Den Lachs würfeln.") == ["Lachsfilet"]
    assert namen("Mit Pfeffer abschmecken.") == ["Salz und Pfeffer"]
    assert namen("Alles warm stellen.") == []


# --- Wochenplan ----------------------------------------------------------------------------------


def test_planen_ersetzen_und_leeren(e):
    _anlegen(e, SUPPE, PFANNE)
    _planen(e, _tag(1), 1, 3)
    assert "3 Portionen" in e.get("/essen").text
    _planen(e, _tag(1), 2)
    seite = e.get("/essen").text
    assert "Möhrenpfanne" in seite and "Linsensuppe" not in seite
    e.post(f"/essen/tag/{_tag(1)}", data={"text": "  Bei   Freunden "})
    assert "Bei Freunden" in e.get("/essen").text
    e.post(f"/essen/tag/{_tag(1)}", data={"leer": "1"})
    assert _lesen(e, essen.gericht, _tag(1), MO) is None


@pytest.mark.parametrize("tag", ["quatsch", "2027-02-30", "2000-01-01", "2099-01-01"])
def test_falscher_tag(e, tag):
    assert e.get(f"/essen/tag/{tag}").status_code == 404
    assert e.post(f"/essen/tag/{tag}", data={"text": "x"}).status_code == 404
    assert e.get(f"/essen?ab={tag}").status_code == 200  # zeigt dann die laufende Woche


def test_falsche_plaene(e):
    assert e.post(f"/essen/tag/{MO}", data={}).status_code == 422
    assert e.post(f"/essen/tag/{MO}", data={"text": "x" * 81}).status_code == 422
    assert e.post(f"/essen/tag/{MO}", data={"rezept": "7"}).status_code == 404
    assert e.post(f"/essen/tag/{MO}", data={"rezept": "x"}).status_code == 422


def test_vorschlaege_lange_nicht_gekochtes_zuerst(e):
    _anlegen(e, *(PFANNE | {"name": n} for n in ("Gestern", "Nie", "Früher", "Diese Woche")))
    _planen(e, _tag(-1), 1)
    _planen(e, _tag(-30), 3)
    _planen(e, _tag(3), 4)
    namen = [r.name for r in _lesen(e, essen.vorschlaege, _tag(1), MO)]
    assert namen == ["Nie", "Früher", "Gestern"]


def test_kachel_und_morgennachricht(e):
    _anlegen(e, SUPPE)
    assert "nichts geplant" in e.get("/teile/essen").text
    _planen(e, MO)
    e.post(f"/essen/tag/{_tag(1)}", data={"text": essen.KEIN_KOCHEN})
    text = e.get("/teile/essen").text
    assert "Linsensuppe" in text and "/essen/rezepte/1/kochen?p=2" in text
    assert "Morgen: Wir kochen nicht" in text
    assert 'hx-get="/teile/essen"' in e.get("/").text
    assert _lesen(e, morgen._essen, MO) == "Heute gibt es: Linsensuppe"
    assert _lesen(e, morgen._essen, _tag(1)) == "" == _lesen(e, morgen._essen, _tag(2))


def test_morgennachricht_kuerzt_das_gewuenschte_nicht():
    viele = [f"Punkt {i}" for i in range(30)]
    text = morgen.zusammenstellen([], [[]], viele, "Heute gibt es: Suppe", "")
    assert text.endswith("Heute gibt es: Suppe") and len(text.splitlines()) <= morgen.PUNKTE + 2


def test_nachricht_nur_auf_wunsch(ha):
    assert "was es heute zu essen gibt" in ha.get("/haushalt/nachricht").text
    assert not _lesen(ha, haushalt.nachricht_einstellung, 1).get("essen")


# --- Einkauf -------------------------------------------------------------------------------------


def test_einkauf_zaehlt_zusammen(e):
    _anlegen(e, SUPPE, PFANNE)
    _planen(e, _tag(1), 1, 2)
    _planen(e, _tag(3), 2, 3)
    z = _einkauf(e)
    # 1,5 und 3 Möhren: erst zusammenzählen, dann aufrunden
    assert (z["Möhren"].menge, z["Möhren"].tage) == ("5 Stück", "Di und Do")
    assert z["Kartoffeln"].menge == "1,2 kg" and z["Linsen"].menge == "125 g"
    assert not z["Salz"].an and not z["Öl"].an and z["Linsen"].an
    assert "Tippe an, was ihr schon habt" in e.get("/essen/einkauf").text


def test_vergangene_tage_zaehlen_nicht_mehr(e, uhr):
    _anlegen(e, SUPPE, PFANNE)
    _planen(e, MO, 1)
    _planen(e, _tag(2), 2)
    assert "Linsen" in _einkauf(e)
    assert "Linsen" not in _einkauf(e, _tag(1))
    assert "Kein Gericht" not in e.get("/essen/einkauf").text
    uhr["heute"] = _tag(3)
    assert "ist kein Gericht geplant" in e.get("/essen/einkauf").text


def _setzen(c, zutat, **mehr):
    schluessel = _einkauf(c)[zutat].schluessel
    return c.post("/essen/einkauf/setzen", data={"woche": str(MO), "zutat": schluessel, **mehr})


def _schicken(c, liste="todo.einkauf"):
    r = c.post("/essen/einkauf/schicken", data={"woche": str(MO), "liste": liste})
    assert r.status_code == 303
    return c.get("/essen/einkauf").text


def _neu(attrappen, liste="todo.einkauf"):
    return [
        (x["summary"], x.get("description", ""))
        for x in attrappen.listen[liste]
        if x["uid"].startswith("n")
    ]


def test_abwaehlen_mit_und_ohne_javascript(e):
    _anlegen(e, SUPPE)
    _planen(e, MO)
    assert _setzen(e, "Linsen", an="0").status_code == 303
    assert not _einkauf(e)["Linsen"].an
    schluessel = _einkauf(e)["Salz"].schluessel
    daten = {"woche": str(MO), "zutat": schluessel, "an": "1"}
    r = e.post("/essen/einkauf/setzen", data=daten, headers=HTMX)
    assert r.status_code == 200 and r.text.lstrip().startswith('<div class="stapel"')
    assert _einkauf(e)["Salz"].an
    e.post("/essen/einkauf/setzen", data=daten | {"zutat": "gibt es nicht"})
    assert (
        _lesen(e, lambda con: con.execute("SELECT COUNT(*) FROM essen_einkauf").fetchone())[0] == 2
    )


def test_schicken_und_zweimal_druecken(ha, attrappen):
    _anlegen(ha, SUPPE)
    _planen(ha, MO)
    seite = _schicken(ha)
    assert "2 Artikel stehen jetzt auf der Liste Supermarkt" in seite
    assert "Schon auf der Einkaufsliste (2)" in seite
    assert _neu(attrappen) == [("Linsen", "125 g"), ("Möhren", "2 Stück")]
    assert "nichts mehr zu schicken" in _schicken(ha)
    assert len(_neu(attrappen)) == 2
    assert "Linsen" in ha.get("/haushalt/einkauf").text, "der Speicher ist geleert"


def test_zwei_gleichzeitig(ha, attrappen):
    _anlegen(ha, SUPPE)
    _planen(ha, MO)
    geschickt, db = [], ha.app.state.db

    def schicken(z):
        time.sleep(0.05)
        geschickt.append(z.name)

    def los():
        essen.verschicken(db, MO, MO, schicken, lambda z: set())

    faeden = [threading.Thread(target=los) for _ in range(4)]
    for t in faeden:
        t.start()
    for t in faeden:
        t.join()
    assert sorted(geschickt) == ["Linsen", "Möhren"]


def test_nachkauf_schickt_nur_was_fehlt(ha, attrappen, uhr):
    _anlegen(ha, SUPPE, PFANNE)
    _planen(ha, MO, 1)
    _schicken(ha)
    attrappen.listen["todo.einkauf"].clear()
    _planen(ha, _tag(4), 2, 2)
    uhr["heute"] = _tag(2)  # die Suppe ist gegessen, ihre Möhren sind kein Vorrat
    z = _einkauf(ha, _tag(2))
    assert z["Möhren"].menge == "2 Stück" and z["Kartoffeln"].menge == "800 g"


# Reicht für mehr Linsen als die Suppe allein: ihr Eintrag wächst mit
SALAT = PFANNE | {"name": "Linsensalat", "zutaten": "125 g Linsen"}


def _nachkauf(ha):
    _anlegen(ha, SUPPE, SALAT)
    _planen(ha, MO, 1)
    _schicken(ha)
    _planen(ha, _tag(2), 2)


def test_nachkauf_aendert_den_eigenen_eintrag(ha, attrappen):
    _nachkauf(ha)
    assert _einkauf(ha)["Linsen"].menge == "125 g"
    _schicken(ha)
    assert _neu(attrappen) == [("Linsen", "250 g"), ("Möhren", "2 Stück")]
    assert "nichts mehr zu schicken" in _schicken(ha)
    _planen(ha, _tag(3), 2)
    _schicken(ha)
    assert _neu(attrappen)[0] == ("Linsen", "375 g"), "auch beim zweiten Mal"


def test_nachkauf_ohne_mengenfeld(ha, attrappen):
    attrappen.notiz.clear()
    _nachkauf(ha)
    _schicken(ha)
    assert _neu(attrappen) == [("Linsen (250 g)", ""), ("Möhren (2 Stück)", "")]


@pytest.mark.parametrize(
    "aendern",
    [
        lambda x: x.update(status="completed"),
        lambda x: x.update(description="500 g"),
        lambda x: x.update(summary="Rote Linsen"),
    ],
)
def test_nachkauf_laesst_geaendertes_und_gekauftes(ha, attrappen, aendern):
    _nachkauf(ha)
    linsen = next(x for x in attrappen.listen["todo.einkauf"] if x["summary"] == "Linsen")
    aendern(linsen)
    vorher = dict(linsen)
    _schicken(ha)
    assert linsen == vorher and _neu(attrappen)[-1] == ("Linsen", "125 g")


def test_nachkauf_fasst_fremdes_nicht_an(ha, attrappen):
    """Zweimal derselbe Text auf der Liste: Der von Hand eingetragene bleibt."""
    attrappen.listen["todo.einkauf"].append(
        {"uid": "hand", "summary": "Linsen", "description": "125 g", "status": "needs_action"}
    )
    _nachkauf(ha)
    _schicken(ha)
    von_hand = next(x for x in attrappen.listen["todo.einkauf"] if x["uid"] == "hand")
    assert von_hand["description"] == "125 g"
    assert ("Linsen", "250 g") in _neu(attrappen)


def test_nachkauf_geaendert_aber_die_antwort_blieb_aus(ha, attrappen, monkeypatch):
    _nachkauf(ha)
    echt, faelle = attrappen._todo, []

    def wackelig(r):
        antwort = echt(r)
        if r.url.path.endswith("update_item") and not faelle:
            faelle.append(1)
            raise httpx.ReadTimeout("zu spät", request=r)
        return antwort

    monkeypatch.setattr(attrappen, "_todo", wackelig)
    _schicken(ha)
    assert faelle and not _einkauf(ha)["Linsen"].fertig
    _schicken(ha)
    assert _neu(attrappen) == [("Linsen", "250 g"), ("Möhren", "2 Stück")]
    assert _einkauf(ha)["Linsen"].fertig


def test_salz_steht_einmal_da(e):
    mit = PFANNE | {"zutaten": "1 Prise Salz\n2 Möhren\nMöhren"}
    _anlegen(e, SUPPE, mit)
    _planen(e, MO, 1)
    _planen(e, _tag(1), 2)
    zeilen = [z for z in _lesen(e, essen.einkauf, MO, MO) if "Salz" in z.name]
    assert [z.tage for z in zeilen] == ["Mo und Di"]
    namen = [z.name for z in _lesen(e, essen.einkauf, MO, MO)]
    assert namen.count("Möhren") == 2, "was selten im Haus ist, bleibt getrennt"


def test_tagblatt_suche_und_schon_geplantes(e):
    _anlegen(e, *(PFANNE | {"name": f"Gericht {i}"} for i in range(1, 7)), SUPPE)
    _planen(e, _tag(1), 7)
    seite = e.get(f"/essen/tag/{MO}").text
    assert "diese Woche schon am Dienstag" in seite
    treffer = e.get(f"/essen/tag/{MO}", params={"q": "linsen"}).text
    assert "Ein Rezept passt" in treffer and "Gericht 1" not in treffer
    assert 'value="linsen"' in treffer
    assert "steht hier schon" in e.get(f"/essen/tag/{_tag(1)}", params={"q": "linsen"}).text
    assert "Kein Rezept passt" in e.get(f"/teile/essen/tag/{MO}", params={"q": "zzz"}).text
    _planen(e, MO, 7)  # und zweimal in der Woche geht


def test_tagblatt_nennt_den_tag(e):
    teil = e.get(f"/teile/essen/tag/{_tag(2)}").text
    assert "Mittwoch, 6. Januar</h2>" in teil and "data-blatt-zu" in teil
    assert "data-blatt-zu" not in e.get(f"/essen/tag/{MO}").text


def test_doppeltes_rezept_wird_gefragt(e):
    _anlegen(e, SUPPE | {"link": LINK})
    for daten in (SUPPE | {"name": " linsensuppe "}, SUPPE | {"name": "Neu", "link": LINK}):
        r = e.post("/essen/rezepte/neu", data=daten)
        assert r.status_code == 422 and "gibt es schon" in r.text and "Trotzdem speichern" in r.text
    assert len(_lesen(e, essen.rezepte, MO)) == 1
    _anlegen(e, SUPPE | {"trotzdem": "1"})
    assert len(_lesen(e, essen.rezepte, MO)) == 2
    r = e.post("/essen/rezepte/1/bearbeiten", data=SUPPE)
    assert r.status_code == 303, "beim Ändern fragt niemand"


def test_wieder_anbieten(ha, attrappen):
    _anlegen(ha, SUPPE)
    _planen(ha, MO)
    _schicken(ha)
    _setzen(ha, "Linsen", wieder="1")
    assert not _einkauf(ha)["Linsen"].fertig and _einkauf(ha)["Möhren"].fertig
    _schicken(ha)
    assert [n for n, _ in _neu(attrappen)] == ["Linsen", "Möhren", "Linsen"]


def test_liste_ohne_mengenfeld(ha, attrappen):
    attrappen.notiz.clear()
    _anlegen(ha, SUPPE)
    _planen(ha, MO)
    _schicken(ha)
    assert _neu(attrappen) == [("Linsen (125 g)", ""), ("Möhren (2 Stück)", "")]


def test_ausfall_beim_schicken(ha, attrappen):
    _anlegen(ha, SUPPE)
    _planen(ha, MO)
    attrappen.aus.add("ha.example")
    seite = _schicken(ha)
    assert "Es wurde nichts verschickt" in seite and "meldung-fehler" in seite
    attrappen.aus.clear()
    assert "2 Artikel stehen jetzt" in _schicken(ha)
    assert len(_neu(attrappen)) == 2


def test_antwort_bleibt_aus_aber_der_artikel_kam_an(ha, attrappen, monkeypatch):
    _anlegen(ha, SUPPE)
    _planen(ha, MO)
    echt, faelle = attrappen._todo, {"n": 0}

    def wackelig(r):
        antwort = echt(r)
        if r.url.path.endswith("add_item"):
            faelle["n"] += 1
            if faelle["n"] == 2:
                raise httpx.ReadTimeout("zu spät", request=r)
        return antwort

    monkeypatch.setattr(attrappen, "_todo", wackelig)
    seite = _schicken(ha)
    assert "1 von 2 Artikeln sind angekommen" in seite and "noch einmal versuchen" in seite
    assert _einkauf(ha)["Linsen"].fertig and not _einkauf(ha)["Möhren"].fertig
    _schicken(ha)
    assert _neu(attrappen) == [("Linsen", "125 g"), ("Möhren", "2 Stück")], "nichts doppelt"
    assert all(z.fertig for z in _einkauf(ha).values() if z.an)


def test_ohne_liste_oder_verbindung(ha, attrappen):
    _anlegen(ha, SUPPE)
    _planen(ha, MO)
    assert "zuerst eine Einkaufsliste" in _schicken(ha, "todo.fremd")
    assert "zuerst eine Einkaufsliste" in _schicken(ha, "light.kueche")
    assert not _neu(attrappen)
    assert ha.post("/einstellungen/verbindungen/homeassistant/trennen").status_code == 303
    assert "fehlt noch die Verbindung zu Home Assistant" in ha.get("/essen/einkauf").text


def test_mehrere_listen_merken_die_letzte(ha, attrappen):
    with ha.app.state.db.schreiben() as con:
        beide = [
            {"kennung": "todo.einkauf", "name": "Supermarkt"},
            {"kennung": "todo.drogerie", "name": "Drogerie"},
        ]
        einstellungen.setzen(con, "haushalt_einkauf", {"listen": beide})
    _anlegen(ha, SUPPE)
    _planen(ha, MO)
    seite = ha.get("/essen/einkauf").text
    assert seite.index('value="todo.einkauf"') < seite.index('value="todo.drogerie"')
    _schicken(ha, "todo.drogerie")
    assert _neu(attrappen, "todo.drogerie") == [("Linsen (125 g)", ""), ("Möhren (2 Stück)", "")]
    _setzen(ha, "Linsen", wieder="1")
    seite = ha.get("/essen/einkauf").text
    assert seite.index('value="todo.drogerie"') < seite.index('value="todo.einkauf"')


# --- Rezept per Link -----------------------------------------------------------------------------

LD = {
    "@type": "Recipe",
    "name": "Kürbissuppe",
    "recipeYield": "4 Portionen",
    "totalTime": "PT35M",
    "recipeIngredient": ["1 kg Kürbis", "½ l Brühe", "Salz"],
    "recipeInstructions": "Kochen.\nPürieren.",
    "image": "https://bilder.example/k.jpg",
}
LINK = "https://rezepte.example/kuerbis"


def _html(ld=None, rumpf=""):
    kopf = f'<script type="application/ld+json">{json.dumps(ld)}</script>' if ld else ""
    return httpx.Response(200, html=f"<html><head>{kopf}</head><body>{rumpf}</body></html>")


def _holen(c, link=LINK):
    r = c.post("/essen/holen", data={"link": link})
    assert r.status_code == 303, r.text
    return r.headers["location"]


def test_link_mit_rezept_ohne_modell(e, attrappen):
    attrappen.seiten = {
        "rezepte.example/kuerbis": _html(LD),
        "bilder.example/k.jpg": httpx.Response(200, content=jpeg(1)),
    }
    ort = _holen(e, "rezepte.example/kuerbis")
    seite = e.get(ort).text
    assert "Kürbissuppe" in seite and "umgerechnet auf 2 Portionen" in seite
    assert "500 g" in seite and "250 ml" in seite and "Prüfen:" not in seite
    assert not _lesen(e, essen.rezepte, MO), "erst nach dem Prüfen"
    bild = e.get(f"{ort}/bild")
    assert bild.headers["content-type"] == "image/jpeg" and ORT not in bild.content
    assert "sandbox" in bild.headers["content-security-policy"]
    r = e.post(f"{ort}/speichern", data={"vegetarisch": "1"})
    assert r.headers["location"] == "/essen/rezepte/1"
    r = _lesen(e, essen.rezept, 1, MO)
    assert (r.portionen, r.minuten, r.link, r.vegetarisch) == (4, 35, LINK, True)
    assert r.zutaten.startswith("1 kg Kürbis") and r.bild
    assert e.get("/essen/rezepte/1/bild").content == bild.content
    # Zweiter Tipp: nichts doppelt
    assert e.post(f"{ort}/speichern").headers["location"] == "/essen/rezepte"
    assert len(_lesen(e, essen.rezepte, MO)) == 1
    neu = SUPPE | {"ohne_bild": "1"}
    e.post("/essen/rezepte/1/bearbeiten", data=neu)
    assert e.get("/essen/rezepte/1/bild").status_code == 404


def test_portionen_unbekannt(e, attrappen):
    attrappen.seiten = {"rezepte.example/kuerbis": _html(LD | {"recipeYield": "1 Blech"})}
    ort = _holen(e)
    assert "1 Blech" in e.get(ort).text
    assert e.post(f"{ort}/speichern").status_code == 422
    assert e.post(f"{ort}/speichern", data={"portionen": "6"}).status_code == 303
    assert _lesen(e, essen.rezept, 1, MO).portionen == 6


def test_erst_aendern_und_verwerfen(e, attrappen):
    attrappen.seiten = {
        "rezepte.example/kuerbis": _html(LD),
        "bilder.example/k.jpg": httpx.Response(200, content=PNG),
    }
    nr = _holen(e).rsplit("/", 1)[1]
    seite = e.get(f"/essen/rezepte/neu?entwurf={nr}").text
    assert "1 kg Kürbis" in seite and LINK in seite
    r = e.post("/essen/rezepte/neu", data=SUPPE | {"entwurf": nr, "link": LINK})
    assert r.headers["location"] == "/essen/rezepte/1"
    assert e.get("/essen/rezepte/1/bild").content == PNG
    r = e.post("/essen/rezepte/neu", data=SUPPE | {"entwurf": nr})
    assert r.headers["location"] == "/essen/rezepte"
    ort = _holen(e)
    assert e.post(f"{ort}/verwerfen").headers["location"] == "/essen/holen"
    assert e.get(ort).status_code == 404


def test_offene_entwuerfe_sind_wieder_zu_finden(e, attrappen):
    attrappen.seiten = {
        "rezepte.example/kuerbis": _html(LD),
        "rezepte.example/leer": httpx.Response(404),
    }
    ort = _holen(e)
    e.post("/essen/holen", data={"link": "https://rezepte.example/leer"})
    for wo in ("rezepte", "holen"):
        seite = e.get(f"/essen/{wo}").text
        assert "Noch nicht fertig" in seite and "Kürbissuppe" in seite and f'href="{ort}"' in seite
        assert seite.count('class="entwurf"') == 1, "eine Seite ohne Rezept ist kein Entwurf"
    r = e.post(f"{ort}/verwerfen", data={"von": "rezepte"})
    assert r.headers["location"] == "/essen/rezepte"
    assert "Noch nicht fertig" not in e.get("/essen/rezepte").text


def test_geholtes_doppelt(e, attrappen):
    attrappen.seiten = {"rezepte.example/kuerbis": _html(LD)}
    assert e.post(f"{_holen(e)}/speichern").status_code == 303
    ort = _holen(e)
    assert "gibt es schon. Trotzdem speichern?" in e.get(ort).text
    assert e.post(f"{ort}/speichern").status_code == 422
    assert e.post(f"{ort}/speichern", data={"trotzdem": "1"}).status_code == 303
    assert len(_lesen(e, essen.rezepte, MO)) == 2


def test_link_ohne_rezept_und_ohne_modell(e, attrappen):
    attrappen.seiten = {"rezepte.example/kuerbis": _html(rumpf="<p>Nur eine Geschichte</p>")}
    ort = _holen(e)
    seite = e.get(ort).text
    assert "kein lesbares Rezept" in seite and "Sprachmodell lesen" not in seite
    nr = ort.rsplit("/", 1)[1]
    assert f"/essen/rezepte/neu?entwurf={nr}" in seite
    assert f'value="{LINK}"' in e.get(f"/essen/rezepte/neu?entwurf={nr}").text
    assert e.post(f"{ort}/lesen").status_code == 422
    assert "kein Sprachmodell" in e.post("/essen/holen/text", data={"text": "x" * 50}).text


def test_adresse_im_heimnetz(e, attrappen, namen):
    namen["router.example"] = [".".join(("192", "168", "0", "1"))]
    seite = e.get(_holen(e, "http://router.example/")).text
    assert "nicht erlaubt" in seite and not attrappen.aufrufe


@pytest.mark.parametrize("link", ["", "  ", "javascript:alert(1)", "ftp://x.example"])
def test_unsinnige_links(e, attrappen, link):
    r = e.post("/essen/holen", data={"link": link})
    assert r.status_code == 422 or "nicht erlaubt" in e.get(r.headers["location"]).text
    assert not attrappen.aufrufe


def test_bild_das_keines_ist(e, attrappen):
    attrappen.seiten = {
        "rezepte.example/kuerbis": _html(LD),
        "bilder.example/k.jpg": httpx.Response(200, text="<script>alert(1)</script>"),
    }
    ort = _holen(e)
    assert e.get(f"{ort}/bild").status_code == 404 and "/bild" not in e.get(ort).text


# --- Mit Sprachmodell ----------------------------------------------------------------------------

ORIGINAL = """Linsensuppe für 4 Personen, fertig in 40 Minuten
250 g Tellerlinsen
2 Möhren
1 EL Öl
Möhren schneiden und im Öl anbraten. Mit den Linsen 30 Minuten kochen."""


def _gefragt(attrappen):
    r = next(r for r in attrappen.aufrufe if r.method == "POST")
    return json.loads(r.content)["messages"]


def test_seite_nur_auf_knopfdruck(modell, attrappen):
    rumpf = "<nav>Menü</nav>" + "".join(f"<p>{z}</p>" for z in ORIGINAL.splitlines())
    attrappen.seiten = {"rezepte.example/kuerbis": _html(rumpf=rumpf)}
    ort = _holen(modell)
    assert all(r.url.host != "modell.example" for r in attrappen.aufrufe)
    assert "Vom Sprachmodell lesen lassen" in modell.get(ort).text
    attrappen.modell_dauer = 0.3
    assert modell.post(f"{ort}/lesen").status_code == 303
    assert 'hx-trigger="every 2s"' in modell.get(ort).text
    modell.post(f"{ort}/lesen")  # zweiter Tipp kostet nichts
    _warten()
    seite = modell.get(ort).text
    assert "Alle Mengen und Zutaten stehen so im Original" in seite and "every 2s" not in seite
    fragen = [r for r in attrappen.aufrufe if r.method == "POST"]
    assert len(fragen) == 1
    text = json.dumps(_gefragt(attrappen), ensure_ascii=False)
    assert "250 g Tellerlinsen" in text and "Menü" not in text
    assert "rezepte.example" not in text and "Alex" not in text and "Kim" not in text
    assert _lesen(modell, ki.verbrauch)[0] == 2  # mit der Probe beim Verbinden


def test_text_und_erfundene_mengen(modell, attrappen):
    falsch = REZEPT | {"zutaten": ["400 g Tellerlinsen", "2 Möhren", "1 EL Öl", "1 Chili"]}
    attrappen.modell_antworten = [json.dumps({"rezept": falsch})]
    text = f"{ORIGINAL}\nLiebe Grüße, Kim, kim@post.example"
    ort = modell.post("/essen/holen/text", data={"text": text}).headers["location"]
    _warten()
    seite = modell.get(ort).text
    assert "2 Angaben stehen" in seite and seite.count("Prüfen:") == 2
    assert "die Menge steht so nicht im Original" in seite
    gesendet = json.dumps(_gefragt(attrappen), ensure_ascii=False)
    assert "Kim" not in gesendet and "post.example" not in gesendet


def test_foto(modell, attrappen):
    datei = {"foto": ("ich-in-musterstadt.jpg", jpeg(6), "image/jpeg")}
    ort = modell.post("/essen/holen/foto", files=datei).headers["location"]
    _warten()
    seite = modell.get(ort).text
    assert "ohne Gegenprobe" in seite and "Linsensuppe" in seite
    frage = _gefragt(attrappen)[-1]["content"]
    daten = frage[1]["image_url"]["url"]
    assert daten.startswith("data:image/jpeg;base64,") and "musterstadt" not in json.dumps(frage)
    assert ORT not in base64.b64decode(daten.split(",")[1])
    with modell.app.state.db.lesen() as con:
        z = con.execute("SELECT * FROM essen_import").fetchone()
        assert z["bild"] is None and z["text"] == ""


def test_foto_das_keines_ist(modell, attrappen):
    for datei in (b"", b"<svg/>", b"GIF89a"):
        r = modell.post("/essen/holen/foto", files={"foto": ("x.jpg", datei, "image/jpeg")})
        assert r.status_code == 422 and 'role="alert"' in r.text
    assert modell.post("/essen/holen/foto").status_code == 422
    assert not attrappen.aufrufe


def test_modell_ohne_bilder(modell, attrappen):
    attrappen.modell_antworten = [httpx.Response(400), httpx.Response(400)]
    datei = {"foto": ("x.png", PNG, "image/png")}
    ort = modell.post("/essen/holen/foto", files=datei).headers["location"]
    _warten()
    assert "nimmt keine Fotos an" in modell.get(ort).text


@pytest.mark.parametrize(
    ("antwort", "text"),
    [
        ("kein JSON", "keine brauchbare Antwort"),
        ('{"rezept": {"name": "x"}}', "keine brauchbare Antwort"),
        ('{"rezept": 5}', "keine brauchbare Antwort"),
        ('{"rezept": null}', "kein Rezept gefunden"),
        (httpx.Response(500), ""),
        (httpx.Response(402), "Guthaben"),
    ],
)
def test_modell_scheitert(modell, attrappen, antwort, text):
    attrappen.modell_antworten = [antwort] * 2
    ort = modell.post("/essen/holen/text", data={"text": ORIGINAL}).headers["location"]
    _warten()
    seite = modell.get(ort).text
    assert text in seite and "Von Hand eintragen" in seite and "Noch einmal versuchen" in seite
    assert "Du kannst es noch einmal versuchen" in seite and "kann den Text" not in seite
    assert f'action="{ort}/verwerfen"' in seite
    attrappen.modell_antworten.clear()
    modell.post(f"{ort}/lesen")
    _warten()
    assert "250 g" in modell.get(ort).text or "125 g" in modell.get(ort).text


def test_gemeinsame_monatsgrenze(modell, attrappen):
    with modell.app.state.db.schreiben() as con:
        con.execute("UPDATE lernen_anfragen SET anzahl = 100000")
    attrappen.seiten = {
        "rezepte.example/kuerbis": _html(LD),
        "rezepte.example/leer": _html(rumpf=ORIGINAL),
    }
    assert "Obergrenze" in modell.get("/essen/holen").text
    assert modell.post("/essen/holen/text", data={"text": ORIGINAL}).status_code == 422
    assert "Kürbissuppe" in modell.get(_holen(modell)).text, "ohne Modell geht es weiter"
    ort = _holen(modell, "https://rezepte.example/leer")
    assert "Obergrenze" in modell.get(ort).text
    assert modell.post(f"{ort}/lesen").status_code == 422
    assert all(r.url.host != "modell.example" for r in attrappen.aufrufe)


def test_verworfen_waehrend_das_modell_liest(modell, attrappen):
    attrappen.modell_dauer = 0.3
    ort = modell.post("/essen/holen/text", data={"text": ORIGINAL}).headers["location"]
    modell.post(f"{ort}/verwerfen")
    _warten()
    assert modell.get(ort).status_code == 404


def test_abgebrochenes_lesen_haengt_nicht(modell, monkeypatch):
    monkeypatch.setattr(rezeptauftrag, "_faden", lambda *a: None)  # als wäre neu gestartet worden
    ort = modell.post("/essen/holen/text", data={"text": ORIGINAL}).headers["location"]
    assert "wird gelesen" in modell.get(ort).text
    with modell.app.state.db.schreiben() as con:
        con.execute("UPDATE essen_import SET beginn = beginn - 1000")
    assert "Das wurde unterbrochen" in modell.get(ort).text


def test_alte_entwuerfe_verschwinden(e):
    with e.app.state.db.schreiben() as con:
        alt = rezeptauftrag._anlegen(con, "text", text="alt")
        con.execute("UPDATE essen_import SET beginn = 5")
        rezeptauftrag._anlegen(con, "text", text="neu")
        assert rezeptauftrag.holen(con, alt) is None


# --- Vergleichen mit dem Original ----------------------------------------------------------------


def _fund(zutaten=(), schritte=(), portionen=None, minuten=None, name="Suppe"):
    return Fund(name, tuple(zutaten), tuple(schritte), portionen, "", minuten, False, ())


@pytest.mark.parametrize(
    ("zeile", "original", "gut"),
    [
        ("200 g Linsen", "200 g Linsen", True),
        ("200 g Linsen", "Linsen 200g", True),
        ("200 g Linsen", "200 g\nLinsen", True),
        ("0,5 kg Mehl", "500 g Mehl", True),
        ("1/2 l Milch", "½ Liter Milch", True),
        ("2 Möhren", "3 Zwiebeln, 2 Möhren", True),
        ("3 Möhren", "3 Zwiebeln, 2 Möhren", False),
        ("20 g Linsen", "200 g Linsen", False),
        ("200 g Linsen", "1200 g Linsen", False),
        ("5 g Salz", "1,5 g Salz", False),
        ("200 g Linsen", "200 ml Linsen", False),
        ("200 g Speck", "200 g Linsen", False),
        ("Salz", "mit Salz würzen", True),
        ("Pfeffer", "mit Salz würzen", False),
        ("2-3 Möhren", "2 bis 3 Möhren", True),
        ("2 Möhren", "2-3 Möhren", False),
        ("Für den Teig:", "", True),
    ],
)
def test_zutat_gegen_original(zeile, original, gut):
    b = vergleichen(_fund([zeile]), f"Suppe\n{original}")
    assert (not b.zutaten) == gut, b


def test_schritte_portionen_und_zeiten():
    original = (
        "Suppe für 4 Personen\nKartoffeln 20 Minuten bei 180 Grad backen, dauert 1 Std. 10 Min."
    )
    gut = _fund(schritte=["Kartoffeln 20 Minuten bei 180 Grad backen."], portionen=4, minuten=70)
    assert vergleichen(gut, original).anzahl == 0
    b = vergleichen(
        _fund(schritte=["Kartoffeln 25 Minuten backen."], portionen=6, minuten=30), original
    )
    assert b.portionen and b.minuten and "25" in b.schritte[0]
    b = vergleichen(_fund(schritte=["Kartoffeln mit Speck backen."], name="Auflauf"), original)
    assert b.name


def test_persoenliches_bleibt_da():
    text = "Von Kim (kim@post.example), Tel. +49 170 1234567, Kims Suppe: 200 g Kimchi, 0,5 l"
    neu = ohne_persoenliches(text, ["Kim", "Alex"])
    assert "Kimchi" in neu and "200 g" in neu and "0,5 l" in neu
    assert "Kims" not in neu and "post.example" not in neu and "170" not in neu


def test_portionen_pruefen():
    with pytest.raises(EingabeFehler):
        essen.zahl("1e3", "Portionen", 99)
    assert essen.zahl(" 4 ", "Portionen", 99) == 4


def test_unsinniger_link_nennt_keinen_server(e):
    r = e.post("/essen/rezepte/neu", data=SUPPE | {"link": "ftp://rezepte.example/x"})
    assert r.status_code == 422 and "8123" not in r.text and "https://" in r.text


def test_kategorie_loeschen_nennt_die_folgen(e):
    seite = e.get("/essen/kategorien").text
    assert "danach keine Kategorie" not in seite
    with e.app.state.db.lesen() as con:
        kuchen = next(k for k in essen_kategorien.alle(con) if not k.woche and k.original)
    _anlegen(e, SUPPE | {f"k-{kuchen.id}": "1"})
    seite = e.get("/essen/kategorien").text
    assert "Eines hat danach keine Kategorie mehr" in seite and "zwei Portionen umger" in seite
