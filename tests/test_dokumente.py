"""Dokumente: Textstellen, neue Post, Regeln, Fristen, Steuermappe, Suche, Hochladen."""

import io
import threading
import time
import zipfile
from datetime import date, timedelta

import httpx
import pytest

from app import dokumente as d
from app import einstellungen, fundstellen, steuermappe, suche
from app.dienste import paperless
from app.dienste.paperless import Dok
from app.einstellungen import EingabeFehler
from app.web import heute
from tests.attrappe_paperless import AUFTRAG, BRIEF, PAPERLESS, PDF
from tests.attrappen import TOKEN

VOM = date(2026, 3, 2)


def _verbinden(c, **anders):
    daten = {"adresse": PAPERLESS, "schluessel": TOKEN, **anders}
    return c.post("/einstellungen/verbindungen/paperless", data=daten)


@pytest.fixture
def an(c):
    c.post("/einstellungen/bereiche", data={"bereich": ["dokumente"]})
    return c


@pytest.fixture
def post(an, attrappen):
    assert _verbinden(an).status_code == 303
    attrappen.aufrufe.clear()
    return an


def _lesen(c, f, *args):
    with c.app.state.db.lesen() as con:
        return f(con, *args)


def _speichern(c, *eintraege):
    with c.app.state.db.schreiben() as con:
        for e in eintraege:
            d.speichern(con, e)


def _eintrag(nr, titel="Beleg", absender="Amt Beispiel", datum=VOM, bereich="haus", **mehr):
    return d.Eintrag(nr, titel, absender, datum, bereich, **mehr)


def _form(**anders):
    return {"bereich": "haus", "thema": "", "jahr": "2026", **anders}


# --- Fundstellen ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "cent"),
    [
        ("Rechnungsbetrag: 1.234,56 €", 123456),
        ("Netto 100,00 €\nMwSt 19,00 €\nGesamtbetrag\n119,00 EUR", 11900),
        ("Bitte zahlen Sie. Zu zahlender Betrag EUR 45,00", 4500),
        ("Summe 12,-", 1200),
        ("Menge 3, Kaffee 7,90 €, Kuchen 3,20 €", 790),
    ],
)
def test_betrag_gefunden(text, cent):
    assert fundstellen.betraege(text)[0].cent == cent


@pytest.mark.parametrize(
    "text",
    ["", "Zinssatz 3,45 % vom Betrag 4,00 %", "Betrag folgt", "Tel. 0123,4567", "Betrag 0,00 €"],
)
def test_kein_betrag(text):
    assert fundstellen.betraege(text) == []


@pytest.mark.parametrize(
    ("text", "tag", "art"),
    [
        ("Zahlbar bis 14.03.2026 ohne Abzug", date(2026, 3, 14), "zahlen"),
        ("Der Betrag ist fällig zum 1. April 2026.", date(2026, 4, 1), "zahlen"),
        ("Bitte bis spätestens Freitag, den 13.03.26 überweisen", date(2026, 3, 13), "zahlen"),
        ("zahlbar innerhalb von 14 Tagen", date(2026, 3, 16), "zahlen"),
        ("Zahlungsziel: 30 Tage", date(2026, 4, 1), "zahlen"),
        ("Der Vertrag ist kündbar bis zum 30.11.2026", date(2026, 11, 30), "kuendigen"),
        ("Widerspruch innerhalb eines Monats nach Bekanntgabe", date(2026, 4, 2), "widerspruch"),
        ("Sie können binnen vier Wochen Einspruch einlegen", date(2026, 3, 30), "widerspruch"),
        ("Um Rückmeldung bis 20.03.2026 wird gebeten", date(2026, 3, 20), "antworten"),
    ],
)
def test_frist_gefunden(text, tag, art):
    f = fundstellen.fristen(text, VOM)[0]
    assert (f.tag, f.art) == (tag, art)
    assert f.gerechnet == any(w in text for w in ("innerhalb", "binnen", "ziel"))


@pytest.mark.parametrize(
    "text",
    [
        "Zahlung vom 05.03.2026 erhalten",  # kein „bis“
        "Zahlbar bis 01.02.2026",  # vor dem Dokument
        "Zahlbar bis 31.02.2027",  # gibt es nicht
        "Kündigungsfrist drei Monate",
        "Widerruf innerhalb von 14 Tagen",
    ],
)
def test_keine_frist(text):
    assert fundstellen.fristen(text, VOM) == []


def test_textstelle_zeigt_umgebung():
    s = fundstellen.betraege("x " * 80 + "Rechnungsbetrag 84,50 € danke " + "y " * 80)[0].stelle
    assert s.treffer == "84,50" and s.vor.startswith("… ") and "Rechnungsbetrag" in s.vor
    assert s.nach.startswith(" € danke") and s.nach.endswith(" …")


def test_langer_text_bleibt_schnell():
    text = ("zahlbar bis Rechnungsbetrag innerhalb von Widerspruch 12.03. " * 5000)[:300_000]
    beginn = time.monotonic()
    fundstellen.fristen(text, VOM), fundstellen.betraege(text)
    assert time.monotonic() - beginn < 5


# --- Rechnen und Lesen ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("roh", "cent"),
    [("84,50", 8450), ("1.234,5 €", 123450), ("12.5", 1250), ("7", 700), ("", None)],
)
def test_betrag_lesen(roh, cent):
    assert d.betrag_lesen(roh) == cent


@pytest.mark.parametrize("roh", ["abc", "0", "-5", "1,234", "99999999999"])
def test_betrag_falsch(roh):
    with pytest.raises(EingabeFehler):
        d.betrag_lesen(roh)


def test_anzeige():
    assert d.euro(123456) == "1.234,56\u00a0€"
    assert d.wann(VOM, VOM) == "heute" and d.wann(VOM, VOM + timedelta(days=3)).startswith("seit 3")
    assert d.wann(date(2027, 1, 5), VOM) == "bis 5. Jan. 2027"
    assert d.ohne_betrag("Rechnung 1.234,56 € Strom") == "Rechnung Strom"
    assert d.steuerjahr(date(2027, 7, 31)) == 2026 and d.steuerjahr(date(2027, 8, 1)) == 2027


# --- Verbindung ----------------------------------------------------------------------------------


def test_ausgeschaltet(c):
    for pfad in ("/dokumente", "/dokumente/1", "/dokumente/steuer", "/teile/dokumente/neu"):
        assert c.get(pfad).status_code == 404
    assert c.post("/dokumente/1/erledigt").status_code == 404


def test_ohne_anmeldung(post):
    post.cookies.clear()
    for pfad in ("/dokumente", "/dokumente/1/bild", "/dokumente/steuer/2026/mappe.zip"):
        assert post.get(pfad).headers["location"].startswith("/login")
    assert post.post("/dokumente/hochladen", files={"datei": ("a.pdf", PDF)}).status_code == 303


def test_noch_nicht_verbunden(an):
    assert "Paperless verbinden" in an.get("/teile/dokumente/neu").text
    assert an.get("/teile/dokumente").text == ""
    assert an.get("/dokumente").status_code == 200
    assert "muss Paperless verbunden sein" in an.get("/dokumente/hochladen").text


def test_verbinden(an, attrappen):
    r = _verbinden(an, schluessel="falsch")
    assert r.status_code == 422 and "lehnt den Schlüssel ab" in r.text
    r = _verbinden(an, link="http://name:pw@x.example")
    assert r.status_code == 422
    assert _verbinden(an, link="https://post.example/").status_code == 303
    assert _lesen(an, d.ab, date(2000, 1, 1)) == heute()
    seite = an.get("/einstellungen/verbindungen/paperless").text
    assert "https://post.example" in seite and TOKEN not in seite
    assert 'href="https://post.example/documents/1/details"' in an.get("/dokumente/1").text
    # Neu verbinden setzt den Anfang nicht zurück
    an.post("/dokumente/ab", data={"ab": "2020-01-01"})
    _verbinden(an)
    assert _lesen(an, d.ab, heute()) == date(2020, 1, 1)


def test_alte_version(an, attrappen):
    attrappen.antworten["/api/documents/"] = httpx.Response(406)
    assert "ab 2.16" in _verbinden(an).text


# --- Neu eingegangen -----------------------------------------------------------------------------


def test_nur_ab_dem_einrichtungstag(post, attrappen):
    seite = post.get("/teile/dokumente/neu").text
    assert "Abschlag Strom" in seite and "Stadtwerke Beispiel" in seite
    assert "84,50" in seite and "Zahlen bis" in seite
    assert "Versicherungsschein" not in seite and "4 Dokumente" in seite
    r = post.post("/dokumente/ab", data={"ab": "1990-01-01"})
    assert r.status_code == 303
    assert "Versicherungsschein" in post.get("/dokumente/neu").text
    post.post("/dokumente/ab", data={"ab": "unsinn"})
    assert "gültiges Datum" in post.get("/dokumente/neu").text


def test_ohne_liste_aller_nummern(post, attrappen):
    """Neuere Versionen der Schnittstelle liefern „all“ nicht mehr mit."""
    attrappen.paperless.mit_all = False
    assert "4 Dokumente" in post.get("/teile/dokumente/neu").text


def test_kachel(post):
    assert "Abschlag Strom" in post.get("/teile/dokumente").text
    assert 'hx-get="/teile/dokumente"' in post.get("/").text
    for nr in (1, 2, 3, 4):
        post.post(f"/dokumente/{nr}/ablegen")
    assert post.get("/teile/dokumente").text == ""


def test_ablegen_mit_einem_tipp(post):
    kopf = {"HX-Request": "true"}
    r = post.post("/dokumente/2/ablegen", data={"bereich": "versicherung"}, headers=kopf)
    assert "liegt unter Versicherung" in r.text and "Immer so für Musterschutz" in r.text
    assert "3 Dokumente" in r.text
    # Wer später tippt, überschreibt nichts
    r = post.post("/dokumente/2/ablegen", data={"bereich": "auto"}, headers=kopf)
    assert "schon eingeordnet" in r.text
    assert _lesen(post, d.eintrag, 2).bereich == "versicherung"
    r = post.post("/dokumente/4/ablegen", data={"bereich": "ohne"})
    assert r.headers["location"] == "/dokumente/neu"
    assert _lesen(post, d.eintrag, 4).bereich == ""
    r = post.post("/dokumente/1/ablegen", data={"bereich": "erfunden"}, headers=kopf)
    assert "Bitte einen Bereich wählen" in r.text and _lesen(post, d.eintrag, 1) is None
    r = post.post("/dokumente/99/ablegen", data={"bereich": "haus"}, headers=kopf)
    assert "nicht mehr" in r.text


def test_immer_so_und_nach_regel(post, attrappen):
    post.post("/dokumente/2/ablegen", data={"bereich": "versicherung"})
    post.post("/dokumente/2/immer")
    assert [r.text for r in _lesen(post, d.regeln)] == [
        "Absender enthält „Musterschutz Versicherung“"
    ]
    assert post.post("/dokumente/3/immer").status_code == 404
    with post.app.state.db.schreiben() as con:
        d.vergessen(con, 2)
        d.regel_speichern(con, "titel", "sommerfest", "sonstiges")
        d.regel_speichern(con, "text", "zahlbar bis", "haus")
    seite = post.get("/teile/dokumente/neu").text
    assert "2 Vorschläge ohne Frist" in seite  # die Stromrechnung nennt eine Frist
    post.post("/dokumente/nach-regel", data={"nr": [2, 4, 3]})
    assert _lesen(post, d.eintrag, 2).bereich == "versicherung"
    assert _lesen(post, d.eintrag, 4).bereich == "sonstiges"
    assert _lesen(post, d.eintrag, 3) is None


def test_paperless_aus(post, attrappen):
    _speichern(post, _eintrag(1, "Abschlag Strom", frist=heute(), art="zahlen"))
    attrappen.aus.add("paperless.example")
    assert "nicht erreichbar" in post.get("/teile/dokumente/neu").text
    assert post.get("/teile/dokumente").text == ""
    assert "Abschlag Strom" in post.get("/dokumente").text
    assert "Ändern geht trotzdem" in post.get("/dokumente/1").text
    assert post.post("/dokumente/1", data=_form()).status_code == 303
    r = post.post("/dokumente/2", data=_form())
    assert r.status_code == 422 and "nicht erreichbar" in r.text
    assert "Abschlag Strom" in post.get("/dokumente/suche?q=strom").text
    assert post.get("/dokumente/1/bild").status_code == 502


def test_aus_wird_nicht_dauernd_gefragt(post, attrappen):
    attrappen.aus.add("paperless.example")
    for _ in range(3):
        post.get("/teile/dokumente/neu")
    assert len(attrappen.aufrufe) == 2  # Absender und Dokumente zugleich, dann ist Ruhe


def test_noch_einmal_versuchen_zeigt_keine_alte_meldung(post, attrappen):
    attrappen.aus.add("paperless.example")
    assert "nicht erreichbar" in post.get("/dokumente/neu").text
    attrappen.aus.clear()
    speicher = post.app.state.speicher
    uhr = speicher._uhr
    speicher._uhr = lambda: uhr() + paperless.FEHLER_S + 0.1
    seite = post.get("/dokumente/neu").text
    assert "nicht erreichbar" not in seite and "Abschlag Strom" in seite


def test_langsames_paperless_wird_gleichzeitig_gefragt(post, attrappen, monkeypatch):
    """Absender und Dokumente warten aufeinander: Nacheinander käme nie jemand vorbei."""
    treffen, echt = threading.Barrier(2, timeout=5), attrappen.paperless.antwort

    def antwort(r):
        if "/correspondents/" in r.url.path or "id__in" in str(r.url):
            treffen.wait()
        return echt(r)

    monkeypatch.setattr(attrappen.paperless, "antwort", antwort)
    assert "Stadtwerke Beispiel" in post.get("/dokumente/1").text


# --- Ein Dokument --------------------------------------------------------------------------------


def test_vorschlaege_gelten_erst_nach_bestaetigung(post):
    seite = post.get("/dokumente/1").text
    assert "<mark>84,50</mark>" in seite and "zahlbar bis" in seite
    assert 'name="betrag_wahl" value="" checked' in seite
    assert 'name="frist_wahl" value="" checked' in seite
    bis = heute() + timedelta(days=9)
    post.post(
        "/dokumente/1",
        data=_form(betrag_wahl="8450", frist_wahl=f"{bis}|zahlen", thema="handwerker", immer="1"),
    )
    e = _lesen(post, d.eintrag, 1)
    assert (e.betrag, e.frist, e.art, e.thema, e.jahr) == (8450, bis, "zahlen", "handwerker", 2026)
    assert _lesen(post, d.regeln)[0].thema == "handwerker"
    assert f'value="{bis}|zahlen" checked' in post.get("/dokumente/1").text


def test_selbst_eingetragen_geht_vor(post):
    post.post(
        "/dokumente/1",
        data=_form(betrag_wahl="8450", betrag="90", frist="2026-05-01", art="antworten"),
    )
    e = _lesen(post, d.eintrag, 1)
    assert (e.betrag, e.frist, e.art) == (9000, date(2026, 5, 1), "antworten")
    assert "eingetragen" in post.get("/dokumente/1").text


@pytest.mark.parametrize(
    "falsch",
    [
        {"bereich": ""},
        {"bereich": "keller"},
        {"thema": "yacht"},
        {"thema": "arbeit", "jahr": "26"},
        {"betrag": "viel"},
        {"betrag": "", "betrag_wahl": "-5"},
        {"frist": "2026-02-31"},
        {"frist": "2026-05-01", "art": "tanzen"},
        {"frist_wahl": "2026-05-01|tanzen"},
        {"frist_wahl": "quatsch"},
    ],
)
def test_falsche_eingaben_bleiben_stehen(post, falsch):
    r = post.post("/dokumente/1", data=_form(**{"betrag": "33,30", **falsch}))
    assert r.status_code == 422 and 'role="alert"' in r.text
    assert f'value="{falsch.get("betrag", "33,30")}"' in r.text
    assert _lesen(post, d.eintrag, 1) is None


def test_speichern_und_naechstes(post):
    r = post.post("/dokumente/1", data=_form(weiter="1"))
    assert r.headers["location"] == "/dokumente/2"
    for nr in (2, 3):
        post.post(f"/dokumente/{nr}/ablegen")
    assert post.post("/dokumente/4", data=_form(weiter="1")).headers["location"] == "/dokumente"


def test_geloescht_in_paperless(post, attrappen):
    post.post("/dokumente/1", data=_form())
    attrappen.paperless.dokumente.pop(0)
    post.app.state.speicher.leeren()
    seite = post.get("/dokumente/1").text
    assert "nicht mehr" in seite and "In Paperless öffnen" not in seite
    post.post("/dokumente/1/vergessen")
    assert post.get("/dokumente/1").status_code == 404
    assert post.get("/dokumente/99999999999999999999").status_code == 404


def test_bild(post, attrappen):
    r = post.get("/dokumente/1/bild")
    assert r.content == BRIEF and "private" in r.headers["cache-control"]
    assert post.get("/dokumente/77/bild").status_code == 404
    attrappen.antworten["/api/documents/2/thumb/"] = httpx.Response(
        200, content=b"<svg>", headers={"content-type": "image/svg+xml"}
    )
    assert post.get("/dokumente/2/bild").status_code == 502


# --- Fristen -------------------------------------------------------------------------------------


def test_steht_an_ohne_betrag(post):
    bald, spaet = heute() + timedelta(days=3), heute() + timedelta(days=40)
    _speichern(
        post,
        _eintrag(1, "Rechnung 84,50 €", betrag=8450, frist=bald, art="zahlen"),
        _eintrag(2, "Später", frist=spaet, art="kuendigen"),
    )
    teil = post.get("/teile/anstehend").text
    assert "Zahlen: Rechnung" in teil and "84,50" not in teil and "Später" not in teil
    assert "Später" in post.get("/dokumente").text
    r = post.post("/dokumente/1/erledigt", headers={"HX-Request": "true"})
    assert r.status_code == 204 and r.headers["hx-trigger"] == "anstehend"
    assert "Rechnung" not in post.get("/teile/anstehend").text
    assert _lesen(post, d.eintrag, 1).erledigt == heute().isoformat()
    # Speichern lässt „erledigt“ stehen, eine neue Frist ist wieder offen
    post.post("/dokumente/1", data=_form(frist_wahl=f"{bald}|zahlen", erledigt="1"))
    assert _lesen(post, d.eintrag, 1).erledigt
    post.post("/dokumente/1", data=_form(frist=str(spaet), art="zahlen", erledigt="1"))
    assert _lesen(post, d.eintrag, 1).erledigt is None


# --- Regeln --------------------------------------------------------------------------------------


def test_regel_auf_den_bestand(post, attrappen):
    r = post.post(
        "/dokumente/regeln",
        data={
            "feld": "absender",
            "enthaelt": "musterschutz",
            "bereich": "versicherung",
            "thema": "versicherungen",
        },
    )
    ziel = r.headers["location"]
    vorschau = post.get(ziel).text
    assert "2 Dokumente passen" in vorschau and "Versicherungsschein" in vorschau
    assert _lesen(post, d.je_bereich) == {}, "die Vorschau ändert nichts"
    post.post(f"{ziel}/anwenden", data={"nr": [5, 6]})  # 6 passt nicht zur Regel
    assert _lesen(post, d.bekannte) == {5}
    e = _lesen(post, d.eintrag, 5)
    assert (e.thema, e.jahr) == ("versicherungen", e.datum.year)
    assert "Ein Dokument passt" in post.get(ziel).text
    post.post(f"{ziel}/entfernen")
    assert _lesen(post, d.regeln) == [] and post.get(ziel).status_code == 404


def test_regel_gleiche_bedingung_ersetzt(post):
    with post.app.state.db.schreiben() as con:
        a = d.regel_speichern(con, "titel", "Strom", "haus")
        assert d.regel_speichern(con, "titel", " strom ", "finanzen") == a
        assert [r.bereich for r in d.regeln(con)] == ["finanzen"]


@pytest.mark.parametrize(
    "falsch", [{"feld": "id"}, {"enthaelt": "ab"}, {"bereich": ""}, {"thema": "yacht"}]
)
def test_regel_falsch(post, falsch):
    daten = {"feld": "titel", "enthaelt": "Strom", "bereich": "haus", **falsch}
    r = post.post("/dokumente/regeln", data=daten)
    assert r.status_code == 422 and f'value="{daten["enthaelt"]}"' in r.text


def test_erste_regel_gilt():
    regeln = [d.Regel(1, "titel", "strom", "haus", ""), d.Regel(2, "text", "eur", "auto", "")]
    assert d.regel_fuer(regeln, Dok(1, "STROM", "", VOM, "5 EUR")).id == 1
    assert d.regel_fuer(regeln, Dok(1, "Gas", "", VOM, "5 EUR")).id == 2
    assert d.regel_fuer(regeln, Dok(1, "Gas", "", VOM)) is None


# --- Unterlagen und Suche ------------------------------------------------------------------------


def test_bereichsliste(post):
    _speichern(post, _eintrag(1, "Grundriss"), _eintrag(2, "Flyer", bereich=""))
    assert "Grundriss" in post.get("/dokumente/bereich/haus").text
    assert "Flyer" in post.get("/dokumente/bereich/ohne").text
    assert "Noch nichts hier" in post.get("/dokumente/bereich/auto").text
    assert post.get("/dokumente/bereich/keller").status_code == 404


def test_suche(post, attrappen):
    seite = post.get("/dokumente/suche", params={"q": "arbeitskosten"}).text
    assert "Ein Treffer" in seite and "Treppenhaus streichen &amp; mehr" in seite
    assert "Nichts gefunden" in post.get("/dokumente/suche?q=einhorn").text
    assert "<b>x" not in post.get("/dokumente/suche", params={"q": "<b>x"}).text
    attrappen.antworten["/api/documents/"] = httpx.Response(400)
    assert "versteht Paperless nicht" in post.get("/dokumente/suche?q=a:(").text
    attrappen.aufrufe.clear()
    post.get("/dokumente/suche?q=a")
    assert not attrappen.aufrufe


def test_gesamtsuche_ohne_netz(post, attrappen):
    _speichern(post, _eintrag(1, "Kaufvertrag Rasenmäher", bereich="geraete"))
    treffer = _lesen(post, suche.QUELLEN["dokumente"], "RASEN")
    assert [t.ziel for t in treffer] == ["/dokumente/1"] and "Geräte" in treffer[0].text
    assert not attrappen.aufrufe


# --- Steuermappe ---------------------------------------------------------------------------------


def _mappe(c):
    _speichern(
        c,
        _eintrag(1, "=Rechnung/Flur", "Maler", thema="handwerker", jahr=2026, betrag=10050),
        _eintrag(2, "Dach", "Dachdecker", thema="handwerker", jahr=2026),
        _eintrag(3, "Quittung", "Verein", thema="spenden", jahr=2026, betrag=5000),
        _eintrag(4, "Quittung", "Verein", thema="spenden", jahr=2025, betrag=4000),
        _eintrag(5, "Schein", "Kita", thema="kinder", jahr=2025),
        _eintrag(6, "Bescheid 2025", "", thema="arbeit", jahr=2025),
    )


def test_steuer_summen_und_fehlt_noch(post):
    _mappe(post)
    themen = _lesen(post, d.steuer, 2026)
    assert [(t.kennung, t.summe, t.offen) for t in themen] == [
        ("handwerker", 10050, 1),
        ("spenden", 5000, 0),
    ]
    stand = {e.absender: e.stand for e in _lesen(post, d.erwartet, 2026)}
    assert stand == {"Bescheid": "fehlt", "Verein": "da", "Kita": "fehlt"}
    weg = {"thema": "kinder", "absender": "Kita"}
    post.post("/dokumente/steuer/2026/abhaken", data=weg)
    post.post("/dokumente/steuer/2026/abhaken", data={"thema": "kinder", "absender": "Erfunden"})
    stand = {e.absender: e.stand for e in _lesen(post, d.erwartet, 2026)}
    assert stand["Kita"] == "abgehakt"
    assert "Fehlt doch" in post.get("/dokumente/steuer?jahr=2026").text
    post.post("/dokumente/steuer/2026/abhaken", data={**weg, "zurueck": "1"})
    assert {e.absender: e.stand for e in _lesen(post, d.erwartet, 2026)}["Kita"] == "fehlt"
    assert "Noch keine Belege" in post.get("/dokumente/steuer?jahr=2020").text


def test_mappe_als_zip(post, attrappen, tmp_path):
    _mappe(post)
    attrappen.antworten["/api/documents/2/download/"] = httpx.Response(404)
    r = post.get("/dokumente/steuer/2026/mappe.zip")
    assert r.headers["content-type"] == "application/zip"
    assert int(r.headers["content-length"]) == len(r.content)
    z = zipfile.ZipFile(io.BytesIO(r.content))
    ordner = "1 Handwerker und haushaltsnahe Leistungen"
    assert z.namelist() == [
        f"{ordner}/2026-03-02 Maler =Rechnung Flur (1).pdf",
        "2 Spenden/2026-03-02 Verein Quittung (3).pdf",
        "Übersicht.csv",
        "Es fehlt etwas.txt",
    ]
    assert z.read(z.namelist()[0]) == PDF
    tabelle = z.read("Übersicht.csv").decode("utf-8-sig")
    assert ";Maler;'=Rechnung/Flur;100,50;" in tabelle and "fehlt in Paperless" in tabelle
    assert not list(tmp_path.glob("tmp*")), "keine Reste"


@pytest.mark.parametrize(
    ("inhalt", "art"),
    [
        (b"<!DOCTYPE html><p>Bitte anmelden", "text/html; charset=utf-8"),
        (b'{"detail": "kaputt"}', "application/json"),
        (b"", "application/pdf"),
        (b"<html>Wartung</html>", "application/pdf"),
    ],
)
def test_mappe_nennt_was_keine_datei_ist(post, attrappen, inhalt, art):
    _mappe(post)
    antwort = httpx.Response(200, content=inhalt, headers={"content-type": art})
    attrappen.antworten["/api/documents/2/download/"] = antwort
    z = zipfile.ZipFile(io.BytesIO(post.get("/dokumente/steuer/2026/mappe.zip").content))
    assert len([n for n in z.namelist() if n.startswith("1 Handwerker")]) == 1
    assert "Handwerker und haushaltsnahe Leistungen: Dach, Dachdecker, fehlt: Paperless" in z.read(
        "Es fehlt etwas.txt"
    ).decode("utf-8-sig")
    assert ";Dach;;fehlt: Paperless" in z.read("Übersicht.csv").decode("utf-8-sig")


@pytest.mark.parametrize(
    ("text", "cent"),
    [
        ("Im Betrag sind 700,00 € Arbeitskosten.", 70000),
        ("Lohnanteil inkl. MwSt: 1.234,56 EUR", 123456),
        ("Arbeitskosten 500,00 € netto", None),
        ("300,00 € Arbeitskosten Bad, 200,00 € Arbeitskosten Flur", None),
        ("Gesamtbetrag 90,00 €", None),
    ],
)
def test_lohn_im_text(text, cent):
    fund = fundstellen.lohn(text)
    assert (fund and fund.cent) == cent


@pytest.mark.parametrize(
    ("text", "erwartet"),
    [
        ("Der Jahresbeitrag wird abgebucht", "jahr"),
        ("Zahlung vierteljährlich", "quartal"),
        ("monatlich 5,00 €, jährlich 60,00 €", ""),
        ("Rechnung", ""),
    ],
)
def test_rhythmus_im_text(text, erwartet):
    assert fundstellen.rhythmus(text) == erwartet


@pytest.mark.parametrize("grenze", ["BYTES_MAX", "DOKUMENTE_MAX"])
def test_mappe_hat_grenzen(post, monkeypatch, grenze):
    _mappe(post)
    monkeypatch.setattr(steuermappe, grenze, 2)
    r = post.get("/dokumente/steuer/2026/mappe.zip")
    assert r.status_code == 303 and "zu viel" in post.get(r.headers["location"]).text


def test_mappe_ohne_paperless_oder_leer(post, attrappen):
    r = post.get("/dokumente/steuer/2026/mappe.zip")
    assert "noch nichts in der Mappe" in post.get(r.headers["location"]).text
    _mappe(post)
    attrappen.aus.add("paperless.example")
    r = post.get("/dokumente/steuer/2026/mappe.zip")
    assert "nicht erreichbar" in post.get(r.headers["location"]).text


# --- Hochladen -----------------------------------------------------------------------------------


def _hoch(c, *dateien, **daten):
    return c.post("/dokumente/hochladen", files=[("datei", x) for x in dateien], data=daten)


def test_hochladen(post, attrappen):
    r = _hoch(post, ("../Brief Mai.PDF", PDF, "text/html"), titel="Brief vom Amt")
    assert r.status_code == 303 and AUFTRAG in r.headers["location"]
    gesendet = attrappen.paperless.hochgeladen[0]
    assert b'filename="Brief Mai.pdf"' in gesendet and b"application/pdf" in gesendet
    assert b"Brief vom Amt" in gesendet
    assert 'href="/dokumente/7"' in post.get(r.headers["location"]).text


@pytest.mark.parametrize(
    ("auftrag", "text"),
    [
        ({"status": "STARTED"}, "hx-trigger"),
        ({"status": "FAILURE", "result": "x.pdf: Not consuming x.pdf: It is a duplicate of "
          "Brief (#3)"}, 'href="/dokumente/3"'),
        ({"status": "FAILURE", "result": "kaputt"}, "nicht einlesen"),
    ],
)  # fmt: skip
def test_stand_nach_dem_hochladen(post, attrappen, auftrag, text):
    attrappen.paperless.auftrag = auftrag
    assert text in post.get(f"/teile/dokumente/hochgeladen?auftrag={AUFTRAG}").text


def test_hochladen_prueft(post, attrappen, monkeypatch):
    from app.routes import dokumente as routen

    assert "auswählen" in _hoch(post, ("", b"")).text
    assert "kein PDF, JPG oder PNG" in _hoch(post, ("a.pdf", b"<html>")).text
    r = _hoch(post, ("a.pdf", PDF), ("b.exe", b"MZ"), titel="Bleibt")
    assert r.status_code == 422 and "Bleibt" in r.text and not attrappen.paperless.hochgeladen
    monkeypatch.setattr(routen, "DATEI_MAX", 10)
    assert "größer als" in _hoch(post, ("a.pdf", PDF)).text
    monkeypatch.setattr(routen, "ANFRAGE_MAX", 20)
    assert _hoch(post, ("a.pdf", PDF)).status_code == 413


def test_token_bleibt_auf_dem_server(post):
    with post.app.state.db.lesen() as con:
        roh = con.execute("SELECT schluessel FROM verbindung WHERE dienst = 'paperless'")
        assert TOKEN not in roh.fetchone()[0]
        assert einstellungen.verbindung(con, "paperless", "x" * 40) is None
    for pfad in ("/dokumente", "/teile/dokumente/neu", "/dokumente/1"):
        assert TOKEN not in post.get(pfad).text


def test_ohne_paperless_keine_sackgassen(an):
    seite = an.get("/dokumente").text
    assert "/dokumente/hochladen" not in seite and 'role="search"' not in seite
    assert "In allen Dokumenten suchen" not in an.get("/suche?q=brief").text
    assert _verbinden(an).status_code == 303
    seite = an.get("/dokumente").text
    assert "/dokumente/hochladen" in seite and 'role="search"' in seite
    assert "In allen Dokumenten suchen" in an.get("/suche?q=brief").text
