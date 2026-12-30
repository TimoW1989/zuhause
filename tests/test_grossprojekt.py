"""Große Projekte: Vergleich, Zuschlag, Nachträge, Skonto, Einbehalt, Unterlagen, Tagebuch.

Beträge stehen in Cent. Alle Beispiele sind erfunden. `_gleich` prüft nach jedem Schritt, dass
Projekt, Investitionsplan, Finanzen und Steuer dieselben Zahlen zeigen.
"""

from datetime import date, timedelta

import pytest

from app import anstehend, dokumente, suche, tagebuch, unterlagen
from app import db as modul
from app import investition as inv
from app import projekte as pr
from app import zahlungsbedingungen as zb
from app.db import MIGRATIONEN, Datenbank
from app.einstellungen import EingabeFehler
from app.geld import euro_rund, plus_monate
from app.projekte import Angebot, Nachtrag, Projekt, Rechnung, Schritt, Unterlage
from app.tagebuch import Eintrag
from app.web import heute
from tests.attrappe_paperless import AUFTRAG, PAPERLESS
from tests.attrappen import TOKEN
from tests.test_bilder import ORT
from tests.test_sammlung import _foto


@pytest.fixture
def an(c):
    c.post("/einstellungen/bereiche", data={"bereich": ["projekte", "finanzen", "dokumente"]})
    return c


@pytest.fixture
def con(an):
    with an.app.state.db.schreiben() as con:
        yield con


@pytest.fixture
def post(an, attrappen):
    daten = {"adresse": PAPERLESS, "schluessel": TOKEN}
    assert an.post("/einstellungen/verbindungen/paperless", data=daten).status_code == 303
    attrappen.aufrufe.clear()
    return an


def _projekt(con, stand="laeuft", **w):
    pid = pr.anlegen(con, w.pop("name", "Heizung"))
    return pr.speichern(con, Projekt, pid, stand=stand, **w)


def _angebot(con, pid, firma="Wärme AG", betrag="1000", ja=False, **w):
    nr = pr.angebot_speichern(con, pid, None, {"firma": firma, "betrag": betrag, **w})
    if ja:
        pr.annehmen(con, pr.holen(con, Angebot, nr))
    return nr


def _rechnung(con, pid, betrag="100", firma="Wärme AG", nr=None, **w):
    r = pr.holen(con, Rechnung, nr) if nr else None
    werte = {"firma": firma, "betrag": betrag, "datum": heute().isoformat(), **w}
    return pr.rechnung_speichern(con, pid, r, werte, heute())


def _kosten(con, pid):
    return pr.kosten_von(con, pr.holen(con, Projekt, pid))


def _in(tage):
    return (heute() + timedelta(days=tage)).isoformat()


# --- Datenumstellung -----------------------------------------------------------------------------


def _zeilen(con, tabelle):
    return [dict(z) for z in con.execute(f"SELECT * FROM projekte_{tabelle}")]  # noqa: S608


def test_migration_laesst_alles_gelten(tmp_path, monkeypatch):
    """Ein gefüllter Bestand von Stand 13: Nichts geht verloren, eindeutige Firmen und Links
    werden zugeordnet, alles andere bleibt offen."""
    d = Datenbank(tmp_path / "alt.sqlite3")
    monkeypatch.setattr(modul, "MIGRATIONEN", MIGRATIONEN[:13])
    d.migrieren()
    tabellen = ("projekt", "schritt", "angebot", "rechnung")
    with d.schreiben() as con:
        for name, stand in (("Bad", "laeuft"), ("Dach", "fertig")):
            con.execute(
                "INSERT INTO projekte_projekt (name, stand, budget, abschluss)"
                " VALUES (?, ?, 900000, ?)",
                (name, stand, "2025-01-01" if stand == "fertig" else None),
            )
        con.execute("INSERT INTO projekte_schritt (projekt_id, nr, name) VALUES (1, 1, 'A')")
        for pid, firma, wofuer, ja, link in (
            (1, "Rohr GmbH", "Sanitär", 1, "/dokumente/7"),
            (1, "Doppelt", "Fliesen", 1, ""),
            (1, "Doppelt", "Elektro", 1, "https://beispiel.example/dokumente/9"),
            (1, "Nein AG", "Sanitär", 0, "/dokumente/8/bild"),
            (2, "Dach AG", "", 1, ""),
        ):
            con.execute(
                "INSERT INTO projekte_angebot (projekt_id, firma, wofuer, betrag, gueltig, link,"
                " notiz, angenommen) VALUES (?, ?, ?, 100000, NULL, ?, 'n', ?)",
                (pid, firma, wofuer, link, ja),
            )
        for pid, firma, link, geplant in (
            (1, "rohr gmbh", "/dokumente/7", 0),
            (1, "Doppelt", "/dokumente/9", 0),
            (1, "Nein AG", "", 0),
            (1, "Rohr GmbH", "", 1),
            (2, "Dach AG", "/dokumente/99999999999", 0),
        ):
            con.execute(
                "INSERT INTO projekte_rechnung (projekt_id, firma, datum, betrag, lohn,"
                " ueberweisung, link, notiz, geplant) VALUES (?, ?, '2026-01-02', 40000, 100, 1,"
                " ?, '', ?)",
                (pid, firma, link, geplant),
            )
        con.execute(
            "INSERT INTO dokumente_dokument (id, titel, absender, datum, bereich, thema, art)"
            " VALUES (7, 'Angebot Bad', 'Rohr', '2026-01-01', 'haus', '', '')"
        )
        alt = {t: _zeilen(con, t) for t in tabellen}
    monkeypatch.setattr(modul, "MIGRATIONEN", MIGRATIONEN[:14])
    d.migrieren()
    with d.lesen() as con:
        for t in tabellen:
            neu = _zeilen(con, t)
            assert [{k: z[k] for k in a} for a, z in zip(alt[t], neu, strict=True)] == alt[t]
        zuordnung = con.execute("SELECT angebot_id, zusatz FROM projekte_rechnung ORDER BY id")
        assert [tuple(z) for z in zuordnung] == [(1, 0), (None, 0), (None, 0), (1, 0), (5, 0)]
        akten = con.execute("SELECT projekt_id, nr, art, titel FROM projekte_unterlage ORDER BY nr")
        assert [tuple(z) for z in akten] == [
            (1, 7, "rechnung", "Angebot Bad"),
            (1, 9, "rechnung", "Dokument 9"),
        ]
    monkeypatch.setattr(modul, "MIGRATIONEN", MIGRATIONEN)
    d.migrieren()
    with d.lesen() as con:
        k = _kosten(con, 1)
        # 3.000 beauftragt, 1.200 berechnet und 400 geplant gehen davon ab, nichts kommt dazu
        assert (k.beauftragt, k.ausgegeben, k.geplant, k.sicher) == (
            3000_00,
            1200_00,
            400_00,
            3000_00,
        )
        assert _kosten(con, 2).sicher == 400_00
        assert not con.execute("PRAGMA foreign_key_check").fetchall()


# --- Zahlungsbedingungen -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "erwartet"),
    [
        ("30/40/30", [(30_000, "Anzahlung"), (40_000, "Abschlag"), (30_000, "Schlussrechnung")]),
        ("30 % / 70 %", [(30_000, "Anzahlung"), (70_000, "Schlussrechnung")]),
        (
            "30 % Anzahlung, 40 % bei Lieferung und 30 % nach Abnahme",
            [
                (30_000, "Anzahlung"),
                (40_000, "Abschlag bei Lieferung"),
                (30_000, "Schlussrechnung nach Abnahme"),
            ],
        ),
        (
            "33,3/33,3/33,4",
            [(33_300, "Anzahlung"), (33_300, "Abschlag"), (33_400, "Schlussrechnung")],
        ),
        ("100 % nach Abnahme, 2 % Skonto in 10 Tagen", [(100_000, "Gesamtrechnung nach Abnahme")]),
        ("30/40/40", []),
        ("zahlbar bis 30/12/2026", []),
        ("14 Tage netto", []),
        ("", []),
    ],
)
def test_raten_aus_bedingungen(text, erwartet):
    assert zb.raten(text) == erwartet


def test_raten_mit_rest():
    text = "30 % bei Auftrag, 40 % bei Lieferung, Rest nach Abnahme"
    raten = [
        (30_000, "Anzahlung bei Auftrag"),
        (40_000, "Abschlag bei Lieferung"),
        (30_000, "Schlussrechnung nach Abnahme"),
    ]
    assert zb.raten(text) == raten
    assert zb.raten(f"{text}, 2 % Skonto in 10 Tagen") == raten
    assert zb.raten("50 % Anzahlung und Restzahlung bei Lieferung")[1][0] == 50_000


@pytest.mark.parametrize(
    "text",
    [
        "30 % bei Auftrag, Rest nach Abnahme, zzgl. 19 % Mehrwertsteuer",
        "30 % bei Auftrag, Rest nach Einbau, Rest nach Abnahme",
        "Rest nach Abnahme",
        "30 % Rabatt, Rest nach Abnahme",
    ],
)
def test_rest_wird_nicht_geraten(text):
    assert zb.raten(text) == []


@pytest.mark.parametrize(
    ("text", "erwartet"),
    [
        ("2 % Skonto innerhalb von 10 Tagen, sonst 30 Tage netto", (2000, 10)),
        ("30/40/30, 2,5% Skonto bei Zahlung in 8 Tagen", (2500, 8)),
        ("30 Tage netto ohne Skonto", None),
        ("90 % Skonto in 10 Tagen", None),
    ],
)
def test_skonto_aus_bedingungen(text, erwartet):
    assert zb.skonto(text) == erwartet


# --- Vergleich und Zuschlag ----------------------------------------------------------------------


def test_vergleich_mit_aufschlag(con):
    pid = _projekt(con, "geplant")
    a, b = _angebot(con, pid, "A", "1000"), _angebot(con, pid, "B", "1100", lohn="0")
    pr.merkmal_anlegen(con, pid, "", "Demontage enthalten?")
    pr.merkmal_anlegen(con, pid, "", "demontage enthalten?")  # zweimal getippt
    [m] = pr.alle(con, pr.Merkmal, pid)
    werte = {f"stand-{m.id}": "nein", f"aufschlag-{m.id}": "250"}
    pr.angebot_speichern(
        con, pid, pr.holen(con, Angebot, a), {"firma": "A", "betrag": "1000", **werte}
    )

    def lage():
        [(_, _, spalten)] = pr.vergleich(
            pr.alle(con, Angebot), pr.alle(con, pr.Merkmal), pr.wertungen(con)
        )
        return spalten

    assert [(x.a.id, x.summe) for x in lage()] == [(b, 1100_00), (a, 1250_00)]
    assert lage()[0].fehlt == ["Gültigkeit", "Termin", "Zahlungsbedingungen", m.name]
    assert "Lohnanteil" in lage()[1].fehlt and m.name not in lage()[1].fehlt
    # Mit „ja“ entfällt der Aufschlag, auch wenn er noch im Feld steht
    werte[f"stand-{m.id}"] = "ja"
    pr.angebot_speichern(
        con, pid, pr.holen(con, Angebot, a), {"firma": "A", "betrag": "1000", **werte}
    )
    assert lage()[0].summe == 1000_00
    for falsch in ({f"stand-{m.id}": "x"}, {"lohn": "2000"}, {"beginn": "bald"}):
        with pytest.raises(EingabeFehler):
            pr.angebot_speichern(
                con, pid, pr.holen(con, Angebot, a), {"firma": "A", "betrag": "1000", **falsch}
            )


def test_punkte_ziehen_mit_dem_gewerk_um(con):
    pid = _projekt(con, "geplant")
    a = _angebot(con, pid, "A", wofuer="Bad")
    pr.merkmal_anlegen(con, pid, "bad", "Anfahrt")
    werte = {"firma": "A", "betrag": "1000", "wofuer": "Sanitär"}
    pr.angebot_speichern(con, pid, pr.holen(con, Angebot, a), werte)
    assert [m.gewerk for m in pr.alle(con, pr.Merkmal)] == ["Sanitär"]
    pr.angebot_entfernen(con, pr.holen(con, Angebot, a))
    assert not pr.alle(con, pr.Merkmal)
    with pytest.raises(EingabeFehler):
        pr.merkmal_anlegen(con, pid, "Sanitär", "X")


def test_zuschlag_zuruecknehmen_laesst_geplantes_ruhen(con):
    """Rückgängig heißt: Alles rechnet wieder wie vorher, und erneut erteilt gilt der alte Plan."""
    pid = _projekt(con, "geplant", kosten_von=900_00, kosten_bis=1500_00)
    a = _angebot(con, pid, ja=True)
    assert pr.zahlungsplan(con, pr.holen(con, Projekt, pid), heute()) == 3
    [v] = inv.vorhaben(con)
    assert v.gesamt == (1000_00, 1000_00) and _kosten(con, pid).geplant == 1000_00
    pr.speichern(con, Angebot, a, angenommen=False)
    [v] = inv.vorhaben(con)
    assert v.gesamt == (900_00, 1500_00) and _kosten(con, pid).sicher == 0
    assert all(r.ruht for r in pr.alle(con, Rechnung))
    pr.annehmen(con, pr.holen(con, Angebot, a))
    assert _kosten(con, pid).geplant == 1000_00
    pr.angebot_entfernen(con, pr.holen(con, Angebot, a))
    assert not pr.alle(con, Rechnung)


def test_rechnung_bleibt_beim_angebot_ohne_zuschlag(an):
    """Wechselt der Zuschlag, darf Speichern die alte Rechnung nicht vom neuen Auftrag abziehen."""
    with an.app.state.db.schreiben() as con:
        pid = _projekt(con)
        _angebot(con, pid, "Alt AG", ja=True)
        nr = _rechnung(con, pid, "100", "Alt AG")
        _angebot(con, pid, "Neu AG", ja=True)
        assert _kosten(con, pid).sicher == 1100_00
    assert 'value="a1" selected' in an.get(f"/projekte/rechnungen/{nr}").text
    with an.app.state.db.schreiben() as con:
        _rechnung(con, pid, "100", "Alt AG", nr, zu="a1")
        assert _kosten(con, pid).sicher == 1100_00


# --- Zahlungsplan --------------------------------------------------------------------------------


def test_raten_auf_den_cent(con):
    pid = _projekt(con)
    _angebot(con, pid, betrag="1000,01", ja=True, bedingungen="33,333/33,333/33,334")
    pr.zahlungsplan(con, pr.holen(con, Projekt, pid), heute())
    assert [r.betrag for r in pr.alle(con, Rechnung)] == [333_33, 333_33, 333_35]


def test_rechnung_ersetzt_geplantes_und_rest_bleibt_sichtbar(con):
    pid = _projekt(con)
    a = _angebot(con, pid, ja=True)
    pr.zahlungsplan(con, pr.holen(con, Projekt, pid), heute())
    erste = pr.alle(con, Rechnung)[0]
    _rechnung(con, pid, "290", nr=erste.id)  # statt 300
    k = _kosten(con, pid)
    assert (k.ausgegeben, k.geplant, k.unverplant, k.sicher) == (290_00, 700_00, 10_00, 1000_00)
    # Der Rest lässt sich einplanen, ohne das Vorhandene zu verdoppeln
    assert pr.zahlungsplan(con, pr.holen(con, Projekt, pid), heute()) == 1
    assert _kosten(con, pid).sicher == 1000_00 and _kosten(con, pid).unverplant == 0
    assert {r.angebot_id for r in pr.alle(con, Rechnung)} == {a}


def test_nicht_zugeordnetes_zaehlt_nicht_doppelt(con):
    pid = _projekt(con)
    _angebot(con, pid, ja=True)
    nr = _rechnung(con, pid, "400", "Andere Schreibweise")
    k = _kosten(con, pid)
    assert k.sicher == 1000_00 and k.unverplant == 600_00
    with pytest.raises(EingabeFehler, match="Gehört zu"):
        _rechnung(con, pid, "50", "Baumarkt", zu="")
    _rechnung(con, pid, "400", "Andere Schreibweise", nr, zu="0")
    assert _kosten(con, pid).sicher == 1400_00
    _rechnung(con, pid, "400", "Andere Schreibweise", nr, zu="a1")
    assert _kosten(con, pid).sicher == 1000_00


def test_schlussrechnung_schliesst_den_auftrag(con):
    pid = _projekt(con)
    _angebot(con, pid, ja=True)
    _rechnung(con, pid, "900", schluss="1")
    assert _kosten(con, pid).sicher == 900_00
    [v] = inv.vorhaben(con)
    assert v.gesamt == (900_00, 900_00)


def test_mehr_berechnet_als_beauftragt(con):
    pid = _projekt(con)
    _angebot(con, pid, ja=True)
    _rechnung(con, pid, "1200")
    k = _kosten(con, pid)
    assert k.sicher == 1200_00 and k.auftraege[0].darueber == 200_00


def test_zahlung_nach_baufortschritt(con):
    pid = _projekt(con)
    _angebot(con, pid, ja=True)
    sid = pr.schritt_speichern(con, pid, None, {"name": "Lieferung", "faellig": _in(3)})
    s = next(s for s in pr.alle(con, Schritt, pid) if s.name == "Lieferung")
    assert sid is None or sid == s.id
    raten = pr.raten_lesen(con, pid, {"prozent-1": "100", "was-1": "Alles", "schritt-1": str(s.id)})
    pr.zahlungsplan(con, pr.holen(con, Projekt, pid), heute(), 1, raten)
    [r] = pr.alle(con, Rechnung)
    assert r.faellig is None and r.termin == heute() + timedelta(days=3)
    [v] = inv.vorhaben(con)
    assert [tag for _, tag, _ in v.offene(heute())] == [r.termin]
    pr.speichern(con, Schritt, s.id, erledigt=heute())
    titel = [p.titel for p in anstehend.QUELLEN["projekte"](con, heute())]
    assert "Rechnung erwartet: Alles" in titel


def test_raten_mit_fehlern(con):
    pid = _projekt(con)
    for falsch in (
        {"prozent-1": "50", "was-1": "A"},
        {"prozent-1": "100"},
        {"was-1": "A"},
        {"prozent-1": "101", "was-1": "A"},
        {"prozent-1": "100", "was-1": "A", "schritt-1": "99"},
        {},
    ):
        with pytest.raises(EingabeFehler):
            pr.raten_lesen(con, pid, falsch)


# --- Skonto und Einbehalt ------------------------------------------------------------------------


def test_skonto_ziehen_und_zuruecknehmen(con):
    pid = _projekt(con)
    _angebot(con, pid, betrag="333,33", ja=True)
    nr = _rechnung(con, pid, "333,33", lohn="111,11", skonto="3", skonto_bis=_in(2))
    r = pr.holen(con, Rechnung, nr)
    assert r.skonto_betrag == 10_00 and r.skonto_geht(heute())
    assert not r.skonto_geht(heute() + timedelta(days=3))
    [punkt] = anstehend.QUELLEN["projekte"](con, heute())
    assert punkt.titel.startswith("Skonto nutzen") and "€" not in f"{punkt.titel}{punkt.text}"
    pr.bezahlen(con, r, heute(), mit_skonto=True)
    r = pr.holen(con, Rechnung, nr)
    assert (r.betrag, r.abzug, r.lohn, r.abzug_lohn) == (323_33, 10_00, 107_78, 3_33)
    k = _kosten(con, pid)
    # Der Auftrag ist mit dem vollen Betrag abgerechnet, bezahlt ist weniger
    assert (k.sicher, k.unverplant, k.skonto, k.berechnet) == (323_33, 0, 10_00, 333_33)
    # Zurück auf unbezahlt: genau die alten Beträge
    _rechnung(con, pid, "333,33", nr=nr, lohn="111,11", skonto="3", skonto_bis=_in(2))
    r = pr.holen(con, Rechnung, nr)
    assert (r.betrag, r.abzug, r.lohn, r.bezahlt) == (333_33, 0, 111_11, None)
    for falsch in (
        {"skonto": "3"},
        {"skonto": "30", "skonto_bis": _in(2)},
        {"skonto": "3", "skonto_bis": _in(-2)},
        {"skonto": "3", "skonto_bis": _in(2), "skonto_gezogen": "1"},
    ):
        with pytest.raises(EingabeFehler):
            _rechnung(con, pid, "333,33", nr=nr, **falsch)


def test_einbehalt_ist_ein_eigener_termin(con):
    pid = _projekt(con)
    _angebot(con, pid, ja=True)
    spaeter = plus_monate(heute(), 12)
    w = {"lohn": "500", "bezahlt": _in(0), "ueberweisung": "1", "schluss": "1"}
    w |= {"einbehalt": "50", "einbehalt_bis": spaeter.isoformat()}
    nr = _rechnung(con, pid, "1000", **w)
    teil = pr.einbehalt_zu(con, pr.holen(con, Rechnung, nr))
    assert (teil.betrag, teil.lohn, teil.faellig, teil.angebot_id) == (50_00, 25_00, spaeter, 1)
    k = _kosten(con, pid)
    assert (k.sicher, k.bezahlt, k.offen) == (1000_00, 950_00, 50_00)
    [v] = inv.vorhaben(con)
    assert v.noch(heute()) == (50_00, 50_00) and v.offene(heute())[0][1] == spaeter
    # Der Lohn zählt erst im Jahr, in dem das Geld fließt
    assert pr.steuer(con, heute().year, heute()).lohn == 475_00
    _rechnung(con, pid, "1000", nr=nr, **w)  # noch einmal gespeichert, kein zweiter Einbehalt
    assert len(pr.alle(con, Rechnung)) == 2 and _kosten(con, pid).sicher == 1000_00
    with pytest.raises(EingabeFehler):
        _rechnung(con, pid, "1000", nr=nr, **(w | {"einbehalt": "1000"}))
    _rechnung(con, pid, "1000", nr=nr, **(w | {"einbehalt": ""}))
    [r] = pr.alle(con, Rechnung)
    assert (r.betrag, r.lohn) == (1000_00, 500_00)


# --- Nachträge und Abnahme -----------------------------------------------------------------------


def test_nur_freigegebenes_zaehlt_sicher(con):
    pid = _projekt(con, budget=1100_00)
    a = _angebot(con, pid)
    pr.merkmal_anlegen(con, pid, "", "Demontage")
    [m] = pr.alle(con, pr.Merkmal)
    werte = {"firma": "Wärme AG", "betrag": "1000", f"stand-{m.id}": "nein"}
    werte[f"aufschlag-{m.id}"] = "200"
    pr.angebot_speichern(con, pid, pr.holen(con, Angebot, a), werte)
    pr.annehmen(con, pr.holen(con, Angebot, a))

    def paar():
        k = _kosten(con, pid)
        [v] = inv.vorhaben(con)
        assert v.gesamt == (k.sicher, k.sicher + k.risiko)
        return k.beauftragt, k.risiko

    assert paar() == (1000_00, 200_00)
    n = {"angebot": str(a), "was": "Alte Anlage abbauen", "betrag": "240", "merkmal": str(m.id)}
    nr = pr.nachtrag_speichern(con, pid, None, n, heute())
    assert paar() == (1000_00, 240_00)  # ersetzt den geschätzten Aufschlag
    pr.speichern(con, Nachtrag, nr, stand="freigegeben")
    assert paar() == (1240_00, 0)
    pr.speichern(con, Nachtrag, nr, stand="abgelehnt")
    assert paar() == (1000_00, 200_00)  # die Leistung fehlt weiter
    weniger = {"angebot": str(a), "was": "Entfällt", "betrag": "-100", "stand": "freigegeben"}
    pr.nachtrag_speichern(con, pid, None, weniger, heute())
    assert paar() == (900_00, 200_00)
    for falsch in (
        {"angebot": "77"},
        {"stand": "x"},
        {"was": ""},
        {"betrag": "0"},
        {"merkmal": "9"},
    ):
        with pytest.raises(EingabeFehler):
            pr.nachtrag_speichern(con, pid, None, n | falsch, heute())


def test_abnahme_und_gewaehrleistung(con):
    pid = _projekt(con)
    a = _angebot(con, pid, ja=True)

    def titel(tag):
        return [p.titel for p in anstehend.QUELLEN["projekte"](con, tag)]

    pr.abnahme_speichern(con, pr.holen(con, Angebot, a), {"abnahme": _in(5)})
    assert titel(heute()) == ["Abnahme: Wärme AG"]
    pr.abnahme_speichern(con, pr.holen(con, Angebot, a), {"abnahme": _in(-1), "jahre": "5"})
    bis = pr.holen(con, Angebot, a).gewaehr
    assert bis == plus_monate(heute() - timedelta(days=1), 60) and not titel(heute())
    assert titel(plus_monate(bis, -2)) == ["Auf Mängel prüfen: Wärme AG"]
    # Ein eigenes Datum geht vor, und mit einem neuen Datum erinnert es wieder
    pr.speichern(con, Angebot, a, gewaehr_gesehen=True)
    eigenes = {"abnahme": _in(-1), "jahre": "2", "gewaehr": _in(500)}
    pr.abnahme_speichern(con, pr.holen(con, Angebot, a), eigenes)
    neu = pr.holen(con, Angebot, a)
    assert neu.gewaehr.isoformat() == _in(500) and not neu.gewaehr_gesehen
    for falsch in ({"jahre": "5"}, {"abnahme": _in(1), "gewaehr": _in(0)}, {"jahre": "99"}):
        with pytest.raises(EingabeFehler):
            pr.abnahme_speichern(con, neu, falsch)


# --- Eine neue Heizung, von Anfang bis Ende ------------------------------------------------------


def _gleich(c, sicher, bezahlt, risiko=0, lohn=0):
    """Projektseite, Investitionsplan, Finanzen und Steuer nennen dieselben Zahlen."""
    with c.app.state.db.lesen() as con:
        p = pr.holen(con, Projekt, 1)
        k, v = _kosten(con, 1), next(v for v in inv.vorhaben(con) if v.id == 1)
        assert (k.sicher, k.bezahlt, k.risiko) == (sicher, bezahlt, risiko)
        assert v.gesamt == (sicher, sicher + risiko) and v.bezahlt == bezahlt
        assert v.noch(heute()) == (sicher - bezahlt, sicher - bezahlt + risiko)
        # Seit dem Kontostand bezahlt, und was die Finanzen noch erwarten
        assert sum(b for _, b in inv.geld(con).bezahlt) == bezahlt
        ab, _ = inv.zahlungen([v], heute())
        termine = [r for r in pr.alle(con, Rechnung, 1) if not r.ruht and not r.bezahlt]
        assert sum(z.betrag for z in ab) == sum(
            r.betrag for r in termine if r.termin or not r.geplant
        )
        assert k.noch == sum(r.betrag for r in termine) + k.unverplant
        s = pr.steuer(con, heute().year, heute())
        bezahlter_lohn = sum(r.lohn for r in pr.alle(con, Rechnung, 1) if r.bezahlt)
        assert bezahlter_lohn == lohn
        assert s.lohn == (0 if p.gefoerdert else lohn)
        assert sum(r.lohn for r, _ in s.nicht) == (lohn if p.gefoerdert else 0)
    seite = c.get("/projekte/1").text
    assert euro_rund(sicher) in seite and euro_rund(bezahlt) in seite
    for pfad in ("/projekte", "/projekte/plan", "/projekte/plan?teil=jahre", "/projekte/steuer"):
        assert c.get(pfad).status_code == 200
    return seite


def _ok(r):
    assert r.status_code == 303, r.text
    return r


def test_neue_heizung_von_anfang_bis_ende(an):
    tag = heute()
    with an.app.state.db.schreiben() as con:
        con.execute("INSERT INTO finanz_konto (name) VALUES ('Giro')")
        con.execute("UPDATE finanz_konto SET zaehlt = 1")
        gestern = (tag - timedelta(days=1)).isoformat()
        con.execute(
            "INSERT INTO finanz_kontostand (konto, tag, betrag) VALUES (1, ?, 5000000)",
            (gestern,),
        )
    _ok(an.post("/projekte", data={"name": "Heizung", "vorlage": "heizung"}))
    _ok(an.post("/projekte/1/stand", data={"stand": "laeuft"}))

    # Drei Angebote und ein eigener Punkt
    for firma, preis, mehr in (
        (
            "Wärme AG",
            "28.000",
            {"lohn": "8.000", "bedingungen": "30/40/30, 2 % Skonto in 10 Tagen"},
        ),
        ("Ofen Muster", "26.500", {}),
        ("Kessel Beispiel", "31.000", {"gueltig": _in(4)}),
    ):
        _ok(an.post("/projekte/1/angebote/neu", data={"firma": firma, "betrag": preis, **mehr}))
    _ok(an.post("/projekte/1/merkmale", data={"gewerk": "", "name": "Demontage enthalten?"}))
    billig = {"firma": "Ofen Muster", "betrag": "26.500", "stand-1": "nein", "aufschlag-1": "2.500"}
    _ok(an.post("/projekte/angebote/2", data=billig))
    seite = an.get("/projekte/1/vergleich").text
    assert seite.index("Wärme AG") < seite.index("Ofen Muster") < seite.index("Kessel Beispiel")
    assert "fehlt noch" in seite and "29.000,00" in seite and "Zuschlag erteilen" in seite
    _gleich(an, 0, 0)

    # Zuschlag, zurück, wieder erteilt
    assert "28.000" in an.get("/projekte/zuschlag/1").text
    r = _ok(an.post("/projekte/zuschlag/1", data={"grund": "Demontage dabei", "weiter": "1"}))
    assert r.headers["location"] == "/projekte/1/zahlungsplan?angebot=1"
    seite = _gleich(an, 28_000_00, 0)
    assert seite.count("abgesagt") >= 2 and "Demontage dabei" in seite
    _ok(an.post("/projekte/angebote/1/zuruecknehmen"))
    _gleich(an, 0, 0)
    _ok(an.post("/projekte/angebote/1/annehmen"))

    # Förderung
    werte = {"name": "Heizung", "stand": "laeuft", "foerderung": "8.000", "budget": "30.000"}
    _ok(an.post("/projekte/1/bearbeiten", data={**werte, "foerderung_am": _in(200)}))
    _gleich(an, 28_000_00, 0)
    with an.app.state.db.lesen() as con:
        assert pr.holen(con, Projekt, 1).gefoerdert

    # Abschläge nach Vertrag
    plan = an.get("/projekte/1/zahlungsplan?angebot=1").text
    assert "Vorschlag aus den Zahlungsbedingungen" in plan and 'value="40"' in plan
    raten = {"angebot": "1"}
    for i, (satz, was, wann) in enumerate(
        (("30", "Anzahlung", 2), ("40", "Lieferung", 30), ("30", "Schluss", 60)), 1
    ):
        raten |= {f"prozent-{i}": satz, f"was-{i}": was, f"faellig-{i}": _in(wann)}
    assert an.post("/projekte/1/zahlungsplan", data=raten | {"prozent-3": "20"}).status_code == 422
    _gleich(an, 28_000_00, 0)
    _ok(an.post("/projekte/1/zahlungsplan", data=raten))
    _gleich(an, 28_000_00, 0)

    def rechnung(betrag, lohn, zu, **mehr):
        w = {"firma": "Wärme AG", "betrag": betrag, "lohn": lohn, "zu": zu}
        w |= {"datum": tag.isoformat(), "ueberweisung": "1", **mehr}
        _ok(an.post("/projekte/1/rechnungen/neu", data=w))

    # Die Anzahlung kommt als Rechnung und wird bezahlt
    rechnung("8.400", "2.400", "1")
    _gleich(an, 28_000_00, 0)
    _ok(an.post("/projekte/rechnungen/1/bezahlt"))
    _gleich(an, 28_000_00, 8_400_00, lohn=2_400_00)

    # Nachtrag: erst Risiko, dann freigegeben
    n = {"angebot": "1", "was": "Neuer Schornstein", "grund": "undicht", "betrag": "1.000"}
    _ok(an.post("/projekte/1/nachtraege/neu", data=n))
    seite = _gleich(an, 28_000_00, 8_400_00, risiko=1_000_00, lohn=2_400_00)
    assert "wartet auf eure Entscheidung" in seite
    _ok(an.post("/projekte/nachtraege/1/freigegeben"))
    _gleich(an, 29_000_00, 8_400_00, lohn=2_400_00)

    # Zweite Rechnung mit Skonto
    rechnung("11.200", "3.000", "2", skonto="2", skonto_bis=_in(8))
    assert "Skonto möglich" in an.get("/projekte/1").text
    _ok(an.post("/projekte/rechnungen/2/skonto"))
    _gleich(an, 29_000_00 - 224_00, 8_400_00 + 10_976_00, lohn=2_400_00 + 2_940_00)

    # Schlussrechnung mit Nachtrag und Einbehalt
    einbehalt = {"einbehalt": "1.000", "einbehalt_bis": _in(300), "schluss": "1"}
    rechnung("9.400", "2.600", "3", **einbehalt)
    _gleich(an, 28_776_00, 19_376_00, lohn=5_340_00)
    formular = an.get("/projekte/rechnungen/3").text
    assert 'value="9400,00"' in formular and 'value="1000,00"' in formular
    _ok(an.post("/projekte/rechnungen/3/bezahlt"))
    _gleich(an, 28_776_00, 27_776_00, lohn=5_340_00 + 2_323_41)
    teil = an.get("/projekte/rechnungen/4")
    assert teil.headers["location"] == "/projekte/rechnungen/3"

    # Mangel, Abnahme
    _ok(
        an.post(
            "/projekte/tagebuch/1",
            data={"datum": tag.isoformat(), "text": "Pumpe brummt", "mangel": "1", "frist": _in(3)},
        )
    )
    assert "Mangel: Pumpe brummt" in an.get("/teile/anstehend").text
    _ok(an.post("/projekte/eintraege/1/erledigt"))
    _ok(an.post("/projekte/abnahme/1", data={"abnahme": tag.isoformat(), "jahre": "5"}))
    _ok(an.post("/projekte/rechnungen/4/bezahlt"))
    _gleich(an, 28_776_00, 28_776_00, lohn=7_940_00)
    angekommen = {"foerderung": "8.000", "foerderung_da": tag.isoformat()}
    _ok(an.post("/projekte/1/foerderung", data=angekommen))

    # Abschluss: Die Frist steht beim Auftrag, eine zweite gibt es nicht
    assert "steht bei den Aufträgen" in an.get("/projekte/1/fertig").text
    _ok(an.post("/projekte/1/fertig", data={"abschluss": tag.isoformat(), "jahre": "a"}))
    _gleich(an, 28_776_00, 28_776_00, lohn=7_940_00)
    with an.app.state.db.lesen() as con:
        assert pr.holen(con, Projekt, 1).gewaehr is None
        assert not [x for x in anstehend.QUELLEN["projekte"](con, tag) if "Zahlung" in x.titel]
        # Ohne Förderung stünde derselbe Lohn unter Steuer
    with an.app.state.db.schreiben() as con:
        pr.speichern(con, Projekt, 1, gefoerdert=False)
    _gleich(an, 28_776_00, 28_776_00, lohn=7_940_00)


def test_kleines_projekt_bleibt_klein(an):
    _ok(an.post("/projekte", data={"name": "Regal bauen"}))
    seite = an.get("/projekte/1").text
    for zuviel in ("Überblick", "Nachträge", "Abnahme", "Auf dieser Seite", "Noch ohne Zahlung"):
        assert zuviel not in seite, zuviel
    assert "Mehr für dieses Projekt" in seite


def test_fremde_und_fehlende_nummern(an):
    _ok(an.post("/projekte", data={"name": "A"}))
    for pfad in (
        "/projekte/9/vergleich",
        "/projekte/zuschlag/9",
        "/projekte/9/zahlungsplan",
        "/projekte/nachtraege/9",
        "/projekte/abnahme/9",
        "/projekte/9/unterlagen",
        "/projekte/9/tagebuch",
        "/projekte/eintraege/9",
        "/projekte/fotos/9",
    ):
        assert an.get(pfad).status_code == 404, pfad
    assert an.get("/projekte/1/nachtraege/neu").status_code == 303  # ohne Auftrag kein Nachtrag
    assert an.post("/projekte/1/merkmale", data={"gewerk": "x", "name": "y"}).status_code == 422


# --- Tagebuch ------------------------------------------------------------------------------------


def test_foto_ohne_aufnahmeort(an):
    _ok(an.post("/projekte", data={"name": "Dach"}))
    roh = _foto(800, 600)
    assert ORT in roh
    datei = ("fotos", ("ich-in-musterstadt.jpg", roh, "image/jpeg"))
    daten = {"datum": heute().isoformat(), "text": ""}
    _ok(an.post("/projekte/tagebuch/1", data=daten, files=[datei, datei]))
    seite = an.get("/projekte/1/tagebuch").text
    assert seite.count("<img") == 2 and "musterstadt" not in seite
    bild = an.get("/projekte/fotos/1")
    assert bild.headers["content-type"] == "image/jpeg" and ORT not in bild.content
    assert "sandbox" in bild.headers["content-security-policy"]
    # Zu viele, kein Bild, leer: nichts wird halb gespeichert
    for dateien in ([datei] * 7, [datei, ("fotos", ("x.jpg", b"GIF89a", "image/jpeg"))], []):
        r = an.post("/projekte/tagebuch/1", data=daten, files=dateien or None)
        assert r.status_code == 422 and 'role="alert"' in r.text
    r = an.post("/projekte/tagebuch/eintrag/1", data=daten, files=[datei] * 5)
    assert r.status_code == 422
    _ok(an.post("/projekte/fotos/2/entfernen"))
    with an.app.state.db.lesen() as con:
        assert len(pr.alle(con, Eintrag)) == 1 and tagebuch.fotos(con, 1) == {1: [1]}
    _ok(an.post("/projekte/1/entfernen"))
    with an.app.state.db.lesen() as con:
        assert con.execute("SELECT COUNT(*) FROM projekte_foto").fetchone()[0] == 0


def test_mangel_erinnert_und_laesst_sich_zuruecknehmen(an):
    _ok(an.post("/projekte", data={"name": "Dach"}))
    _ok(an.post("/projekte/1/stand", data={"stand": "laeuft"}))
    daten = {"datum": _in(0), "text": "Ziegel locker", "mangel": "1", "frist": _in(-1)}
    _ok(an.post("/projekte/tagebuch/1", data=daten))
    assert "Mangel überfällig: Ziegel locker" in an.get("/projekte/1").text
    kopf = {"hx-request": "true"}
    assert an.post("/projekte/eintraege/1/erledigt", headers=kopf).status_code == 204
    assert "/projekte/eintraege/1/offen" in an.get("/teile/anstehend").text
    an.post("/projekte/eintraege/1/offen", headers=kopf)
    with an.app.state.db.lesen() as con:
        assert pr.holen(con, Eintrag, 1).offen
    assert an.post("/projekte/tagebuch/1", data=daten | {"datum": _in(1)}).status_code == 422
    assert an.post("/projekte/tagebuch/1", data=daten | {"text": ""}).status_code == 422
    # Kein Mangel mehr: keine Frist, kein Haken
    _ok(an.post("/projekte/tagebuch/eintrag/1", data=daten | {"mangel": ""}))
    with an.app.state.db.lesen() as con:
        e = pr.holen(con, Eintrag, 1)
        assert not e.mangel and e.frist is None


def test_suche_findet_alles_ohne_betraege(con):
    pid = _projekt(con, name="Dach")
    a = _angebot(con, pid, ja=True)
    n = {"angebot": str(a), "was": "Gerüst länger", "betrag": "777"}
    pr.nachtrag_speichern(con, pid, None, n, heute())
    w = {"datum": heute().isoformat(), "text": "Lattung gerichtet"}
    tagebuch.speichern(con, pid, None, w, heute())
    pr.speichern(
        con, Unterlage, None, projekt_id=pid, nr=5, art="plan", titel="Statik", absender=""
    )
    for wort in ("gerüst", "lattung", "statik"):
        treffer = suche.QUELLEN["projekte"](con, wort)
        assert treffer and "777" not in str(treffer)


# --- Unterlagen ----------------------------------------------------------------------------------


def _dok(attrappen, nr):
    return next(d for d in attrappen.paperless.dokumente if d["id"] == nr)


def test_dokument_suchen_anhaengen_loesen(post, attrappen):
    _ok(post.post("/projekte", data={"name": "Flur"}))
    seite = post.get("/projekte/1/unterlagen?q=treppenhaus").text
    assert "Rechnung Treppenhaus streichen" in seite and "Anhängen" in seite
    daten = {"projekt": "1", "nr": "3", "art": "rechnung"}
    _ok(post.post("/projekte/unterlagen", data=daten))
    _ok(post.post("/projekte/unterlagen", data=daten))  # zweimal getippt
    seite = post.get("/projekte/1/unterlagen").text
    assert "/projekte/1/rechnungen/neu?dokument=3" in seite
    assert "Gehört zu" in post.get("/dokumente/3").text
    # Beträge aus dem Text nur als Vorschlag
    formular = post.get("/projekte/1/rechnungen/neu?dokument=3").text
    assert "Im Dokument gefunden" in formular and "betrag=123456" in formular
    assert 'name="betrag" type="text" inputmode="decimal" value=""' in formular
    assert 'value="1234,56"' in post.get("/projekte/1/rechnungen/neu?dokument=3&betrag=123456").text
    erfunden = post.get("/projekte/1/rechnungen/neu?dokument=3&betrag=999").text
    assert 'value="9,99"' not in erfunden
    # Ohne Einschalten schreibt „Zuhause“ nichts nach Paperless
    assert _dok(attrappen, 3)["tags"] == [1] and not attrappen.paperless.tag_regeln
    r = {"firma": "Malerei", "betrag": "10", "datum": _in(0), "link": "/dokumente/3"}
    _ok(post.post("/projekte/1/rechnungen/neu", data=r))
    _ok(post.post("/projekte/unterlagen/1/loesen"))
    with post.app.state.db.lesen() as con:
        assert not pr.alle(con, Unterlage) and pr.alle(con, Rechnung)[0].link == ""
    for falsch in ({"nr": "x"}, {"projekt": ""}):
        assert post.post("/projekte/unterlagen", data=daten | falsch).status_code == 422
    assert post.post("/projekte/unterlagen", data=daten | {"projekt": "9"}).status_code == 404


def test_link_am_angebot_wird_zur_unterlage(con):
    pid = _projekt(con)
    _angebot(con, pid, link="/dokumente/12")
    [u] = pr.alle(con, Unterlage)
    assert (u.nr, u.art, u.absender) == (12, "angebot", "Wärme AG")
    assert unterlagen.benutzt(con, pid) == {12}


def test_hochladen_landet_in_paperless_und_am_projekt(post, attrappen):
    _ok(post.post("/projekte", data={"name": "Flur"}))
    pdf = {"datei": ("vertrag.pdf", b"%PDF-1.4 beispiel", "application/pdf")}
    attrappen.paperless.auftrag = {"status": "STARTED", "result": None}
    _ok(post.post("/projekte/hochladen/1", data={"art": "vertrag"}, files=pdf))
    assert "liest das Dokument ein" in post.get("/projekte/1/unterlagen").text
    with post.app.state.db.lesen() as con:
        [u] = pr.alle(con, Unterlage)
        assert (u.auftrag, u.nr, u.titel) == (AUFTRAG, None, "vertrag")
    attrappen.paperless.auftrag = {"status": "SUCCESS", "related_document": "4"}
    assert "Verträge" in post.get("/projekte/1/unterlagen").text
    with post.app.state.db.lesen() as con:
        [u] = pr.alle(con, Unterlage)
        assert (u.nr, u.art, u.titel) == (4, "vertrag", "Einladung zum Sommerfest")
    # Gibt es schon: dasselbe Dokument, kein zweites
    text = "x.pdf: Not consuming x.pdf: It is a duplicate of Einladung (#4)"
    attrappen.paperless.auftrag = {"status": "FAILURE", "result": text}
    _ok(post.post("/projekte/hochladen/1", data={"art": "plan"}, files=pdf))
    post.get("/projekte/1/unterlagen")
    with post.app.state.db.lesen() as con:
        assert [(u.nr, u.art) for u in pr.alle(con, Unterlage)] == [(4, "plan")]
    attrappen.paperless.auftrag = {"status": "FAILURE", "result": "kaputt"}
    _ok(post.post("/projekte/hochladen/1", data={"art": "plan"}, files=pdf))
    assert "konnte die Datei nicht einlesen" in post.get("/projekte/1/unterlagen").text
    for daten, dateien in (
        ({"art": "x"}, pdf),
        ({"art": "plan"}, None),
        ({"art": "plan"}, {"datei": ("a.exe", b"MZ", "application/pdf")}),
    ):
        r = post.post("/projekte/hochladen/1", data=daten, files=dateien)
        assert r.status_code == 422 and 'role="alert"' in r.text


def test_schlagwort_nur_auf_wunsch(post, attrappen):
    _ok(post.post("/projekte", data={"name": "Flur"}))
    anhaengen = {"projekt": "1", "art": "rechnung"}
    _ok(post.post("/projekte/unterlagen", data=anhaengen | {"nr": "3"}))
    _ok(post.post("/projekte/1/kennzeichen", data={"schlagwort": "Projekt Flur"}))
    post.get("/projekte/1/unterlagen")
    assert _dok(attrappen, 3)["tags"] == [1, 2]
    # Ohne automatische Zuordnung, sonst hinge Paperless es selbst an andere Dokumente
    assert attrappen.paperless.tag_regeln == [{"name": "Projekt Flur", "matching_algorithm": 0}]
    _dok(attrappen, 4)["tags"] = [2]  # trägt es schon
    for nr in ("4", "5"):
        _ok(post.post("/projekte/unterlagen", data=anhaengen | {"nr": nr}))
    assert _dok(attrappen, 5)["tags"] == [2] and len(attrappen.paperless.tag_regeln) == 1
    with post.app.state.db.lesen() as con:
        je = {u.nr: u for u in pr.alle(con, Unterlage)}
    assert (je[3].gekennzeichnet, je[4].gekennzeichnet) == (1, 2)
    for nr in (3, 4):
        _ok(post.post(f"/projekte/unterlagen/{je[nr].id}/loesen"))
    # Nur das eigene geht weg, fremde Schlagwörter bleiben
    assert _dok(attrappen, 3)["tags"] == [1] and _dok(attrappen, 4)["tags"] == [2]
    _ok(post.post("/projekte/1/kennzeichen", data={"aus": "1"}))
    _ok(post.post("/projekte/unterlagen", data=anhaengen | {"nr": "6"}))
    assert _dok(attrappen, 6)["tags"] == [] and _dok(attrappen, 5)["tags"] == [2]


def test_ohne_recht_auf_schlagwoerter(post, attrappen):
    """Das Anhängen klappt trotzdem, das Schlagwort kommt nach, sobald es geht."""
    _ok(post.post("/projekte", data={"name": "Flur"}))
    attrappen.paperless.tags_erlaubt = False
    _ok(post.post("/projekte/1/kennzeichen", data={"schlagwort": "Flur"}))
    _ok(post.post("/projekte/unterlagen", data={"projekt": "1", "nr": "4", "art": "plan"}))
    seite = post.get("/projekte/1/unterlagen")
    assert seite.status_code == 200 and "Einladung zum Sommerfest" in seite.text
    attrappen.paperless.tags_erlaubt = True
    post.get("/projekte/1/unterlagen")
    assert _dok(attrappen, 4)["tags"] == [2]


def test_paperless_aus_oder_bereich_aus(post, attrappen):
    _ok(post.post("/projekte", data={"name": "Flur"}))
    _ok(post.post("/projekte/unterlagen", data={"projekt": "1", "nr": "4", "art": "plan"}))
    attrappen.aus.add("paperless.example")
    seite = post.get("/projekte/1/unterlagen?q=strom")
    assert seite.status_code == 200 and "Einladung zum Sommerfest" in seite.text
    assert "Einladung zum Sommerfest" in post.get("/projekte/1").text
    assert post.get("/projekte/1/rechnungen/neu?dokument=4").status_code == 200
    _ok(post.post("/projekte/unterlagen/1/art", data={"art": "foto"}))
    _ok(post.post("/projekte/unterlagen/1/loesen"))
    post.post("/einstellungen/bereiche", data={"bereich": ["projekte"]})
    assert post.get("/projekte/1/unterlagen").status_code == 404
    assert post.post("/projekte/unterlagen", data={"projekt": "1", "nr": "4"}).status_code == 404
    seite = post.get("/projekte/1").text
    assert "unterlagen" not in seite


def test_bestaetigter_betrag_gilt(post):
    _ok(post.post("/projekte", data={"name": "Flur"}))
    with post.app.state.db.schreiben() as con:
        e = dokumente.Eintrag(3, "R", "Malerei", date(2026, 3, 2), "haus", betrag=700_00)
        dokumente.speichern(con, e)
    formular = post.get("/projekte/1/rechnungen/neu?dokument=3").text
    assert 'value="700,00"' in formular and "Im Dokument gefunden" not in formular


def test_schlussrechnung_bringt_nachtraege_mit(an):
    """10.000 mit 30/40/30, danach 500 freigegeben und 200 angefragt: Zum Schluss sind es 3.500."""
    with an.app.state.db.schreiben() as con:
        pid = _projekt(con)
        a = _angebot(con, pid, betrag="10000", ja=True)
        pr.zahlungsplan(con, pr.holen(con, Projekt, pid), heute())
        for summe, stand in (("500", "freigegeben"), ("200", "angefragt")):
            w = {"angebot": str(a), "was": "mehr", "betrag": summe, "stand": stand}
            pr.nachtrag_speichern(con, pid, None, w, heute())
        erste, _, letzte = (r.id for r in sorted(pr.alle(con, Rechnung, pid), key=lambda r: r.id))
    assert 'value="3000,00"' in an.get(f"/projekte/rechnungen/{letzte}?rechnung=1").text
    with an.app.state.db.schreiben() as con:
        for r in pr.alle(con, Rechnung, pid):
            if r.id != letzte:
                pr.bezahlen(con, r, heute())
    seite = an.get(f"/projekte/rechnungen/{letzte}?rechnung=1").text
    assert 'value="3500,00"' in seite and "vom Auftrag noch übrig" in seite
    assert 'value="3500,00"' not in an.get(f"/projekte/rechnungen/{letzte}").text  # der Plan
    assert erste


def test_zahlung_ohne_termin_steht_hinter_denen_mit(con):
    pid = _projekt(con)
    a = _angebot(con, pid, ja=True)
    grund = {"firma": "Wärme AG", "betrag": "10", "zu": f"a{a}"}
    for was, faellig in (("Schlussrechnung", ""), ("Anzahlung", _in(5)), ("Abschlag", _in(40))):
        pr.zahlung_planen(con, pid, None, {**grund, "was": was, "faellig": faellig}, heute())
    namen = [r.was for r in pr.alle(con, Rechnung, pid)]
    assert namen == ["Anzahlung", "Abschlag", "Schlussrechnung"]


def test_eingetragene_abnahme_steht_nicht_mehr_an(con):
    pid = _projekt(con)
    a = _angebot(con, pid, ja=True)

    def an():
        return [p.titel for p in pr._anstehend(con, heute()) if p.titel.startswith("Abnahme")]

    pr.speichern(con, Angebot, a, abnahme=heute())
    assert an() == ["Abnahme: Wärme AG"]  # ein Termin von heute, noch nichts eingetragen
    pr.abnahme_speichern(con, pr.holen(con, Angebot, a), {"abnahme": _in(0), "jahre": "5"})
    assert an() == []


def test_zuschlag_hakt_den_vergleich_ab_wenn_alles_vergeben_ist(an):
    with an.app.state.db.schreiben() as con:
        pid = pr.anlegen(con, "Bad", "bad")
        fliesen = _angebot(con, pid, wofuer="Fliesen")
        strom = _angebot(con, pid, wofuer="Elektro")

    def offen():
        with an.app.state.db.lesen() as con:
            return {s.name for s in pr.alle(con, pr.Schritt, pid) if not s.erledigt}

    schritt, vorher = "Angebote vergleichen und beauftragen", offen()
    an.post(f"/projekte/zuschlag/{fliesen}")
    assert offen() == vorher
    an.post(f"/projekte/zuschlag/{strom}")
    assert vorher - offen() == {schritt}


def test_abschliessen_nennt_alles_offene(an):
    with an.app.state.db.schreiben() as con:
        pid = _projekt(con, foerderung=900_00)
        a = _angebot(con, pid, ja=True)
        _rechnung(con, pid, "250", bezahlt="")
        w = {"angebot": str(a), "was": "mehr", "betrag": "50", "stand": "angefragt"}
        pr.nachtrag_speichern(con, pid, None, w, heute())
        w = {"datum": _in(0), "text": "Riss", "mangel": "1"}
        tagebuch.speichern(con, pid, None, w, heute())
    seite = an.get(f"/projekte/{pid}/fertig").text
    for text in ("Ein Mangel noch offen", "250,00", "Ein Nachtrag ohne", "900,00"):
        assert text in seite, text


def test_fertiges_projekt_zeigt_die_fristen_der_auftraege(an):
    with an.app.state.db.schreiben() as con:
        pid = _projekt(con, stand="fertig", abschluss=heute())
        a = _angebot(con, pid, ja=True)
        w = {"abnahme": _in(0), "gewaehr": "2099-05-04"}
        pr.abnahme_speichern(con, pr.holen(con, Angebot, a), w)
    seite = an.get(f"/projekte/{pid}").text
    assert "Keine eingetragen" not in seite and seite.count("4. Mai 2099") == 2


def test_steuer_je_projekt_und_aeltere_jahre_eingeklappt(an):
    jahr = heute().year
    with an.app.state.db.schreiben() as con:
        for name, lohn in (("Bad", "100"), ("Bad", "50"), ("Dach", "70")):
            pid = next((p.id for p in pr.alle(con, Projekt) if p.name == name), None)
            pid = pid or _projekt(con, name=name)
            _rechnung(con, pid, "200", lohn=lohn, ueberweisung="1", bezahlt=_in(0))
        for zurueck in range(1, 6):
            w = {"lohn": "10", "ueberweisung": "1", "bezahlt": f"{jahr - zurueck}-05-05"}
            _rechnung(con, pid, "200", datum=f"{jahr - zurueck}-05-01", **w)
    seite = an.get("/projekte/steuer").text
    assert "150,00" in seite and "70,00" in seite and "Bad" in seite
    vorn, hinten = seite.split("Frühere Jahre")
    assert f"jahr={jahr - 2}" in vorn and f"jahr={jahr - 3}" not in vorn
    assert f"jahr={jahr - 5}" in hinten
    assert f"jahr={jahr - 5}" in an.get(f"/projekte/steuer?jahr={jahr - 5}").text.split("Früh")[0]
