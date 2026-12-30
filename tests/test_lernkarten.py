"""Karteikarten: Zeitplan mit FSRS, Grenzen je Tag, Lückentext, Eingriffe, Austausch mit Anki."""

import re
import sqlite3
from datetime import date, timedelta

import pytest

from app import lernanki, lernen, lernkarten
from app.db import MIGRATIONEN
from app.einstellungen import EingabeFehler
from tests.conftest import anmelden
from tests.lernhilfe import ausfuehren, bewerten, heute, karten, lesen, stapel, thema

TAG = date(2026, 12, 28)
NEU = {"stabil": None, "schwer": None, "zuletzt": ""}


def _alt(stabil, vor, schwer=5.0):
    return {"stabil": stabil, "schwer": schwer, "zuletzt": (TAG - timedelta(days=vor)).isoformat()}


# --- Zeitplan ----------------------------------------------------------------------------------


def test_neue_karte():
    t = lernkarten.termine(NEU, TAG, 90)
    assert [t[n].tage for n in (1, 2, 3, 4)] == [0, 1, 2, 8]
    assert [t[n].text for n in (1, 2, 3, 4)] == ["heute", "morgen", "2 Tage", "8 Tage"]
    assert t[1].schwer > t[3].schwer > t[4].schwer


@pytest.mark.parametrize("stabil", [0.4, 1, 3, 7, 16, 35, 90, 180, 3000])
@pytest.mark.parametrize("vor", [0, 1, 7, 200, 2000])
@pytest.mark.parametrize("behalten", [80, 90, 95])
def test_bessere_antworten_kommen_nie_frueher_wieder(stabil, vor, behalten):
    t = lernkarten.termine(_alt(stabil, vor), TAG, behalten)
    assert t[1].tage == 0 < t[2].tage <= t[3].tage < t[4].tage <= lernkarten.ABSTAND_MAX + 1
    assert all(1 <= x.schwer <= 10 and x.stabil > 0 for x in t.values())


def test_gewusst_wird_stabiler_und_vergessen_weniger():
    t = lernkarten.termine(_alt(16, 16), TAG, 90)
    assert t[1].stabil < 16 < t[2].stabil < t[3].stabil < t[4].stabil
    # Wer mehr behalten will, sieht die Karten öfter
    tage = [lernkarten.termine(_alt(16, 16), TAG, b)[3].tage for b in (80, 90, 95)]
    assert tage[0] > tage[1] > tage[2]


def test_uhr_ging_vor():
    t = lernkarten.termine(_alt(7, -3), TAG, 90)
    assert t[3].tage >= 1


@pytest.mark.parametrize(
    ("tage", "text"),
    [
        (0, "heute"),
        (1, "morgen"),
        (30, "30 Tage"),
        (31, "1 Monat"),
        (60, "2 Monate"),
        (364, "12 Monate"),
        (365, "1 Jahr"),
        (548, "1,5 Jahre"),
        (3650, "10 Jahre"),
    ],
)
def test_termin_als_text(tage, text):
    assert lernkarten.Termin(tage, 1, 1).text == text


# --- Lückentext --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("frage", "umkehr", "teile"),
    [
        ("Was?", False, [0]),
        ("Was?", True, [0, -1]),
        ("{{c1::a}} und {{c2::b}} und {{c1::c}}", False, [1, 2]),
        ("{{c3::a}}", True, [3]),
        ("{{c0::a}}", False, [0]),
        ("{{c1::}} {{c1:x}} {c1::x}", False, [0]),
    ],
)
def test_teile(frage, umkehr, teile):
    assert lernkarten.teile(frage, umkehr) == teile


def test_luecken_zeigen_und_maskieren():
    z = {"teil": 1, "frage": "<i> {{c1::Rom::Stadt}} am {{c2::Tiber}}", "antwort": "a & b"}
    assert lernkarten.vorderseite(z) == '&lt;i&gt; <span class="luecke">[Stadt]</span> am Tiber'
    assert lernkarten.rueckseite(z) == "&lt;i&gt; <strong>Rom</strong> am Tiber\n\na &amp; b"
    z["teil"] = 2
    assert lernkarten.vorderseite(z) == '&lt;i&gt; Rom am <span class="luecke">[…]</span>'
    u = {"teil": -1, "frage": "Hund", "antwort": "<dog>"}
    assert (lernkarten.vorderseite(u), lernkarten.rueckseite(u)) == ("&lt;dog&gt;", "Hund")


def test_kaputte_luecke_wird_abgelehnt():
    with pytest.raises(EingabeFehler, match="Lücken schreibst du so"):
        lernkarten.pruefen("{{c1:Rom}}", "x")
    assert lernkarten.pruefen("{{c1::Rom}}", "") == ("{{c1::Rom}}", "")
    with pytest.raises(EingabeFehler):
        lernkarten.pruefen("Frage", "")


# --- Abfragen ----------------------------------------------------------------------------------


def test_eine_karte_ueber_mehrere_tage(an, uhr):
    thema(an)
    karten(an, 1)
    seite = an.get("/lernen/karten").text
    assert "Noch 1, neue Karte" in seite and "Frage 0" in seite
    # Der Knopf nennt genau den Termin, der dann gilt
    knoepfe = re.findall(
        r'value="(\d)"><span>(\w+)</span><span class="leise klein">([^<]+)<', seite
    )
    assert knoepfe == [
        ("1", "Nochmal", "heute"),
        ("2", "Schwer", "morgen"),
        ("3", "Gut", "2 Tage"),
        ("4", "Leicht", "8 Tage"),
    ]
    bewerten(an, uhr, 3)
    (z,) = stapel(an)
    assert z["faellig"] == "2026-12-30" and z["antworten"] == 1
    assert "Für heute geschafft" in an.get("/lernen/karten").text
    uhr["jetzt"] += timedelta(days=1)
    assert heute(an, uhr).stapel.offen == 0
    uhr["jetzt"] += timedelta(days=1)
    bewerten(an, uhr, 3)
    (z,) = stapel(an)
    assert date.fromisoformat(z["faellig"]) > uhr["jetzt"].date() + timedelta(days=5)
    protokoll = ausfuehren(an, "SELECT note, art, abstand FROM lernen_antwort ORDER BY id")
    assert [tuple(p) for p in protokoll] == [(3, "neu", 0), (3, "wieder", 2)]


def test_nochmal_kommt_heute_am_ende_wieder(an, uhr):
    thema(an)
    karten(an, 2)
    z, _ = bewerten(an, uhr, 1)
    s = heute(an, uhr).stapel
    assert [x["id"] for x in s.abfragen][-1] == z["id"] and s.offen == 2
    assert lesen(an, lernkarten.bestand, 1)["wackelt"] == 1
    bewerten(an, uhr, 3)
    bewerten(an, uhr, 3)
    assert heute(an, uhr).stapel.offen == 0 and heute(an, uhr).stapel.wiederholt == 2
    assert [p["art"] for p in ausfuehren(an, "SELECT art FROM lernen_antwort")][-1] == "gleich"


def test_doppelter_tipp_und_fremde_note(an, uhr):
    thema(an)
    karten(an, 1)
    z, _ = bewerten(an, uhr, 1)
    alt = {"note": 4, "gesehen": z["antworten"]}
    an.post(f"/lernen/stapel/{z['id']}/note", data=alt)  # aus einem zweiten, alten Fenster
    assert stapel(an)[0]["antworten"] == 1
    for note in ("0", "5"):
        an.post(f"/lernen/stapel/{z['id']}/note", data={"note": note, "gesehen": 1})
        assert "gibt es nicht" in an.get("/lernen/karten").text
    assert an.post(f"/lernen/stapel/{z['id']}/note", data={"note": "gut"}).status_code == 422
    assert stapel(an)[0]["antworten"] == 1


def test_zuruecknehmen_stellt_genau_den_alten_stand_her(an, uhr):
    thema(an)
    karten(an, 1)
    vorher = dict(stapel(an)[0])
    bewerten(an, uhr, 4)
    seite = an.get("/lernen/karten").text
    aid = re.search(r'name="antwort" value="(\d+)"', seite)[1]
    an.post("/lernen/karten/zurueck", data={"antwort": aid})
    assert dict(stapel(an)[0]) == vorher and heute(an, uhr).stapel.offen == 1
    assert ausfuehren(an, "SELECT * FROM lernen_antwort") == []
    an.post("/lernen/karten/zurueck", data={"antwort": aid})  # doppelt getippt
    bewerten(an, uhr, 3)
    uhr["jetzt"] += timedelta(days=1)  # am nächsten Tag nicht mehr
    letzte = ausfuehren(an, "SELECT id FROM lernen_antwort")[0][0]
    an.post("/lernen/karten/zurueck", data={"antwort": letzte})
    assert stapel(an)[0]["antworten"] == 1


def test_grenzen_getrennt_fuer_neue_und_wiederholungen(an, uhr):
    thema(an)
    karten(an, 25)
    daten = {"karten": "4", "neu": "3", "behalten": "90", "grenze": "100", "geld": "5"}
    assert an.post("/lernen/einstellungen", data=daten).status_code == 303
    s = heute(an, uhr).stapel
    assert (s.offen, s.warten, s.neu_warten) == (3, 0, 22)
    while heute(an, uhr).stapel.offen:
        bewerten(an, uhr, 3)
    assert "22 neue warten auf morgen" in an.get("/lernen/karten").text
    # Nach einer langen Pause: kein Berg, das Unsicherste zuerst
    ausfuehren(
        an,
        "UPDATE lernen_stapel SET stabil = id, schwer = 5, faellig = '2026-12-29',"
        " zuletzt = '2026-12-28'",
    )
    uhr["jetzt"] += timedelta(days=30)
    s = heute(an, uhr).stapel
    assert [z["stabil"] for z in s.abfragen] == [1, 2, 3, 4] and s.warten == 21
    bewerten(an, uhr, 1)  # nochmal am selben Tag zählt nicht gegen die Grenze
    assert heute(an, uhr).stapel.offen == 4


def test_im_rueckstand_keine_neuen_karten(an, uhr):
    thema(an)
    karten(an, 13)
    daten = {"karten": "4", "neu": "3", "behalten": "90"}
    assert an.post("/lernen/einstellungen", data=daten | {"grenze": "9", "geld": "5"}).is_redirect

    def faellig(n):
        ausfuehren(an, "UPDATE lernen_stapel SET stabil = NULL, schwer = NULL, faellig = ''")
        ausfuehren(
            an,
            "UPDATE lernen_stapel SET stabil = id, schwer = 5, faellig = '2026-12-20',"
            " zuletzt = '2026-12-10' WHERE id <= ?",
            n,
        )
        return heute(an, uhr).stapel

    s = faellig(8)  # genau zwei Tagesmengen
    assert (s.offen, s.rueckstand) == (7, 0)
    assert "Trotzdem neue lernen" not in an.get("/lernen/karten").text
    s = faellig(10)
    assert (s.offen, s.rueckstand, s.neu_warten) == (4, 10, 0)
    seite = an.get("/lernen/karten").text
    assert "10 Wiederholungen sind fällig" in seite and "Trotzdem neue lernen" in seite
    bewerten(an, uhr, 3)  # mitten in der Runde kommen sie nicht zurück
    assert heute(an, uhr).stapel.rueckstand == 10
    assert an.post("/lernen/karten/neue").status_code == 303
    s = heute(an, uhr).stapel
    assert (s.offen, s.rueckstand) == (6, 0), "drei Wiederholungen, drei neue"
    uhr["jetzt"] += timedelta(days=1)
    assert heute(an, uhr).stapel.rueckstand, "der Knopf gilt nur einen Tag"


def test_neue_karten_abschalten(an, uhr):
    thema(an)
    karten(an, 2)
    daten = {"karten": "0", "neu": "0", "behalten": "90", "grenze": "100", "geld": "5"}
    an.post("/lernen/einstellungen", data=daten)
    s = heute(an, uhr).stapel
    assert (s.offen, s.neu_warten) == (0, 2)


def test_umkehrkarte_nie_beide_seiten_am_selben_tag(an, uhr):
    thema(an)
    daten = {"frage": "Hund", "antwort": "dog", "umkehr": "1"}
    an.post("/lernen/themen/1/karte", data=daten)
    assert [z["teil"] for z in stapel(an)] == [0, -1]
    assert heute(an, uhr).stapel.offen == 1
    bewerten(an, uhr, 4)
    assert heute(an, uhr).stapel.offen == 0
    uhr["jetzt"] += timedelta(days=1)
    seite = an.get("/lernen/karten").text
    assert "andersherum" in seite and 'class="vorderseite">dog' in seite


def test_lueckentext_je_luecke_eine_abfrage(an, uhr):
    thema(an)
    frage = "{{c1::Mehl}} und {{c2::Wasser}}"
    an.post("/lernen/themen/1/karte", data={"frage": frage})
    assert [z["teil"] for z in stapel(an)] == [1, 2]
    assert '<span class="luecke">[…]</span> und Wasser' in an.get("/lernen/karten").text
    bewerten(an, uhr, 3)
    # Eine Lücke weniger: Die andere behält ihren Stand
    an.post("/lernen/karte/1", data={"frage": "{{c1::Mehl}} und Wasser"})
    (z,) = stapel(an)
    assert z["teil"] == 1 and z["antworten"] == 1


def test_eingriffe(an, uhr):
    thema(an)
    karten(an, 2)
    a, b = (z["id"] for z in stapel(an))
    ziel = f"/lernen/stapel/{a}/eingriff"
    an.post(ziel, data={"was": "morgen"})
    assert [z["id"] for z in heute(an, uhr).stapel.abfragen] == [b]
    uhr["jetzt"] += timedelta(days=1)
    assert heute(an, uhr).stapel.offen == 2
    an.post(ziel, data={"was": "aussetzen"})
    uhr["jetzt"] += timedelta(days=400)
    assert [z["id"] for z in heute(an, uhr).stapel.abfragen] == [b]
    assert "Diese Karte ist ausgesetzt" in an.get("/lernen/karte/1").text
    assert "kommt nicht mehr" in an.get("/lernen/karten/alle?stand=ausgesetzt").text
    an.post(ziel, data={"was": "wieder"})
    assert heute(an, uhr).stapel.offen == 2
    an.post(ziel, data={"was": "markieren"})
    seite = an.get("/lernen/karten/alle?stand=markiert").text
    assert "Frage 0" in seite and "Frage 1" not in seite
    an.post(ziel, data={"was": "markieren"})
    assert "Frage 0" not in an.get("/lernen/karten/alle?stand=markiert").text
    an.post(ziel, data={"was": "erfunden"})
    assert "gibt es nicht" in an.get("/lernen/karten").text


def test_nach_acht_patzern_ist_schluss(an, uhr):
    thema(an)
    karten(an, 1)
    bewerten(an, uhr, 3)
    for n in range(1, lernkarten.PATZER_MAX + 1):
        uhr["jetzt"] += timedelta(days=60)
        _, r = bewerten(an, uhr, 1)
        assert stapel(an)[0]["patzer"] == n
        if n < lernkarten.PATZER_MAX:
            assert r.headers["location"] == "/lernen/karten"
            bewerten(an, uhr, 1)  # am selben Tag noch einmal zählt nicht als Patzer
            bewerten(an, uhr, 3)
    assert r.headers["location"] == "/lernen/karte/1"
    seite = an.get("/lernen/karte/1").text
    assert "8 Mal nicht gewusst" in seite and "Wieder in den Stapel" in seite
    assert heute(an, uhr).stapel.offen == 0
    letzte = ausfuehren(an, "SELECT MAX(id) FROM lernen_antwort")[0][0]
    an.post("/lernen/karten/zurueck", data={"antwort": letzte})
    z = stapel(an)[0]
    assert (z["aus"], z["patzer"]) == (0, 7)


def test_ueberblick(an, uhr):
    thema(an)
    karten(an, 4)
    for note in (3, 3, 4, 1):
        bewerten(an, uhr, note)
    bewerten(an, uhr, 3)
    u = lesen(an, lernkarten.ueberblick, 1, uhr["jetzt"].date())
    assert u.quote is None and len(u.tage) == 7 and sum(n for _, n in u.tage) == 3
    uhr["jetzt"] += timedelta(days=2)
    for note in (3, 1):
        bewerten(an, uhr, note)
    u = lesen(an, lernkarten.ueberblick, 1, uhr["jetzt"].date())
    assert (u.gewusst, u.gefragt, u.quote) == (1, 2, 50)
    seite = an.get("/lernen/karten/alle").text
    assert "50 %" in seite and "1 von 2 Wiederholungen" in seite
    uhr["jetzt"] += timedelta(days=40)
    assert lesen(an, lernkarten.ueberblick, 1, uhr["jetzt"].date()).gefragt == 0


def test_karten_erst_nach_der_lektion(an, uhr):
    an.post("/lernen/plan", data={"plan": "linux"})
    assert stapel(an) == []
    # Vorher schon ändern, streichen, ergänzen
    an.post("/lernen/karte/1", data={"frage": "Anders?", "antwort": "Ja."})
    an.post("/lernen/karte/2/entfernen")
    daten = {"frage": "Eigene?", "antwort": "Ja.", "lektion": "1"}
    an.post("/lernen/themen/1/karte", data=daten)
    assert stapel(an) == []
    an.post("/lernen/lektion/1/fertig", data={"urteil": "sitzt"})
    assert stapel(an)[0]["frage"] == "Anders?"
    assert "Eigene?" in [z["frage"] for z in stapel(an)] and len(stapel(an)) == 3


# --- Übernahme des bisherigen Stands -----------------------------------------------------------


def test_bisheriger_lernstand_bleibt():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    for m in MIGRATIONEN[:11]:
        con.executescript(m)
    con.execute(
        "INSERT INTO person (id, name, name_schluessel, passwort_hash, verwalter, sitzung)"
        " VALUES (1, 'A', 'a', 'x', 1, '')"
    )
    con.executescript("""
        INSERT INTO lernen_thema (id, person, name, ziel, vorwissen, pause)
            VALUES (1, 1, 'Brot', 'Backen', 'neu', 1);
        INSERT INTO lernen_lektion (id, thema, nr, etappe, titel, inhalt, gelernt) VALUES
            (1, 1, 1, 'E', 'Gelernt', 'Text', '2026-12-01'), (2, 1, 2, 'E', 'Offen', 'Text', NULL);
        INSERT INTO lernen_karte (id, thema, lektion, frage, antwort, stufe, note, faellig, zuletzt)
        VALUES (1, 1, 1, 'gewusst', 'a', 4, 'gewusst', '2026-12-30', '2026-12-14T08:00:00'),
            (2, 1, 1, 'nochmal', 'a', 0, 'nochmal', '2026-12-28', '2026-12-28T08:00:00'),
            (3, 1, 1, 'nie', 'a', 0, '', '2026-12-01', ''),
            (4, 1, 2, 'kommt erst', 'a', 0, '', NULL, ''),
            (5, 1, NULL, 'eigene', 'a', 9, 'ging', '2027-03-01', '');
        INSERT INTO lernen_person (person, karten, startseite) VALUES (1, 15, 0);
    """)
    con.executescript(MIGRATIONEN[11])
    z = {x["karte"]: x for x in con.execute("SELECT * FROM lernen_stapel")}
    assert set(z) == {1, 2, 3, 5}
    assert (z[1]["stabil"], z[1]["faellig"], z[1]["note"]) == (16, "2026-12-30", 3)
    assert lernkarten.stand(z[1]) == "sitzt" and lernkarten.stand(z[2]) == "wackelt"
    assert z[3]["stabil"] is None and z[3]["faellig"] is None
    assert (z[5]["stabil"], z[5]["zuletzt"]) == (180, "2027-03-01")
    t = lernkarten.termine(z[1], date(2026, 12, 30), 90)
    assert t[3].tage > 16  # es geht weiter, wo es war
    assert lernkarten.wahl(con, 1) == lernkarten.Wahl(15, False, 10, 90)
    w = lernen.weg(con, 1, lernen.thema(con, 1, 1))
    assert [s.stand for s in w.stationen] == ["gelesen", "neu"] and w.thema["pause"] == 1
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []


# --- Austausch mit Anki ------------------------------------------------------------------------


def test_export_und_wieder_import(an, uhr):
    thema(an, name="Brot & mehr: Teil 1")
    for daten in (
        {"frage": 'Mit\tTabulator und "Zitat"', "antwort": "Zeile 1\nZeile 2"},
        {"frage": "#keine Kopfzeile", "antwort": "<b>"},
        {"frage": "Hund", "antwort": "dog", "umkehr": "1"},
        {"frage": "{{c1::Rom}}", "antwort": ""},
    ):
        assert an.post("/lernen/themen/1/karte", data=daten).status_code == 303
    seite = an.get("/lernen/karten/alle?thema=1").text
    assert "Einfache Karten speichern (2)" in seite and "Lückentexte speichern (1)" in seite
    r = an.get("/lernen/themen/1/export/einfach")
    assert 'filename="brot-mehr-teil-1-einfach.txt"' in r.headers["content-disposition"]
    kopf = r.text.split("\n")[:4]
    assert kopf == [
        "#separator:tab",
        "#html:false",
        "#columns:Vorderseite\tRückseite\tSchlagwörter",
        "#tags column:3",
    ]
    fund = lernanki.lesen(r.content)
    assert fund.ausgelassen == 0
    assert [k[:2] for k in fund.karten] == [
        ('Mit\tTabulator und "Zitat"', "Zeile 1\nZeile 2"),
        ("#keine Kopfzeile", "<b>"),
    ]
    # In ein anderes Thema, zweimal: Doppeltes kommt nicht noch einmal
    thema(an, name="Neu")
    for text in ("2 Karten übernommen", "0 Karten übernommen. 2 gab es schon"):
        an.post("/lernen/themen/2/import", files={"datei": ("k.txt", r.content)})
        assert text in an.get("/lernen/karten/alle?thema=2").text
    assert len(lesen(an, lernkarten.abfragen, 1, 2)) == 2


def test_import_wie_anki_ihn_schreibt():
    text = (
        "\ufeff#separator:tab\r\n#html:true\r\n#guid column:1\r\n#notetype column:2\r\n"
        "#tags column:5\r\n"
        "x1\tEinfach\tWas ist <b>Mehl</b>?\tGemahlenes<br>Korn &amp; mehr\ttag\r\n"
        "x2\tEinfach (beidseitig)\tHund[sound:hund.mp3]\tdog\t\r\n"
        "x3\tLückentext\t{{c1::Rom::Stadt}}\t\t\r\n"
        'x4\tEinfach\t<img src="a.png">\tnur ein Bild\t\r\n\r\n'
    )
    f = lernanki.lesen(text.encode())
    assert f.ausgelassen == 1
    assert f.karten == [
        ("Was ist Mehl?", "Gemahlenes\nKorn & mehr", False),
        ("Hund", "dog", True),
        ("{{c1::Rom::Stadt}}", "", False),
    ]
    f = lernanki.lesen(b'#separator:Semicolon\n#html:false\na <b>;"b;c"\n')
    assert f.karten == [("a <b>", "b;c", False)]


def test_import_ohne_html_behaelt_spitze_klammern():
    zeile = 'Was macht <img src="a.png">?\tZeigt ein Bild[sound:a.mp3]\n'
    f = lernanki.lesen(f"#separator:tab\n#html:false\n{zeile}".encode())
    assert f.karten == [('Was macht <img src="a.png">?', "Zeigt ein Bild", False)]
    (mit,) = lernanki.lesen(zeile.encode()).karten
    assert mit[0] == "Was macht ?", "ohne die Angabe ist es ein Bild"


def test_umkehrung_ueberlebt_den_weg_ueber_anki(an):
    thema(an)
    daten = {"frage": "Hund", "antwort": "dog", "umkehr": "1"}
    assert an.post("/lernen/themen/1/karte", data=daten).status_code == 303
    r = an.get("/lernen/themen/1/export/umkehr")
    assert lernanki.lesen(r.content).karten == [("Hund", "dog", True)]


@pytest.mark.parametrize(
    ("inhalt", "text"),
    [
        (b"", "keine Karte"),
        (b"nur eine Spalte\n", "keine Karte"),
        (b"\xff\xfe\x00", "UTF-8"),
        (b"a\tb\x00", "keine Textdatei"),
        (b"#separator:tabulator\na\tb", "Trennzeichen"),
        (b"x" * 1_000_001, "zu groß"),
        (b"a\tb\n" * 2001, "Höchstens 2000"),
    ],
)
def test_import_scheitert_verstaendlich(inhalt, text):
    with pytest.raises(EingabeFehler, match=text):
        lernanki.lesen(inhalt)


def test_import_ueber_die_seite_scheitert_verstaendlich(an):
    thema(an)
    an.post("/lernen/themen/1/import", files={"datei": ("k.txt", b"nichts")})
    assert "steht keine Karte" in an.get("/lernen/karten/alle?thema=1").text
    an.post("/lernen/themen/1/import")
    assert "Bitte eine Datei auswählen" in an.get("/lernen/karten/alle?thema=1").text


# --- Zu zweit ----------------------------------------------------------------------------------


def test_gemeinsame_und_eigene_karten(an, uhr):
    thema(an, gemeinsam="1")
    with an.app.state.db.schreiben() as con:
        lernkarten.anlegen(con, 1, "Vom Thema", "A")
        lernkarten.verteilen(con, 1)
    karten(an, 1)  # gehört Alex
    anmelden(an, "Kim")
    assert an.post("/lernen/themen/1/mitlernen").status_code == 303
    assert [z["frage"] for z in stapel(an, 2)] == ["Vom Thema"]
    assert an.get("/lernen/karte/2").status_code == 404
    sid = stapel(an, 1)[0]["id"]
    assert an.post(f"/lernen/stapel/{sid}/note", data={"note": 3}).status_code == 404
    an.post("/lernen/karte/1/entfernen")  # nur bei Kim weg
    assert stapel(an, 2) == [] and len(stapel(an, 1)) == 2
    with an.app.state.db.schreiben() as con:
        lernkarten.verteilen(con, 1)
    assert stapel(an, 2) == []
