"""Wochenrückblick: Wochengrenzen, was zählt, was kommt, und die Nachricht am Sonntag."""

import json
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from app import anstehend, einstellungen, haushalt, melder, woche
from app.config import TZ
from app.dienste.homeassistant import Termin
from app.routes import start
from app.web import heute
from tests.conftest import verbinden

ALEX, KIM = 1, 2
HTMX = {"HX-Request": "true"}
SONNTAG = date(2027, 1, 3)  # die Woche begann im alten Jahr
MONTAG = date(2026, 12, 28)


def _um(tag, stunde=18, minute=1):
    return datetime(tag.year, tag.month, tag.day, stunde, minute, tzinfo=TZ)


@pytest.fixture
def w(c):
    verbinden(c)
    bereiche = ["termine", "haushalt", "projekte", "finanzen"]
    c.post("/einstellungen/bereiche", data={"bereich": bereiche})
    return c


@pytest.fixture
def con(w):
    with w.app.state.db.schreiben() as con:
        yield con


def _aufgabe(con, name="Bad putzen", faellig=SONNTAG, **mehr):
    daten = {"name": name, "faellig": faellig.isoformat(), "anzahl": "1", "einheit": "wochen"}
    aid = haushalt.aufgabe_speichern(con, None, daten | mehr, SONNTAG)
    return haushalt.aufgabe(con, aid)


def _erledigt(con, a, *tage, pid=ALEX):
    for t in tage:
        haushalt.erledigen(con, haushalt.aufgabe(con, a.id), pid, t, _um(t, 12))


def _namen(gruppen):
    return {g.name: [(n, mal) for _, n, mal in g.aufgaben] for g in gruppen}


# --- Geschafft und liegen geblieben ------------------------------------------------------------


def test_woche_waehlen(con):
    def waehlen(roh, tag=SONNTAG):
        return woche.waehlen(con, roh, tag)

    assert waehlen("") == waehlen("quatsch") == MONTAG
    assert waehlen("2027-01-08") == waehlen("9999-12-31") == date(2027, 1, 4)
    assert waehlen("0001-01-01") == waehlen("2026-12-27") == MONTAG  # davor war nichts
    _erledigt(con, _aufgabe(con), date(2026, 12, 16))
    assert waehlen("2026-12-24") == date(2026, 12, 21)
    assert waehlen("0001-01-01") == date(2026, 12, 14)
    assert waehlen("", date(2027, 1, 4)) == date(2027, 1, 4)


def test_geschafft_ueber_den_jahreswechsel(con):
    bad = haushalt.bereich_anlegen(con, "Bad")
    a = _aufgabe(con, faellig=MONTAG, bereich=str(bad))
    _erledigt(con, a, MONTAG - timedelta(days=1), MONTAG, date(2027, 1, 1))
    _erledigt(con, a, SONNTAG, pid=KIM)
    _erledigt(con, _aufgabe(con, "Altglas"), SONNTAG, SONNTAG + timedelta(days=1))
    gruppen = woche.geschafft(con, MONTAG)
    assert _namen(gruppen) == {"Bad": [("Bad putzen", 3)], "Ohne Bereich": [("Altglas", 1)]}
    assert woche.anzahl(gruppen) == 4
    assert woche.anzahl(woche.geschafft(con, MONTAG - woche.WOCHE)) == 1
    assert woche.anzahl(woche.geschafft(con, MONTAG + woche.WOCHE)) == 1


def test_uebersprungen_und_zurueckgenommen_zaehlt_nicht(con):
    a, b = _aufgabe(con), _aufgabe(con, "Flur")
    haushalt.ueberspringen(con, a, ALEX, _um(SONNTAG))
    _erledigt(con, b, SONNTAG)
    assert woche.anzahl(woche.geschafft(con, MONTAG)) == 1
    haushalt.zuruecknehmen(con, haushalt.letzter_eintrag(con, b.id))
    assert woche.geschafft(con, MONTAG) == []


def test_liegen_ohne_pausiertes(con):
    gestern = SONNTAG - timedelta(days=1)
    garten = haushalt.bereich_anlegen(con, "Garten")
    _aufgabe(con, faellig=gestern)
    _aufgabe(con, "Heute dran")
    _aufgabe(con, "Rasen", gestern, bereich=str(garten))
    haushalt.bereich_pause(con, haushalt.bereich(con, garten), "", SONNTAG)

    def liegen(jetzt):
        return [z.a.name for z in woche.liegen(con, jetzt)]

    assert liegen(_um(SONNTAG)) == ["Bad putzen"]
    # 23:30 Uhr in UTC ist hier schon Montag
    assert liegen(datetime(2027, 1, 3, 23, 30, tzinfo=UTC)) == ["Bad putzen", "Heute dran"]
    einstellungen.setzen(con, "haushalt_pause", SONNTAG.isoformat())
    assert liegen(_um(SONNTAG)) == []


@pytest.mark.parametrize(
    ("fertig", "offen", "soll"),
    [
        (0, 0, ""),
        (12, 2, "12 Aufgaben geschafft, 2 liegen geblieben"),
        (1, 2, "1 Aufgabe geschafft, 2 liegen geblieben"),
        (0, 1, "1 Aufgabe liegen geblieben"),
    ],
)
def test_bilanz(fertig, offen, soll):
    assert woche.bilanz(fertig, offen) == soll


# --- Was kommt ---------------------------------------------------------------------------------


def test_kommt_aus_allen_bereichen(con, monkeypatch):
    def quelle(con, tag):  # meldet sich erst am Tag selbst und jeden Tag aufs Neue
        frist = date(2027, 1, 7)
        p = [anstehend.Punkt(frist, "Angebot", "heute, Bad", "/projekte/1")] if tag >= frist else []
        return [*p, anstehend.Punkt(tag, "Stände", "zuletzt im Herbst", "/finanzen/vermoegen")]

    monkeypatch.setattr(anstehend, "QUELLEN", {"projekte": quelle})
    _aufgabe(con, "Noch heute")
    _aufgabe(con, "Kims Sache", date(2027, 1, 4), zustaendig=f"person-{KIM}")
    _aufgabe(con, "Zu weit", date(2027, 1, 11))
    _aufgabe(con, "TÜV", date(2027, 1, 10), art="auto", anzahl="2", einheit="jahre")
    termine = [
        Termin(date(2027, 1, 6), "", "Biotonne", "m"),
        Termin(SONNTAG, "10:00", "Frühstück", "f"),
        Termin(SONNTAG, "20:00", "Kino", "f"),
    ]
    alle = woche.kommt(con, ["haushalt", "projekte"], _um(SONNTAG), termine, "m")
    assert [(k.tag.day, k.titel, k.text) for k in alle] == [
        (3, "Kino", "20:00 Uhr"),
        (3, "Stände", "zuletzt im Herbst"),
        (3, "Noch heute", ""),
        (4, "Kims Sache", "Kim"),
        (6, "Biotonne", "Müllabfuhr"),
        (7, "Angebot", "Bad"),
        (10, "TÜV", ""),
    ]
    assert alle[-1].rang == woche.FRIST
    fuer_alex = woche.kommt(con, ["haushalt"], _um(SONNTAG), pid=ALEX)
    assert [k.titel for k in fuer_alex] == ["Noch heute", "TÜV"]


def test_kommt_nichts_in_der_pause(con):
    _aufgabe(con, "Bad", date(2027, 1, 5))
    _aufgabe(con, "Flur", date(2027, 1, 8))
    einstellungen.setzen(con, "haushalt_pause", "2027-01-06")
    assert [k.titel for k in woche.kommt(con, ["haushalt"], _um(SONNTAG))] == ["Flur"]


def test_mehrtaegiges_steht_je_woche_einmal(con):
    tage = [Termin(date(2027, 1, t), "", "Ferien", "f") for t in range(1, 6)]
    tage += [Termin(date(2027, 1, 8), "17:00", "Reise", "f")]
    tage += [Termin(date(2027, 1, t), "", "Reise", "f") for t in range(9, 18)]
    tage = [t for t in tage if t.tag >= SONNTAG]
    alle = woche.kommt(con, [], _um(SONNTAG), tage)
    assert [(k.tag.day, k.titel, k.text) for k in alle] == [
        (3, "Ferien", "bis 5. Januar"),
        (4, "Ferien", "bis 5. Januar"),
        (8, "Reise", "17:00 Uhr, dauert länger"),
    ]


def test_garantie_kommt(con):
    daten = {"name": "Herd", "art": "geraet", "garantie": "2027-01-05"}
    gid = haushalt.geraet_speichern(con, None, daten)
    assert [k.titel for k in woche.kommt(con, [], _um(SONNTAG))] == ["Garantie endet: Herd"]
    haushalt.garantie_gesehen(con, gid, True)
    assert woche.kommt(con, [], _um(SONNTAG)) == []


# --- Seite -------------------------------------------------------------------------------------


def _neu(c, name, tage=0):
    daten = {"name": name, "faellig": (heute() + timedelta(days=tage)).isoformat()}
    assert c.post("/haushalt/neu", data=daten).status_code == 303


def test_seite_laedt_termine_nach(w, attrappen):
    _neu(w, "Bad putzen", -1)
    w.app.state.speicher.leeren()
    vorher = len(attrappen.aufrufe)
    seite = w.get("/haushalt/woche").text
    assert len(attrappen.aufrufe) == vorher, "die Seite wartet nicht auf Home Assistant"
    assert "Diese Woche</h1>" in seite and "Termine werden geladen" in seite
    assert "Bad putzen erledigt" in seite and "Später" in seite and "ab=" in seite
    teil = w.get("/teile/haushalt/woche").text
    assert "Elternabend" in teil and "Biotonne" in teil and "hx-trigger" not in teil
    assert "Elternabend" in w.get("/haushalt/woche").text
    # Die Wochenleiste fragt weiter nur nach sieben Tagen
    w.get("/teile/woche")
    r = attrappen.aufrufe[-1]
    start_, ende = (datetime.fromisoformat(r.url.params[k]) for k in ("start", "end"))
    assert (ende.date() - start_.date()).days == 7


def test_seite_ohne_home_assistant(w, attrappen):
    _neu(w, "Bad putzen", 1)
    attrappen.aus.add("ha.example")
    w.app.state.speicher.leeren()
    teil = w.get("/teile/haushalt/woche").text
    assert "Ohne Müllabfuhr und Termine" in teil and "Bad putzen" in teil
    assert "hx-trigger" not in teil


def test_abhaken_auf_der_seite(w):
    _neu(w, "Bad putzen", -1)
    daten = {"zurueck": "/haushalt/woche"}
    teil = w.post("/haushalt/aufgaben/1/erledigt", data=daten, headers=HTMX).text
    assert 'id="woche"' in teil and "Rückgängig: Bad putzen" in teil and "1 Aufgabe<" in teil
    r = w.post("/haushalt/verlauf/1/zurueck", data=daten)
    assert r.headers["location"] == "/haushalt/woche"
    assert "noch nichts abgehakt" in w.get("/haushalt/woche").text


def test_verteilen_fuehrt_zurueck(w):
    for i in range(4):
        _neu(w, f"Aufgabe {i}", -2)
    assert "Auf sieben Tage verteilen" in w.get("/haushalt/woche").text
    r = w.post("/haushalt/verteilen", data={"zurueck": "/haushalt/woche"})
    assert r.headers["location"] == "/haushalt/woche"
    assert "alles ist im Plan" in w.get("/haushalt/woche").text
    r = w.post("/haushalt/verteilen", data={"zurueck": "https://fremd.example"})
    assert r.headers["location"] == "/"


def test_andere_wochen(w):
    _neu(w, "Bad putzen", -20)
    _neu(w, "Flur", -1)
    damals = heute() - timedelta(days=14)
    daten = {"tag": damals.isoformat(), "wer": "1"}
    assert w.post("/haushalt/aufgaben/1/eintragen", data=daten).status_code == 303
    alt = w.get(f"/haushalt/woche?ab={damals}").text
    assert "Bad putzen" in alt and "Woche vom" in alt
    assert "Liegen geblieben" not in alt and "Was kommt" not in alt
    assert "Eine Woche zurück" not in alt and "Eine Woche weiter" in alt
    neu = w.get(f"/haushalt/woche?ab={heute() + timedelta(days=7)}").text
    assert "Nächste Woche</h1>" in neu and "Geschafft" not in neu
    assert "Eine Woche weiter" not in neu
    assert "Letzte Woche</h1>" in w.get(f"/haushalt/woche?ab={heute() - timedelta(days=7)}").text


def test_ausgeschaltet_und_abgemeldet(w):
    w.post("/einstellungen/bereiche", data={"bereich": ["termine"]})
    for pfad in ("/haushalt/woche", "/teile/haushalt/woche"):
        assert w.get(pfad).status_code == 404
    w.cookies.clear()
    assert "/login" in w.get("/haushalt/woche").headers["location"]


def test_startseite_nur_sonntags_ab_mittag(w, monkeypatch):
    def zeigt(jetzt):
        class Uhr(datetime):
            @classmethod
            def now(cls, tz=None):
                return jetzt

        monkeypatch.setattr(start, "datetime", Uhr)
        return "Eure Woche" in w.get("/").text

    assert not zeigt(_um(SONNTAG, 13)), "ohne Inhalt keine Karte"
    with w.app.state.db.schreiben() as con:
        _aufgabe(con, faellig=MONTAG)
    assert zeigt(_um(SONNTAG, 13))
    assert "1 Aufgabe liegen geblieben" in w.get("/").text
    assert not zeigt(_um(SONNTAG, 11)) and not zeigt(_um(MONTAG, 13))


def test_startseite_nennt_die_naechste_woche(con):
    _aufgabe(con, faellig=date(2027, 1, 5))
    assert woche.zeile(con, ["haushalt"], _um(SONNTAG)) == "Nächste Woche steht 1 Punkt an"
    assert woche.zeile(con, [], _um(SONNTAG)) == ""


# --- Nachricht am Sonntag ----------------------------------------------------------------------


def _nachrichten(attrappen):
    return [json.loads(r.content) for r in attrappen.aufrufe if "/services/notify/" in r.url.path]


def _einstellen(c, pid=ALEX, **mehr):
    wert = {"handy": "mobile_app_handy", "uhr": "07:00", "adresse": "http://testserver/"}
    wert |= {"morgens": False, "rueckblick": True, "rueckblick_uhr": "18:00"}
    with c.app.state.db.schreiben() as con:
        einstellungen.setzen(con, f"haushalt_nachricht_{pid}", wert | mehr)


@pytest.fixture
def voll(w, attrappen):
    attrappen.heute = SONNTAG
    w.app.state.speicher.leeren()
    with w.app.state.db.schreiben() as con:
        _erledigt(con, _aufgabe(con, faellig=MONTAG), MONTAG, date(2027, 1, 1))
        _aufgabe(con, "Flur", MONTAG)
        _aufgabe(con, "Fenster", date(2027, 1, 4))
        _aufgabe(con, "TÜV", date(2027, 1, 7), art="auto", einheit="jahre")
        _aufgabe(con, "Kims Sache", date(2027, 1, 4), zustaendig=f"person-{KIM}")
    return w


def test_text(voll, attrappen):
    # Bad wieder am 8., Fenster am 4., Biotonne am 4., Ferien ab 5., Elternabend am 6.
    assert woche.text(voll.app.state, ALEX, _um(SONNTAG)).split("\n") == [
        "2 Aufgaben geschafft, 1 liegen geblieben",
        "Nächste Woche: Di Ferien",
        "Do TÜV und 4 weitere",
    ]
    assert woche.text(voll.app.state, KIM, _um(SONNTAG)).endswith("Do TÜV und 5 weitere")
    attrappen.aus.add("ha.example")
    voll.app.state.speicher.leeren()
    assert woche.text(voll.app.state, ALEX, _um(SONNTAG)).split("\n")[1:] == [
        "Nächste Woche: Mo Fenster",
        "Do TÜV und 1 weiterer Punkt",
    ]


def test_einmal_je_woche_und_person(voll, attrappen):
    state = voll.app.state
    assert melder.woche_melden(state, _um(SONNTAG)) == 0  # Vorgabe ist aus
    _einstellen(voll)
    for wann in (_um(SONNTAG, 17, 59), _um(SONNTAG, 21), _um(SONNTAG - timedelta(days=1))):
        assert melder.woche_melden(state, wann) == 0
    assert melder.woche_melden(state, _um(SONNTAG).astimezone(UTC)) == 1
    assert melder.woche_melden(state, _um(SONNTAG, 18, 6)) == 0
    _einstellen(voll, KIM)
    assert melder.woche_melden(state, _um(SONNTAG, 20, 55)) == 1  # nachgeholt, Alex nicht doppelt
    assert melder.woche_melden(state, _um(SONNTAG + woche.WOCHE)) == 2
    n = _nachrichten(attrappen)[0]
    assert n["title"] == "Eure Woche" and n["message"].startswith("2 Aufgaben geschafft")
    assert set(n["data"].values()) == {"http://testserver/haushalt/woche"}


def test_ohne_inhalt_keine_nachricht(w, attrappen):
    attrappen.heute = SONNTAG - timedelta(days=30)
    _einstellen(w)
    assert melder.woche_melden(w.app.state, _um(SONNTAG)) == 0
    assert not _nachrichten(attrappen)


def test_fehler_haelt_andere_nicht_auf(voll, attrappen, monkeypatch):
    _einstellen(voll, ALEX, handy="mobile_app_kaputt")
    _einstellen(voll, KIM)
    pfad = "/api/services/notify/mobile_app_kaputt"
    attrappen.antworten[pfad] = httpx.Response(500)
    monkeypatch.setattr(melder, "haushalt_melden", lambda *a: 1 / 0)
    melder.runde(voll.app.state, _um(SONNTAG))
    assert len(_nachrichten(attrappen)) == 2
    del attrappen.antworten[pfad]
    melder.runde(voll.app.state, _um(SONNTAG, 18, 6))
    assert len(_nachrichten(attrappen)) == 3


def test_ausbleibende_antwort_wird_nicht_wiederholt(voll, attrappen, monkeypatch):
    _einstellen(voll)
    echt = attrappen._ha

    def zu_langsam(r):
        if "/services/notify/" in r.url.path:
            raise httpx.ReadTimeout("langsam", request=r)
        return echt(r)

    monkeypatch.setattr(attrappen, "_ha", zu_langsam)
    for minute in (1, 6):
        melder.woche_melden(voll.app.state, _um(SONNTAG, 18, minute))
    assert len(_nachrichten(attrappen)) == 1


def test_morgens_unabhaengig_vom_rueckblick(voll, attrappen):
    state = voll.app.state
    _einstellen(voll)  # nur der Rückblick
    assert melder.haushalt_melden(state, _um(SONNTAG, 7)) == 0
    with state.db.schreiben() as con:  # so stand es vor dem Rückblick da
        alt = {"handy": "mobile_app_handy", "uhr": "07:00"}
        einstellungen.setzen(con, f"haushalt_nachricht_{KIM}", alt)
    assert melder.haushalt_melden(state, _um(SONNTAG, 7)) == 1
    assert melder.woche_melden(state, _um(SONNTAG)) == 1  # nur Alex
    assert [n["title"] for n in _nachrichten(attrappen)] == ["Heute zu Hause", "Eure Woche"]


def test_nach_der_uhrzeit_eingeschaltet_beginnt_naechste_woche(con):
    def speichern(pid, jetzt):
        haushalt.nachricht_speichern(
            con, pid, "mobile_app_handy", "07:00", jetzt, rueckblick=True, rueckblick_uhr="18:00"
        )
        return haushalt.gemeldet(con, pid, "rueckblick")

    assert speichern(ALEX, _um(SONNTAG, 17)) == ""
    assert speichern(ALEX, _um(MONTAG, 19)) == ""
    assert speichern(ALEX, _um(SONNTAG, 18)) == SONNTAG.isoformat()


def test_einstellen(w, attrappen):
    seite = w.get("/haushalt/nachricht").text
    assert "Sonntags ein Rückblick" in seite and "Stand jetzt" not in seite
    daten = {"handy": "mobile_app_handy", "uhr": "07:00", "morgens": "0", "rueckblick": "1"}
    falsch = w.post("/haushalt/nachricht", data=daten | {"rueckblick_uhr": "25:00"})
    assert falsch.status_code == 422 and 'value="25:00"' in falsch.text
    _neu(w, "Bad putzen", -1)
    daten |= {"rueckblick_uhr": "19:30", "probe": "1"}
    assert w.post("/haushalt/nachricht", data=daten).status_code == 303
    n = _nachrichten(attrappen)[0]
    assert n["title"] == "Eure Woche" and "1 Aufgabe liegen geblieben" in n["message"]
    assert n["data"]["url"] == "http://testserver/haushalt/woche"
    with w.app.state.db.lesen() as con:
        wert = haushalt.nachricht_einstellung(con, ALEX)
    assert (wert["morgens"], wert["rueckblick"], wert["rueckblick_uhr"]) == (False, True, "19:30")
    assert "Stand jetzt" in w.get("/haushalt/nachricht").text
