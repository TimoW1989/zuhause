"""Startseite, Links und die Verbindungen zu anderen Systemen."""

from datetime import date, timedelta

import httpx
import pytest

from app import einstellungen
from app.dienste import homeassistant, immich
from app.dienste.abruf import DienstFehler, Speicher
from app.einstellungen import Verbindung
from app.routes.start import _gruss
from app.web import heute
from tests.attrappen import FOTO, HA, IMMICH, PNG, TOKEN, Attrappen
from tests.conftest import SCHLUESSEL, anmelden, verbinden


def test_startseite_zeigt_nur_gewaehlte_bereiche(c):
    seite = c.get("/").text
    assert "Alex</h1>" in seite and "Link anlegen" in seite
    assert "/teile/" not in seite
    c.post("/einstellungen/bereiche", data={"bereich": "termine"})
    assert "/teile/woche" not in c.get("/").text, "ohne Kalender gibt es nichts zu laden"
    verbinden(c)
    c.post("/einstellungen/bereiche", data={"bereich": "termine"})
    seite = c.get("/").text
    assert "/teile/woche" in seite and "/teile/foto" not in seite


def test_was_fehlt_steht_in_einer_karte(c):
    """Statt vier Kacheln mit „noch nicht verbunden“: eine Liste, und nur für die, die es kann."""
    alle = ["termine", "haushalt", "dokumente", "astro", "energie", "foto", "lernen"]
    c.post("/einstellungen/bereiche", data={"bereich": alle})
    seite = c.get("/").text
    assert seite.count("Noch einzurichten") == 1
    for text in ("Kalender für", "Paperless für", "Standort für", "Sensoren für", "Immich für"):
        assert text in seite
    assert "Einkaufslisten" not in seite, "erst wenn Home Assistant verbunden ist"
    for teil in ("woche", "foto", "astro", "energie", "dokumente"):
        assert f'"/teile/{teil}"' not in seite
    assert '"/teile/lernen"' in seite
    verbinden(c)
    c.post("/einstellungen/bereiche", data={"bereich": alle})
    seite = c.get("/").text
    assert '"/teile/woche"' in seite and '"/teile/foto"' in seite
    assert "Kalender für" not in seite and "Immich für" not in seite
    assert 'href="/haushalt/einkauf">Einkaufslisten auswählen' in seite
    anmelden(c, "Kim")
    seite = c.get("/").text
    assert "Einkaufslisten auswählen" in seite and "Paperless für" not in seite
    assert '"/teile/astro"' not in seite


def test_begruessung_mit_grossem_anfang(c):
    with c.app.state.db.schreiben() as con:
        con.execute("UPDATE person SET name = 'alex' WHERE name = 'Alex'")
    assert ", Alex</h1>" in c.get("/").text


def test_nicht_gefunden_ist_eine_seite(c):
    r = c.get("/gibt/es/nicht")
    assert r.status_code == 404 and "<h1>Nicht gefunden</h1>" in r.text and 'href="/"' in r.text
    r = c.get("/gibt/es/nicht", headers={"HX-Request": "true"})
    assert r.status_code == 404 and "<html" not in r.text
    assert "<html" not in c.get("/teile/gibt-es-nicht").text


def test_auf_geloeschtes_speichern_ist_eine_seite(c):
    c.post("/einstellungen/bereiche", data={"bereich": ["projekte", "finanzen", "dokumente"]})
    c.get("/")
    for pfad in (
        "/finanzen/vertraege/99",
        "/projekte/99/bearbeiten",
        "/projekte/rechnungen/99/bezahlt",
    ):
        r = c.post(pfad, data={})
        assert r.status_code == 404 and "<h1>Nicht gefunden</h1>" in r.text, pfad
        assert "detail" not in r.text and "gibt es nicht mehr" in r.text
        assert f'href="/{pfad.split("/")[1]}"' in r.text  # zurück in den Bereich
    r = c.post("/projekte/x/bearbeiten")
    assert r.status_code == 422 and "<h1>" in r.text
    # Mit htmx lädt die offene Seite neu und sagt, warum
    r = c.post("/finanzen/vertraege/99", headers={"HX-Request": "true"})
    assert r.status_code == 404 and r.headers["hx-refresh"] == "true" and "<html" not in r.text
    assert "gibt es nicht mehr" in c.get("/finanzen").text


def test_gruss():
    stunden = [_gruss(h) for h in (3, 8, 14, 20)]
    assert stunden == ["Hallo", "Guten Morgen", "Guten Tag", "Guten Abend"]


def test_noch_nichts_verbunden(c):
    assert "Noch kein Kalender" in c.get("/teile/woche").text
    assert "Noch nicht verbunden" in c.get("/teile/foto").text
    assert c.get(f"/foto/{FOTO}").status_code == 404


# --- Links -------------------------------------------------------------------------------------


def _links(c):
    with c.app.state.db.lesen() as con:
        return einstellungen.links(con)


def test_links_anlegen_aendern_ordnen_entfernen(c):
    for name, adresse in (("Fotos", "fotos.example:2283"), ("Router", "https://router.example/x")):
        daten = {"name": name, "adresse": adresse, "symbol": "foto"}
        assert c.post("/einstellungen/links", data=daten).status_code == 303
    assert [x.adresse for x in _links(c)] == [
        "http://fotos.example:2283",
        "https://router.example/x",
    ]
    c.post("/einstellungen/links/2/vor")
    c.post("/einstellungen/links/2/vor")
    assert [x.name for x in _links(c)] == ["Router", "Fotos"]
    daten = {"nr": 1, "name": "Bilder", "adresse": "http://b.example", "symbol": "stern"}
    c.post("/einstellungen/links", data=daten)
    assert [x.name for x in _links(c)] == ["Router", "Bilder"]
    c.post("/einstellungen/links/2/entfernen")
    assert [x.name for x in _links(c)] == ["Bilder"]
    assert c.post("/einstellungen/links/1/quatsch").status_code == 404
    assert 'href="http://b.example"' in c.get("/").text


@pytest.mark.parametrize(
    "falsch",
    [
        {"adresse": "javascript:alert(1)"},
        {"adresse": "javascript://x.example/%0aalert(1)"},
        {"adresse": "http://name:geheim@x.example"},
        {"adresse": "http://x.example:99999"},
        {"adresse": "http://x example"},
        {"adresse": ""},
        {"name": " "},
        {"name": "x" * 41},
        {"symbol": "erfunden"},
    ],
)
def test_unbrauchbare_links(c, falsch):
    daten = {"name": "A", "adresse": "http://a.example", "symbol": "haus", **falsch}
    r = c.post("/einstellungen/links", data=daten)
    assert r.status_code == 422 and 'role="alert"' in r.text
    assert _links(c) == []


# --- Verbindungen ------------------------------------------------------------------------------


def test_schluessel_verschluesselt_und_nie_wieder_sichtbar(verbunden, tmp_path):
    for pfad in (
        "/einstellungen/verbindungen/immich",
        "/einstellungen/verbindungen/homeassistant",
        "/einstellungen",
        "/teile/foto",
    ):
        text = verbunden.get(pfad).text
        assert TOKEN not in text
    for datei in tmp_path.glob("zuhause.sqlite3*"):
        roh = datei.read_bytes()
        assert TOKEN.encode() not in roh
    with verbunden.app.state.db.lesen() as con:
        v = einstellungen.verbindung(con, "immich", SCHLUESSEL)
        assert v.schluessel == TOKEN and TOKEN not in repr(v)
        assert einstellungen.verbindung(con, "immich", "y" * 40) is None


def test_gespeicherter_schluessel_geht_nie_an_eine_neue_adresse(verbunden, attrappen):
    attrappen.aufrufe.clear()
    r = verbunden.post(
        "/einstellungen/verbindungen/immich", data={"adresse": "http://fremd.example"}
    )
    assert r.status_code == 422 and "auch den Schlüssel" in r.text
    assert all(a.url.host != "fremd.example" for a in attrappen.aufrufe)
    r = verbunden.post("/einstellungen/verbindungen/immich", data={"adresse": f"{IMMICH}/"})
    assert r.status_code == 303


@pytest.mark.parametrize("dienst", ["homeassistant", "immich"])
def test_falsche_verbindung_wird_nicht_gespeichert(c, attrappen, dienst):
    c.post("/einstellungen/bereiche", data={"bereich": ["termine", "foto"]})
    adresse = {"homeassistant": HA, "immich": IMMICH}[dienst]
    pfad = f"/einstellungen/verbindungen/{dienst}"
    for schluessel in ("", "mit leerzeichen", "ümlaut", "falsch" * 10):
        r = c.post(pfad, data={"adresse": adresse, "schluessel": schluessel})
        assert r.status_code == 422 and 'role="alert"' in r.text
    attrappen.aus = {"ha.example", "immich.example"}
    r = c.post(pfad, data={"adresse": adresse, "schluessel": TOKEN})
    assert r.status_code == 422 and "nicht erreichbar" in r.text
    with c.app.state.db.lesen() as con:
        assert einstellungen.verbindung(con, dienst, SCHLUESSEL) is None


def test_trennen_loescht_den_schluessel(verbunden):
    for dienst in ("immich", "homeassistant"):
        verbunden.post(f"/einstellungen/verbindungen/{dienst}/trennen")
    with verbunden.app.state.db.lesen() as con:
        assert con.execute("SELECT COUNT(*) FROM verbindung").fetchone()[0] == 0
    assert "Noch nicht verbunden" in verbunden.get("/teile/foto").text
    for pfad in ("erfunden", "erfunden/trennen"):
        assert verbunden.post(f"/einstellungen/verbindungen/{pfad}").status_code == 404


def test_kalenderauswahl(verbunden, attrappen):
    with verbunden.app.state.db.lesen() as con:
        assert einstellungen.lesen(con, "kalender_muell") == "calendar.muell"
        assert einstellungen.lesen(con, "kalender") == ["calendar.familie"]
    attrappen.aus = {"ha.example"}
    assert "nicht erreichbar" in verbunden.get("/einstellungen/verbindungen/homeassistant").text
    verbunden.post("/einstellungen/verbindungen/kalender", data={"muell": ""})
    with verbunden.app.state.db.lesen() as con:
        assert einstellungen.lesen(con, "kalender_muell") == "calendar.muell"


# --- Startseite mit allem ----------------------------------------------------------------------


def test_wochenleiste(verbunden, attrappen):
    seite = verbunden.get("/teile/woche").text
    assert seite.count('class="tag') >= 7
    assert "Biotonne rausstellen" in verbunden.get("/teile/anstehend").text
    assert "19:30 Elternabend" in seite and seite.count("Ferien") == 6  # drei Tage, zweimal
    handy = seite[seite.index("woche-handy") :]
    assert "<strong>19:30</strong> Elternabend" in handy and "<strong>Ganzer Tag</strong>" in handy
    anzahl = len(attrappen.aufrufe)
    verbunden.get("/teile/woche")
    assert len(attrappen.aufrufe) == anzahl  # aus dem Zwischenspeicher


def test_foto_bleibt_den_ganzen_tag(verbunden, attrappen):
    assert "Heute vor 6 Jahren" in verbunden.get("/teile/foto").text or heute().day > 28
    bild = verbunden.get(f"/foto/{FOTO}")
    assert (bild.content, bild.headers["content-type"]) == (PNG, "image/png")
    assert verbunden.get(f"/foto/{FOTO.replace('1', '9')}").status_code == 404
    verbunden.app.state.speicher.leeren()  # wie nach einem Neustart
    attrappen.aufrufe.clear()
    assert FOTO in verbunden.get("/teile/foto").text
    assert attrappen.aufrufe == []
    attrappen.aus = {"immich.example"}
    assert verbunden.get(f"/foto/{FOTO}").status_code == 502


def test_ein_ausgefallenes_system_stoert_die_anderen_nicht(verbunden, attrappen):
    verbunden.app.state.speicher.leeren()
    attrappen.aus = {"ha.example"}
    assert verbunden.get("/").status_code == 200
    assert "nicht erreichbar" in verbunden.get("/teile/woche").text
    assert FOTO in verbunden.get("/teile/foto").text


# --- Einzelne Anbindungen ----------------------------------------------------------------------

V_HA, V_IMMICH = Verbindung("homeassistant", HA, TOKEN), Verbindung("immich", IMMICH, TOKEN)
TAG = date(2026, 3, 28)  # die Nacht darauf wird die Uhr umgestellt


def test_termine_ueber_die_zeitumstellung():
    a = Attrappen(TAG)
    t = homeassistant.termine(V_HA, ["calendar.muell", "calendar.familie"], TAG, 7, a)
    assert (t[0].titel, t[0].tag) == ("Biotonne", TAG + timedelta(days=1))
    assert dict(a.aufrufe[0].url.params) == {
        "start": "2026-03-28T00:00:00+01:00",
        "end": "2026-04-04T00:00:00+02:00",
    }
    abend = next(x for x in t if x.titel == "Elternabend")
    assert abend.uhrzeit == "20:30"  # 19:30 Uhr Winterzeit


@pytest.mark.parametrize(
    ("pfad", "antwort"),
    [
        ("/api/calendars/calendar.muell", httpx.Response(200, json=[{"start": {}}])),
        ("/api/calendars/calendar.muell", httpx.Response(200, text="<html>")),
        ("/api/calendars/calendar.muell", httpx.Response(302, headers={"location": "http://x"})),
        ("/api/calendars/calendar.muell", httpx.Response(403)),
    ],
)
def test_unerwartete_antworten_von_home_assistant(pfad, antwort):
    a = Attrappen()
    a.antworten[pfad] = antwort
    with pytest.raises(DienstFehler):
        homeassistant.termine(V_HA, ["calendar.muell"], TAG, 7, a)
    assert len(a.aufrufe) == 1  # Umleitungen werden nicht verfolgt


def test_kalenderliste_eines_anderen_servers():
    a = Attrappen()
    a.antworten["/api/calendars"] = httpx.Response(200, json=["x"])
    with pytest.raises(DienstFehler, match="antwortet nicht Home Assistant"):
        homeassistant.kalender(V_HA, a)


def test_foto_erinnerung_sonst_zufall():
    a = Attrappen(TAG)
    assert immich.foto_des_tages(V_IMMICH, TAG, a).text == "Heute vor 6 Jahren"
    assert immich.foto_des_tages(V_IMMICH, TAG.replace(day=27), a).text.startswith("Aufgenommen")
    a.erinnerungen = False
    assert immich.foto_des_tages(V_IMMICH, TAG, a).kennung == FOTO


@pytest.mark.parametrize(
    ("pfad", "antwort", "text"),
    [
        ("/api/memories", httpx.Response(200, json=[]), "noch keine Fotos"),
        ("/api/memories", httpx.Response(200, json=[{}]), "anders als erwartet"),
        ("/api/memories", httpx.Response(403), "memory.read"),
        ("/api/memories", httpx.Response(500), "HTTP 500"),
    ],
)
def test_unerwartete_antworten_von_immich(pfad, antwort, text):
    a = Attrappen()
    a.antworten = {pfad: antwort, "/api/search/random": httpx.Response(200, json=[])}
    with pytest.raises(DienstFehler, match=text):
        immich.foto_des_tages(V_IMMICH, TAG, a)


def test_nur_bilder_werden_durchgereicht():
    a = Attrappen()
    a.antworten[f"/api/assets/{FOTO}/thumbnail"] = httpx.Response(200, html="<script></script>")
    with pytest.raises(DienstFehler):
        immich.bild(V_IMMICH, FOTO, a)


def test_speicher_merkt_sich_auch_fehler():
    uhr, aufrufe = [0.0], []
    s = Speicher(lambda: uhr[0])

    def laden():
        aufrufe.append(1)
        raise DienstFehler("aus")

    for zeit in (1.0, 20.0, 40.0):
        uhr[0] = zeit
        with pytest.raises(DienstFehler):
            s.holen("x", 600, laden)
    assert len(aufrufe) == 2


# --- Stand der Verbindungen --------------------------------------------------------------------


def _stand(c, dienst):
    return c.get(f"/einstellungen/verbindungen/{dienst}/stand").text


def test_verbindungen_zeigen_den_echten_stand(verbunden, attrappen):
    seite = verbunden.get("/einstellungen/verbindungen").text
    assert "/verbindungen/immich/stand" in seite and ">verbunden<" not in seite
    assert ">verbunden<" in _stand(verbunden, "immich")
    assert ">verbunden<" in _stand(verbunden, "homeassistant")
    assert "nicht verbunden" in _stand(verbunden, "paperless")
    verbunden.app.state.speicher.leeren()
    attrappen.aus.add("immich.example")
    attrappen.antworten["/api/calendars"] = httpx.Response(401)
    assert "antwortet nicht" in _stand(verbunden, "immich")
    assert "Schlüssel abgelehnt" in _stand(verbunden, "homeassistant")
    assert verbunden.get("/einstellungen/verbindungen").status_code == 200
    assert verbunden.get("/einstellungen/verbindungen/erfunden/stand").status_code == 404
    anmelden(verbunden, "Kim")
    assert verbunden.get("/einstellungen/verbindungen/immich/stand").status_code == 403


def test_seite_fragt_nur_kurz(verbunden, attrappen, monkeypatch):
    zeiten = []

    def _antwort(r, echt=attrappen._antwort):
        zeiten.append(r.extensions["timeout"]["read"])
        return echt(r)

    attrappen.handler = _antwort
    verbunden.get("/einstellungen/verbindungen/homeassistant")
    _stand(verbunden, "immich")
    assert zeiten and max(zeiten) <= 3


def test_trennen_fragt_nach(verbunden):
    seite = verbunden.get("/einstellungen/verbindungen/immich").text
    assert "formaction" not in seite and seite.count("Jetzt trennen") == 1
    assert seite.index("werden gelöscht") < seite.index("Jetzt trennen")


def test_so_faengst_du_an(c):
    c.post("/einstellungen/bereiche", data={"bereich": ["haushalt", "essen"]})
    seite = c.get("/").text
    assert (
        "So fängst du an" in seite and "/haushalt/vorschlaege" in seite and "/essen/holen" in seite
    )
    assert "/finanzen/vertraege" not in seite
    c.post("/haushalt/neu", data={"name": "Fegen", "faellig": "2027-03-10"})
    assert "So fängst du an" not in c.get("/").text


def test_start_bringt_den_stil_der_haushaltskarte_gleich_mit(c):
    """Käme er erst mit der Karte, erschiene sie kurz ohne Formatierung."""
    c.post("/einstellungen/bereiche", data={"bereich": ["haushalt"]})
    stil = "/static/css/haushalt.css"
    assert stil in c.get("/").text.split("</head>")[0]
    assert stil not in c.get("/teile/haushalt").text
