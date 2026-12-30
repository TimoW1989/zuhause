"""Auswahl des Sprachmodells: Dropdown, Nachfolger, Preisänderung und Ersteinrichtung."""

import copy
import re
from datetime import date

import httpx
import pytest

from app import einstellungen, ki, modellwahl
from app.dienste import sprachmodell
from app.dienste.abruf import DienstFehler
from app.dienste.sprachmodell import Preis
from app.einstellungen import Verbindung
from tests.attrappen import MODELL, OPENROUTER, TOKEN, Attrappen
from tests.lernhilfe import fragen, lesen, modell_verbinden

TAG = date(2026, 12, 30)
SEITE = "/einstellungen/verbindungen"
WECHSELN = f"{SEITE}/sprachmodell/wechseln"
HAIKU, SONNET, OPUS = (f"~anthropic/claude-{x}-latest" for x in ("haiku", "sonnet", "opus"))
ALT = "anthropic/claude-haiku-4.5"
NEU = "anthropic/claude-haiku-5.5"


@pytest.fixture
def liste(attrappen):
    return sprachmodell.modelle(Verbindung("sprachmodell", OPENROUTER, ""), attrappen)


def _kennungen(f):
    return [k for _, zeilen in f.gruppen for k, _ in zeilen]


def _gewaehlt(html):
    """Aufgabe → was im Dropdown ausgewählt ist."""
    aus = {}
    for name, inhalt in re.findall(
        r'<select id="sprachmodell-(\w+)".*?>(.*?)</select>', html, re.S
    ):
        (aus[name],) = re.findall(r'<option value="([^"]*)" selected', inhalt)
    return aus


def _benutzt(c):
    return lesen(c, modellwahl.benutzt)


# --- Liste lesen -------------------------------------------------------------------------------


def test_liste_nennt_faehigkeiten_und_ziele(liste):
    m = liste[HAIKU]
    assert m.ziel == NEU and m.bilder and m.werkzeuge and m.preis.suche == 0.01
    assert liste[NEU].name == "Claude Haiku 5.5"
    assert liste["google/gemini-3.7-flash"].ablauf == date(2027, 1, 28)
    assert liste["z-ai/glm-5.3"].bilder is False
    assert liste["~unbiased/pareto-latest"].preis is None  # negativ heißt „je nachdem“


def test_fremde_liste_wird_geprueft_und_begrenzt():
    a = Attrappen()
    a.modellliste = {
        "data": [
            {"id": "gut/eins", "name": "Wer: <b>\u202eEins\n" + "x" * 500, "expiration_date": 5},
            {"id": "gut/zwei", "architecture": [], "pricing": "x", "alias_target": {"slug": 1}},
            {"id": "mit leer"},
            {"id": "x" * 121},
            {"id": 5},
            {"id": ""},
            "kein Eintrag",
        ]
        + [{"id": f"viele/{i}"} for i in range(5000)]
    }
    v = Verbindung("sprachmodell", OPENROUTER, "")
    m = sprachmodell.modelle(v, a)
    assert list(m)[:3] == ["gut/eins", "gut/zwei", "viele/0"] and len(m) < 3000
    assert m["gut/eins"].name.startswith("<b> Eins x") and len(m["gut/eins"].name) <= 60
    assert m["gut/eins"].ablauf is None and m["gut/zwei"].name == "gut/zwei"
    assert m["gut/zwei"].bilder is None and m["gut/zwei"].ziel == ""
    for falsch in ({"data": 5}, {}):
        a.modellliste = falsch
        assert sprachmodell.modelle(v, a) == {}
    a.antworten["/api/v1/models"] = httpx.Response(200, text="[" * 200_000)
    with pytest.raises(DienstFehler):
        sprachmodell.modelle(v, a)


# --- Auswahl -----------------------------------------------------------------------------------


@pytest.mark.parametrize("aufgabe", modellwahl.AUFGABEN)
def test_auswahl_ist_kurz_passend_und_sortiert(liste, aufgabe):
    a, f = modellwahl.AUFGABEN[aufgabe], modellwahl.feld(aufgabe, liste, TAG)
    assert a.empfohlen in a.reihen and set(a.reihen) <= set(modellwahl.REIHEN)
    assert f.gewaehlt == a.empfohlen
    ((_, zeilen),) = f.gruppen
    neueste = dict(zeilen)
    assert len({t.split(",")[0] for t in neueste.values()}) == len(neueste), "keines doppelt"
    assert 3 <= len(neueste) <= 6 and set(neueste) == set(a.reihen)
    assert "(empfohlen)" in neueste[a.empfohlen]
    assert not any("unbekannt" in t for t in neueste.values())
    betraege = [modellwahl.betrag(aufgabe, liste[k].preis) for k in neueste]
    assert betraege == sorted(betraege)
    for k in _kennungen(f):
        assert ":" not in k
        if a.braucht:
            assert getattr(liste[k], a.braucht)


def test_nur_was_die_liste_fuehrt_und_die_aufgabe_kann(attrappen):
    eintraege = {m["id"]: m for m in attrappen.modellliste["data"]}
    attrappen.modellliste["data"].remove(eintraege["~openai/gpt-luna-latest"])
    eintraege[HAIKU]["architecture"]["input_modalities"] = ["text"]
    eintraege["z-ai/glm-5.3-flash"]["expiration_date"] = "2027-02-01"
    m = sprachmodell.modelle(Verbindung("sprachmodell", OPENROUTER, ""), attrappen)
    f = modellwahl.feld("modell", m, TAG)
    k = _kennungen(f)
    assert "~openai/gpt-luna-latest" not in k and HAIKU not in k
    assert "~z-ai/glm-flash-latest" in k and "z-ai/glm-5.3-flash" not in k
    assert f.gewaehlt == "~z-ai/glm-flash-latest"  # die Empfehlung passt gerade nicht


def test_gewaehltes_bleibt_in_der_auswahl(liste):
    f = modellwahl.feld("lektion", liste, TAG, "eigen/modell:nitro")
    ((titel, zeilen), *_) = f.gruppen
    assert titel == "Bisher gewählt" and [k for k, _ in zeilen] == ["eigen/modell:nitro"]
    assert f.gewaehlt == "eigen/modell:nitro"
    ohne = modellwahl.feld("lektion", {}, TAG, ALT)
    assert ohne.gewaehlt == ALT and HAIKU in _kennungen(ohne)
    assert "Preis" not in str(ohne.gruppen)


def test_kosten_in_alltagssprache():
    assert modellwahl.kosten("lektion", None) == "Preis unbekannt"
    assert modellwahl.kosten("lektion", Preis(0, 0, None)) == "kostenlos"
    assert modellwahl.kosten("lektion", Preis(2e-6, 1e-5, None)) == "etwa 0,04 $ je Lektion"
    assert modellwahl.kosten("lektion", Preis(1e-7, 5e-7, None)) == "100 Lektionen etwa 0,20 $"
    assert modellwahl.kosten("lektion", Preis(1e-10, 0, None)) == "100 Lektionen unter 0,01 $"
    assert modellwahl.kosten("sammeln", Preis(1e-7, 5e-7, None)) == "Preis unbekannt"


def test_vergleich_in_derselben_einheit():
    klein, gross = Preis(1e-7, 5e-7, None), Preis(2e-6, 1e-5, None)
    beide = ("100 Lektionen etwa 0,20 $", "100 Lektionen etwa 4,00 $")
    assert modellwahl.vergleich("lektion", klein, gross) == beide
    assert modellwahl.vergleich("lektion", gross, gross)[0] == "etwa 0,04 $ je Lektion"


# --- Nachfolger und Hinweise -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kennung", "neu"),
    [
        (ALT, NEU),
        ("anthropic/claude-3.5-haiku", NEU),  # steht nicht mehr in der Liste
        ("google/gemini-3.7-flash", "google/gemini-helium"),
        ("openai/gpt-6.1-sol", "openai/gpt-6.2-sol"),
        ("deepseek/deepseek-v4-flash-0731", "deepseek/deepseek-v4.1-flash-1214"),
        ("z-ai/glm-5.3", "z-ai/glm-5.4"),
        (NEU, None),
        (HAIKU, None),
        ("openai/gpt-6.2-sol-pro", None),  # eine andere Reihe
        ("anthropic/claude-opus-5.6:batch", None),
        ("mistralai/mistral-5-flash", None),
        ("fremd/claude-haiku-4.5", None),
    ],
)
def test_nachfolger_nur_aus_derselben_reihe(liste, kennung, neu):
    m = modellwahl.nachfolger(liste, kennung, ["lektion"], TAG)
    assert (m.kennung if m else None) == neu


def test_nachfolger_muss_die_aufgabe_koennen(liste):
    ohne = liste | {NEU: sprachmodell.Modell(NEU, "x", bilder=False, erschienen=9e9)}
    assert modellwahl.nachfolger(ohne, ALT, ["modell"], TAG) is None
    assert modellwahl.nachfolger(ohne, ALT, ["lektion"], TAG).kennung == NEU


def test_hinweise(liste):
    def h(kennung, aufgaben=("lektion",), gemerkt=None, tag=TAG):
        return modellwahl.hinweise(liste, {kennung: list(aufgaben)}, gemerkt or {}, tag)

    assert h(HAIKU) == h(NEU) == h("@preset/eigenes") == []
    assert modellwahl.hinweise({}, {"weg/x": ["lektion"]}, {}, TAG) == []
    (neuer,) = h(ALT, ("modell", "lektion"))
    assert neuer.nachfolger.kennung == NEU and "Rezepte lesen, Lektionen" in neuer.titel
    assert "bisher 100 Rezepte etwa 0,98 $, dann 100 Rezepte etwa 0,10 $" in " ".join(neuer.saetze)
    (ende,) = h("mistralai/codestral-2508", tag=date(2026, 12, 1))
    assert "31.12.2026" in ende.saetze[0] and "unten ein anderes" in ende.saetze[1]
    assert "War nur bis" in h("mistralai/codestral-2508", tag=date(2027, 1, 1))[0].saetze[0]
    assert "führt dieses Modell nicht mehr" in h("weg/x")[0].saetze[0]
    assert "keine Fotos" in h("z-ai/glm-5.3", ("modell",))[0].saetze[0]


@pytest.mark.parametrize(
    ("faktor", "wort"), [(1, ""), (0.9, ""), (0.5, "teurer"), (2, "günstiger"), (1.1, "")]
)
def test_preisaenderung_nur_wenn_spuerbar(liste, faktor, wort):
    p = liste[SONNET].preis
    gemerkt = {SONNET: [p.ein * faktor, p.aus * faktor, p.suche]}
    h = modellwahl.hinweise(liste, {SONNET: ["lektion"]}, gemerkt, TAG)
    assert bool(h) == bool(wort)
    if wort:
        assert f"{wort} geworden" in h[0].saetze[0] and h[0].preis_geaendert
        assert h[0].nachfolger is None and "Grenze im Monat" in h[0].saetze[0]


# --- Ersteinrichtung ---------------------------------------------------------------------------


def test_erste_einrichtung_braucht_nur_den_schluessel(an, attrappen):
    seite = an.get(SEITE).text
    empfohlen = {k: a.empfohlen for k, a in modellwahl.AUFGABEN.items()}
    assert _gewaehlt(seite) == empfohlen
    # Die Liste ist öffentlich, und einmal holen genügt
    an.get(SEITE)
    (r,) = attrappen.aufrufe
    assert r.url == f"{OPENROUTER}/models" and "authorization" not in r.headers
    daten = {"adresse": OPENROUTER, "schluessel": TOKEN} | empfohlen
    assert an.post(f"{SEITE}/sprachmodell", data=daten).status_code == 303
    assert len(fragen(attrappen)) == 1
    assert _benutzt(an) == {HAIKU: ["modell", "sammeln"], OPUS: ["planen"], SONNET: ["lektion"]}
    seite = an.get(SEITE).text
    assert _gewaehlt(seite) == empfohlen and TOKEN not in seite
    assert (
        "Claude Haiku: gerade Claude Haiku 5.5, 100 Rezepte" in seite
        and "modellhinweis" not in seite
    )


@pytest.mark.parametrize(
    ("anders", "antwort", "text"),
    [
        ({"schluessel": "falsch"}, None, "lehnt den Schlüssel ab. Bitte noch einmal"),
        ({}, httpx.Response(402), "Guthaben beim Anbieter reicht nicht aus. Bitte dort aufladen"),
        ({"modell": "gibt/es-nicht"}, httpx.Response(404), "„gibt/es-nicht“ kennt der Anbieter"),
        ({"lektion": "gibt/es-nicht"}, None, "„gibt/es-nicht“ kennt der Anbieter nicht"),
        ({"planen": "anderes"}, None, "Lernplan schreiben: Bitte die Kennung"),
        ({"modell": "anderes", "modell_anderes": "mit leer"}, None, "Rezepte lesen: Dieser"),
    ],
)
def test_pruefung_sagt_was_nicht_stimmt(an, attrappen, anders, antwort, text):
    if antwort:
        attrappen.modell_antworten = [antwort] * 2  # nach 404 folgt ein zweiter Versuch
    daten = {"modell": HAIKU, "sammeln": HAIKU, "planen": SONNET, "lektion": OPUS} | anders
    r = modell_verbinden(an, OPENROUTER, **daten)
    assert r.status_code == 422 and text in r.text and _benutzt(an) == {}
    erwartet = {k: daten[k] for k in modellwahl.AUFGABEN}
    assert _gewaehlt(r.text) == erwartet  # nichts muss noch einmal ausgewählt werden
    if "modell_anderes" in anders:
        assert 'value="mit leer"' in r.text


def test_anderes_modell_nimmt_jede_kennung(an):
    eigen = "mistralai/mistral-5-flash:nitro"
    r = modell_verbinden(an, OPENROUTER, lektion="anderes", lektion_anderes=f" {eigen} ")
    assert r.status_code == 303 and _benutzt(an)[eigen] == ["lektion"]
    seite = an.get(SEITE).text
    assert _gewaehlt(seite)["lektion"] == eigen and "Mistral 5 Flash, 100 Lektionen" not in seite
    # Ohne „Anderes Modell“ zählt das Textfeld nicht
    modell_verbinden(an, OPENROUTER, lektion=SONNET, lektion_anderes=eigen)
    assert _benutzt(an)[SONNET] == ["lektion"]


# --- Bestand -----------------------------------------------------------------------------------


def _bestand(c, modell, rollen=None):
    """So hat die Version vor dem Dropdown gespeichert."""
    assert modell_verbinden(c, OPENROUTER).status_code == 303
    with c.app.state.db.schreiben() as con:
        einstellungen.setzen(con, "sprachmodell_modell", modell)
        einstellungen.setzen(con, "sprachmodell_rollen", rollen or {})
        con.execute("DELETE FROM einstellung WHERE schluessel = 'sprachmodell_preise'")
    c.app.state.speicher.leeren()


def test_ein_modell_fuer_alles_gilt_weiter(an):
    _bestand(an, NEU)
    assert _gewaehlt(an.get(SEITE).text) == dict.fromkeys(modellwahl.AUFGABEN, NEU)
    _bestand(an, "eigen/modell", {"planen": OPUS})
    g = _gewaehlt(an.get(SEITE).text)
    assert g["planen"] == OPUS and g["modell"] == g["lektion"] == "eigen/modell"


def test_liste_nicht_erreichbar(an, attrappen):
    _bestand(an, "eigen/modell", {"planen": ALT})
    attrappen.antworten["/api/v1/models"] = httpx.Response(500)
    seite = an.get(SEITE).text
    assert "Modellliste ist gerade nicht erreichbar" in seite and "modellhinweis" not in seite
    g = _gewaehlt(seite)
    assert g["planen"] == ALT and g["modell"] == "eigen/modell"
    daten = {"adresse": OPENROUTER, "schluessel": ""} | g | {"lektion": SONNET}
    assert an.post(f"{SEITE}/sprachmodell", data=daten).status_code == 303
    assert _benutzt(an)[ALT] == ["planen"] and _benutzt(an)[SONNET] == ["lektion"]


def test_getrennt_und_neu_verbunden_behaelt_die_auswahl(an):
    _bestand(an, NEU, {"planen": SONNET})
    an.post(f"{SEITE}/sprachmodell/trennen")
    g = _gewaehlt(an.get(SEITE).text)
    assert g["modell"] == g["lektion"] == NEU and g["planen"] == SONNET


# --- Wechseln ----------------------------------------------------------------------------------


def test_wechseln_nur_auf_knopfdruck_und_ueberall(an, attrappen):
    _bestand(an, ALT, {"planen": OPUS, "lektion": ALT})
    attrappen.aufrufe.clear()
    seite = an.get(SEITE).text
    assert seite.count("Auf Claude Haiku 5.5 wechseln") == 1 and ALT in _benutzt(an)
    for falsch in (OPUS, "boese/modell", ""):
        an.post(WECHSELN, data={"von": ALT, "auf": falsch})
        an.post(WECHSELN, data={"von": OPUS, "auf": falsch})
    assert ALT in _benutzt(an)
    an.post(WECHSELN, data={"von": ALT, "auf": NEU})
    assert _benutzt(an) == {NEU: ["modell", "sammeln", "lektion"], OPUS: ["planen"]}
    assert lesen(an, ki.modelle) == {"planen": OPUS, "lektion": NEU}
    seite = an.get(SEITE).text
    assert "Gewechselt auf Claude Haiku 5.5" in seite and "modellhinweis" not in seite
    assert fragen(attrappen) == []  # kostet nichts


def test_reihe_wird_teurer(an, attrappen):
    assert modell_verbinden(an, OPENROUTER, modell=HAIKU).status_code == 303
    attrappen.modellliste = copy.deepcopy(attrappen.modellliste)
    m = next(m for m in attrappen.modellliste["data"] if m["id"] == HAIKU)
    m["pricing"] |= {"prompt": "0.000001", "completion": "0.000005"}
    an.app.state.speicher.leeren()
    assert "teurer geworden" in an.get(SEITE).text
    # Noch einmal speichern ändert daran nichts, der Knopf schon
    modell_verbinden(an, OPENROUTER, modell=HAIKU)
    assert "teurer geworden" in an.get(SEITE).text
    an.post(WECHSELN, data={"von": HAIKU})
    assert "teurer geworden" not in an.get(SEITE).text and HAIKU in _benutzt(an)


def test_wechseln_nur_fuer_verwalter(an):
    _bestand(an, ALT)
    with an.app.state.db.schreiben() as con:
        con.execute("UPDATE person SET verwalter = 0 WHERE id = 1")
    assert an.post(WECHSELN, data={"von": ALT, "auf": NEU}).status_code == 403
    assert ALT in _benutzt(an)


# --- Andere Anbieter ---------------------------------------------------------------------------


def test_anderer_anbieter_mit_textfeldern(an, attrappen):
    seite = an.get(SEITE, params={"anbieter": "anderer"}).text
    assert "<select" not in seite and 'name="lektion"' in seite and attrappen.aufrufe == []
    assert modell_verbinden(an).status_code == 303
    seite = an.get(SEITE).text
    assert "<select" not in seite and 'value="beispiel/klein"' in seite and MODELL in seite
    # Zu OpenRouter: Empfehlungen, und der alte Schlüssel geht nicht mit
    attrappen.aufrufe.clear()
    seite = an.get(SEITE, params={"anbieter": "openrouter"}).text
    assert _gewaehlt(seite)["modell"] == HAIKU and "beispiel/klein" not in seite
    assert "bisherige Verbindung gilt weiter" in seite
    assert all("authorization" not in r.headers for r in attrappen.aufrufe)


def test_anderer_anbieter_mit_modellliste(an, attrappen):
    modelle = {"data": [{"id": "klein:latest"}, {"id": '"><script>x</script>'}]}
    attrappen.antworten["/api/v1/models"] = httpx.Response(200, json=modelle)
    r = modell_verbinden(an, modell="klein", lektion="fehlt")
    assert r.status_code == 422 and "Er nennt zum Beispiel: klein:latest" in r.text
    assert modell_verbinden(an, modell="klein", lektion="klein").status_code == 303
    seite = an.get(SEITE).text
    assert '<option value="klein:latest">' in seite and "<script>x" not in seite
    assert 'list="sprachmodell-liste"' in seite and "modellhinweis" not in seite


def test_fremde_namen_sind_maskiert(an, attrappen):
    for m in attrappen.modellliste["data"]:
        m["name"] = "<img src=x>"
    _bestand(an, ALT)
    seite = an.get(SEITE).text
    assert "<img src=x>" not in seite and "&lt;img src=x&gt;" in seite
