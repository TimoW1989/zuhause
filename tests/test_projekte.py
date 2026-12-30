"""Hausprojekte: Schritte, Angebote, Kosten, Steuer, Gewährleistung und die Seiten dazu."""

from datetime import UTC, date, datetime, timedelta

import pytest

from app import anstehend, projekte, suche
from app.projekte import Angebot, Projekt, Rechnung, Schritt
from app.web import heute

HEUTE = date(2027, 3, 10)
HTMX = {"hx-request": "true"}


@pytest.fixture
def an(c):
    c.post("/einstellungen/bereiche", data={"bereich": ["projekte"]})
    return c


@pytest.fixture
def con(an):
    with an.app.state.db.schreiben() as con:
        yield con


def _projekt(con, stand="laeuft", **w):
    pid = projekte.anlegen(con, w.pop("name", "Bad renovieren"))
    return projekte.speichern(con, Projekt, pid, stand=stand, **w)


def _angebot(con, pid, **w):
    return projekte.angebot_speichern(con, pid, None, {"firma": "Muster", "betrag": "1000", **w})


def _rechnung(con, pid, **w):
    vorgabe = {"firma": "Muster", "betrag": "1000", "datum": "2027-01-10", "ueberweisung": "1"}
    return projekte.rechnung_speichern(con, pid, None, {**vorgabe, **w}, HEUTE)


def _alle(c, art):
    with c.app.state.db.lesen() as con:
        return projekte.alle(con, art)


def _punkte(con, tag=HEUTE):
    return anstehend.alle(con, tag, ["projekte"])


# --- Rechnung ----------------------------------------------------------------------------------


def test_faellige_schritte_nur_bei_laufenden(con):
    pid = _projekt(con)
    for name, tag in (("Heute", "2027-03-10"), ("Morgen", "2027-03-11"), ("Bald", "2027-03-12")):
        projekte.schritt_speichern(con, pid, None, {"name": name, "faellig": tag})
    projekte.schritt_speichern(con, pid, None, {"name": "Ohne Datum"})
    punkte = _punkte(con)
    assert [p.titel for p in punkte] == ["Heute", "Morgen"]
    assert punkte[0].text == "heute, Bad renovieren"
    projekte.speichern(con, Projekt, pid, stand="geplant")
    assert _punkte(con) == []


def test_abgehakter_schritt_laesst_sich_kurz_zuruecknehmen(con):
    sid = projekte.schritt_speichern(
        con, _projekt(con), None, {"name": "Fliesen", "faellig": "2027-03-10"}
    )
    jetzt = datetime.now(UTC)
    projekte.abhaken(con, projekte.holen(con, Schritt, sid), True, HEUTE, jetzt)
    [p] = _punkte(con)
    assert p.zuruecknehmen.endswith(f"/{sid}/offen") and not p.erledigen
    alt = projekte.holen(con, Schritt, sid)
    projekte.abhaken(con, alt, False, HEUTE, jetzt)
    projekte.abhaken(con, alt, True, HEUTE, jetzt)
    spaet = (jetzt - timedelta(minutes=10)).isoformat(timespec="seconds")
    projekte.speichern(con, Schritt, sid, erledigt=HEUTE, zeit=spaet)
    assert _punkte(con) == []


def test_ablaufende_angebote(con):
    pid = _projekt(con, stand="geplant")
    _angebot(con, pid, firma="A", gueltig="2027-03-17", wofuer="Fliesen")
    b = _angebot(con, pid, firma="B", gueltig="2027-03-18", wofuer="fliesen")
    _angebot(con, pid, firma="C", gueltig="2027-03-09")
    d = _angebot(con, pid, firma="D", gueltig="2027-03-10", wofuer="Elektro")
    assert [p.titel for p in _punkte(con)] == ["Angebot läuft ab: D", "Angebot läuft ab: A"]
    projekte.annehmen(con, projekte.holen(con, Angebot, b))
    assert [p.titel for p in _punkte(con)] == ["Angebot läuft ab: D"]
    projekte.annehmen(con, projekte.holen(con, Angebot, d))
    assert _punkte(con) == []


def test_je_gewerk_wird_eines_angenommen(con):
    pid = _projekt(con)
    a = _angebot(con, pid, betrag="900", wofuer="Fliesen")
    b = _angebot(con, pid, betrag="800", wofuer="Fliesen")
    c = _angebot(con, pid, betrag="500", wofuer="Elektro")
    for nr in (a, c, b):
        projekte.annehmen(con, projekte.holen(con, Angebot, nr))
    alle = projekte.alle(con, Angebot)
    assert {x.id for x in alle if x.angenommen} == {b, c}
    # Wechselt ein angenommenes das Gewerk, bleibt es auch dort das einzige
    werte = {"firma": "Muster", "betrag": "500", "wofuer": "Fliesen"}
    projekte.angebot_speichern(con, pid, projekte.holen(con, Angebot, c), werte)
    alle = projekte.alle(con, Angebot)
    assert {x.id for x in alle if x.angenommen} == {c}
    [(name, liste)] = projekte.gewerke(alle)
    assert name == "Fliesen" and [x.id for x in liste] == [c, b, a]


def test_kosten(con):
    pid = _projekt(con, budget=2000_00)
    projekte.annehmen(con, projekte.holen(con, Angebot, _angebot(con, pid, betrag="1.500")))
    _angebot(con, pid, betrag="1.800")
    _rechnung(con, pid, betrag="1.234,50", bezahlt="2027-02-01")
    _rechnung(con, pid, betrag="1.000")
    _rechnung(con, _projekt(con), betrag="77")
    p = projekte.holen(con, Projekt, pid)
    k = projekte.kosten(p, projekte.alle(con, Angebot), projekte.alle(con, Rechnung))
    assert (k.beauftragt, k.ausgegeben, k.offen, k.rest) == (1500_00, 2234_50, 1000_00, -234_50)


def test_steuer_zaehlt_im_jahr_der_ueberweisung(con):
    pid, foerder = _projekt(con), _projekt(con, gefoerdert=True)
    _rechnung(con, pid, lohn="600", datum="2026-12-20", bezahlt="2027-01-04")
    _rechnung(con, pid, lohn="100", datum="2026-12-20", bezahlt="2026-12-30")
    _rechnung(con, pid, lohn="200", bezahlt="2027-02-01", ueberweisung="")
    _rechnung(con, foerder, lohn="300", bezahlt="2027-02-01")
    _rechnung(con, pid, lohn="400")
    _rechnung(con, pid, bezahlt="2027-02-01")
    s = projekte.steuer(con, 2027, HEUTE)
    assert (s.lohn, s.ermaessigung, s.frei) == (600_00, 120_00, 5400_00)
    assert [g for _, g in s.nicht] == ["nicht überwiesen", "Projekt ist öffentlich gefördert"]
    assert [r.lohn for r in s.offen] == [400_00]
    alt = projekte.steuer(con, 2026, HEUTE)
    assert alt.lohn == 100_00 and not alt.offen
    assert projekte.steuerjahre(con, HEUTE) == [2027, 2026]


def test_steuerjahre_erst_ab_der_regel(con):
    """Für 2005 steht kein Satz im Code, die Seite darf das Jahr nicht anbieten."""
    pid = _projekt(con)
    _rechnung(con, pid, lohn="100", datum="2005-02-01", bezahlt="2005-02-01")
    assert projekte.steuerjahre(con, HEUTE) == [2027]


def test_steuer_hoechstbetrag(con):
    _rechnung(con, _projekt(con), betrag="9000", lohn="7000", bezahlt="2027-02-01")
    s = projekte.steuer(con, 2027, HEUTE)
    assert (s.ermaessigung, s.frei) == (1200_00, 0)


@pytest.mark.parametrize(("jahre", "bis"), [("5", date(2029, 2, 28)), ("0", None)])
def test_gewaehrleistung_ab_abschluss(con, jahre, bis):
    pid = _projekt(con)
    w = {"abschluss": "2024-02-29", "jahre": jahre, "verbaut": "Farbton Salbei"}
    projekte.abschliessen(con, projekte.holen(con, Projekt, pid), w, HEUTE)
    p = projekte.holen(con, Projekt, pid)
    assert (p.stand, p.gewaehr, p.verbaut) == ("fertig", bis, "Farbton Salbei")


@pytest.mark.parametrize(
    ("tag", "da"),
    [
        (date(2027, 6, 9), False),
        (date(2027, 6, 10), True),
        (date(2027, 9, 10), True),
        (date(2027, 9, 11), False),
    ],
)
def test_erinnerung_drei_monate_vorher(con, tag, da):
    pid = _projekt(con, stand="fertig", abschluss="2022-09-10", gewaehr="2027-09-10")
    assert bool(_punkte(con, tag)) == da
    projekte.speichern(con, Projekt, pid, gewaehr_gesehen=True)
    assert _punkte(con, tag) == []


def test_suche_ohne_betraege(con):
    pid = _projekt(con, verbaut="Fugenfarbe Silbergrau")
    _projekt(con, name="Zaun")
    _angebot(con, pid, firma="Fliesen Beispiel", betrag="4321")
    _rechnung(con, pid, firma="Baumarkt", notiz="Kleber")
    finden = suche.QUELLEN["projekte"]
    texte = {b: finden(con, b) for b in ("silbergrau", "fliesen", "KLEBER", "bad", "4321")}
    assert [t.text for t in texte["silbergrau"]] == ["Projekt, läuft"]
    assert [t.text for t in texte["fliesen"]] == ["Angebot von Fliesen Beispiel"]
    assert [t.text for t in texte["KLEBER"]] == ["Rechnung von Baumarkt"]
    assert [t.ziel for t in texte["bad"]] == [f"/projekte/{pid}"]
    assert texte["4321"] == []


def test_punkte_ohne_betraege(con):
    pid = _projekt(con)
    _angebot(con, pid, betrag="4321", gueltig="2027-03-10")
    assert "4321" not in repr(_punkte(con)) and "4.321" not in repr(_punkte(con))


# --- Seiten ------------------------------------------------------------------------------------


def test_ausgeschaltet(c):
    for pfad in ("/projekte", "/projekte/1", "/projekte/steuer"):
        assert c.get(pfad).status_code == 404
    assert c.post("/projekte", data={"name": "Zaun"}).status_code == 404


def test_nur_angemeldet(leer):
    assert leer.get("/projekte").status_code == 303


def test_idee_braucht_nur_einen_namen(an):
    assert "Was habt ihr vor?" in an.get("/projekte").text
    r = an.post("/projekte", data={"name": "  Neuer   Zaun "})
    assert r.status_code == 303 and r.headers["location"] == "/projekte"
    [p] = _alle(an, Projekt)
    assert (p.name, p.stand) == ("Neuer Zaun", "idee")
    assert "Idee gemerkt" in (seite := an.get("/projekte").text) and "Neuer Zaun" in seite
    r = an.post("/projekte", data={"name": "x" * 81})
    assert r.status_code == 422 and "x" * 81 in r.text


@pytest.mark.parametrize("vorlage", projekte.VORLAGEN)
def test_vorlage(an, vorlage):
    r = an.post("/projekte", data={"vorlage": vorlage})
    assert r.headers["location"] == "/projekte/1"
    anzahl = len(projekte.VORLAGEN[vorlage][1])
    assert len(_alle(an, Schritt)) == anzahl
    an.post("/projekte/1/vorlage", data={"vorlage": vorlage})  # zweimal getippt
    assert len(_alle(an, Schritt)) == anzahl
    assert an.get("/projekte/1").status_code == 200
    assert an.post("/projekte", data={"vorlage": "quatsch"}).status_code == 422
    assert an.post("/projekte/1/vorlage", data={"vorlage": "quatsch"}).status_code == 422


def test_stand_bis_fertig_und_zurueck(an):
    an.post("/projekte", data={"name": "Zaun"})
    for stand in ("geplant", "laeuft"):
        assert an.post("/projekte/1/stand", data={"stand": stand}).status_code == 303
    assert an.post("/projekte/1/stand", data={"stand": "fertig"}).status_code == 422
    assert 'value="0" selected' in an.get("/projekte/1/fertig").text  # keine Firma beteiligt
    an.post("/projekte/1/angebote/neu", data={"firma": "Zaunbau", "betrag": "900"})
    an.post("/projekte/angebote/1/annehmen")
    assert 'value="5" selected' in an.get("/projekte/1/fertig").text
    morgen = (heute() + timedelta(days=1)).isoformat()
    for falsch in ({"abschluss": morgen, "jahre": "5"}, {"abschluss": "2026-01-01"}):
        r = an.post("/projekte/1/fertig", data={**falsch, "verbaut": "Lärche"})
        assert r.status_code == 422 and "Lärche" in r.text
    r = an.post("/projekte/1/fertig", data={"abschluss": heute().isoformat(), "jahre": "5"})
    assert r.status_code == 303 and _alle(an, Projekt)[0].stand == "fertig"
    assert "Gewährleistung bis" in an.get("/projekte").text
    werte = {"name": "Zaun", "abschluss": "2026-01-10", "gewaehr": "2026-01-09"}
    assert "endet vor" in an.post("/projekte/1/bearbeiten", data=werte).text
    an.post("/projekte/1/bearbeiten", data={**werte, "gewaehr": "2030-01-10"})
    assert _alle(an, Projekt)[0].gewaehr == date(2030, 1, 10)
    an.post("/projekte/1/gewaehrleistung")
    assert "Wieder erinnern" in an.get("/projekte/1").text
    an.post("/projekte/1/gewaehrleistung", data={"wieder": "1"})
    assert "Wieder erinnern" not in an.get("/projekte/1").text
    an.post("/projekte/1/stand", data={"stand": "laeuft"})
    assert _alle(an, Projekt)[0].stand == "laeuft"


def test_projekt_aendern(an):
    an.post("/projekte", data={"name": "Zaun"})
    werte = {"name": "Zaun", "stand": "geplant", "wunsch": "Frühjahr", "budget": "1.500"}
    assert an.post("/projekte/1/bearbeiten", data=werte).status_code == 303
    [p] = _alle(an, Projekt)
    assert (p.stand, p.wunsch, p.budget) == ("geplant", "Frühjahr", 1500_00)
    assert 'value="1500,00"' in an.get("/projekte/1/bearbeiten").text
    for falsch in ({"budget": "viel"}, {"stand": "fertig"}, {"name": ""}, {"notiz": "x" * 2001}):
        r = an.post("/projekte/1/bearbeiten", data={**werte, "wunsch": "Herbst", **falsch})
        assert r.status_code == 422 and 'role="alert"' in r.text and "Herbst" in r.text


def test_schritte(an):
    an.post("/projekte", data={"name": "Zaun"})
    for name in ("Messen", "Kaufen", "Bauen"):
        assert an.post("/projekte/1/schritte", data={"name": name}).status_code == 303
    an.post("/projekte/schritte/3/hoch")
    an.post("/projekte/schritte/1/hoch")
    an.post("/projekte/schritte/2/runter")
    assert [s.name for s in _alle(an, Schritt)] == ["Messen", "Bauen", "Kaufen"]
    r = an.post("/projekte/1/schritte", data={"name": "Ölen", "faellig": "bald"})
    assert r.status_code == 422 and 'value="Ölen"' in r.text
    r = an.post("/projekte/schritte/2", data={"name": "", "faellig": "2027-01-01"})
    assert r.status_code == 422 and "<details open>" in r.text
    an.post("/projekte/schritte/2", data={"name": "Holz kaufen", "faellig": "2027-01-01"})
    assert _alle(an, Schritt)[2].name == "Holz kaufen"
    # auf der Startseite nur ein Zeichen, auf der Projektseite die neue Liste
    r = an.post("/projekte/schritte/2/erledigt", headers=HTMX)
    assert (r.status_code, r.headers["hx-trigger"]) == (204, "anstehend")
    r = an.post("/projekte/schritte/2/offen", headers={**HTMX, "hx-target": "schritte"})
    assert r.headers["location"] == "/projekte/1"
    assert not _alle(an, Schritt)[2].erledigt
    an.post("/projekte/schritte/2/entfernen")
    assert len(_alle(an, Schritt)) == 2
    assert an.post("/projekte/schritte/2/erledigt").status_code == 404
    assert an.post("/projekte/schritte/1/quatsch").status_code == 404


def test_angebote(an):
    an.post("/projekte", data={"name": "Zaun"})
    werte = {"firma": "Zaunbau", "betrag": "1.200,50", "gueltig": "2027-05-01"}
    for falsch in (
        {"firma": ""},
        {"betrag": "0"},
        {"gueltig": "x"},
        {"link": "javascript:alert(1)"},
        {"link": "//fremd.example"},
    ):
        r = an.post("/projekte/1/angebote/neu", data={**werte, "notiz": "mit Tor", **falsch})
        assert r.status_code == 422 and "mit Tor" in r.text, falsch
    an.post("/projekte/1/angebote/neu", data={**werte, "link": "/dokumente/7"})
    an.post("/projekte/1/angebote/neu", data={"firma": "Holzwurm", "betrag": "1000"})
    seite = an.get("/projekte/1").text
    assert 'href="/dokumente/7"' in seite and "201\u00a0€ mehr" in seite
    assert 'value="1200,50"' in an.get("/projekte/angebote/1").text
    an.post("/projekte/angebote/1/annehmen")
    assert "Zuschlag erteilt" in an.get("/projekte/1").text
    an.post("/projekte/angebote/1/zuruecknehmen")
    assert not any(a.angenommen for a in _alle(an, Angebot))
    an.post("/projekte/angebote/1/entfernen")
    assert [a.firma for a in _alle(an, Angebot)] == ["Holzwurm"]
    for pfad in ("/projekte/1/angebote/neu", "/projekte/angebote/2"):
        assert an.get(pfad).status_code == 200
    for pfad in ("/projekte/1/quatsch/neu", "/projekte/quatsch/1", "/projekte/9/angebote/neu"):
        assert an.get(pfad).status_code == 404


def test_rechnungen_und_steuer(an):
    an.post("/projekte", data={"name": "Zaun"})
    an.post("/projekte/1/angebote/neu", data={"firma": "Zaunbau", "betrag": "900"})
    an.post("/projekte/angebote/1/annehmen")
    assert 'value="Zaunbau"' in an.get("/projekte/1/rechnungen/neu").text
    werte = {"firma": "Zaunbau", "datum": heute().isoformat(), "betrag": "900", "lohn": "500"}
    morgen = (heute() + timedelta(days=1)).isoformat()
    for falsch in ({"lohn": "901"}, {"bezahlt": morgen}, {"datum": ""}, {"betrag": "-5"}):
        r = an.post("/projekte/1/rechnungen/neu", data={**werte, "notiz": "Rest", **falsch})
        assert r.status_code == 422 and "Rest" in r.text, falsch
    an.post("/projekte/1/rechnungen/neu", data={**werte, "ueberweisung": "1"})
    assert "Noch nicht bezahlt" in an.get("/projekte/steuer").text
    an.post("/projekte/rechnungen/1/bezahlt")
    assert _alle(an, Rechnung)[0].bezahlt == heute()
    seite = an.get("/projekte/steuer").text
    assert "100,00\u00a0€" in seite and "keine Steuerberatung" in seite
    assert an.get("/projekte/steuer?jahr=1999").status_code == 404
    assert an.get("/projekte/rechnungen/1").status_code == 200
    an.post("/projekte/rechnungen/1/entfernen")
    assert _alle(an, Rechnung) == []
    assert an.post("/projekte/rechnungen/1/bezahlt").status_code == 404


def test_loeschen_nimmt_alles_mit(an):
    an.post("/projekte", data={"vorlage": "zimmer"})
    an.post("/projekte/1/angebote/neu", data={"firma": "Maler", "betrag": "900"})
    assert an.post("/projekte/1/entfernen").status_code == 303
    assert not any(_alle(an, art) for art in (Projekt, Schritt, Angebot, Rechnung))
    assert an.get("/projekte/1").status_code == 404
