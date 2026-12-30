"""Was Bereiche verbindet: ein Dokument weiterverwenden, Liegengebliebenes, Menü, Rückfragen."""

import io
import zipfile
from dataclasses import replace
from datetime import date, timedelta

from app import anstehend, haushalt
from app import dokumente as d
from app import projekte as pr
from app.web import heute, menue
from tests.attrappe_paperless import PAPERLESS
from tests.attrappen import TOKEN
from tests.test_menue import _bausteine

ALLE = ["dokumente", "projekte", "haushalt", "finanzen"]


def _beleg(c, **mehr):
    c.post("/einstellungen/bereiche", data={"bereich": ALLE})
    with c.app.state.db.schreiben() as con:
        werte = {"betrag": 123450, **mehr}
        d.speichern(
            con, d.Eintrag(7, "Rechnung Bad", "Badwerk Beispiel", date(2026, 3, 2), "haus", **werte)
        )
        pid = pr.anlegen(con, "Bad renovieren")
        con.execute("UPDATE projekte_projekt SET stand = 'laeuft' WHERE id = ?", (pid,))
        pr.anlegen(con, "Hochbeet")  # nur eine Idee, taucht nicht auf
    return pid


def test_dokument_bietet_die_anderen_bereiche_an(c):
    pid = _beleg(c)
    seite = c.get("/dokumente/7").text
    assert f'href="/projekte/{pid}/rechnungen/neu?dokument=7"' in seite
    assert f'href="/projekte/{pid}/angebote/neu?dokument=7"' in seite
    assert 'href="/haushalt/geraete/neu?dokument=7"' in seite
    assert 'href="/finanzen/vertraege/neu?dokument=7"' in seite
    assert "Projekt Hochbeet" not in seite
    c.post("/einstellungen/bereiche", data={"bereich": ["dokumente", "haushalt"]})
    seite = c.get("/dokumente/7").text
    assert "geraete/neu?dokument=7" in seite and "/projekte/" not in seite
    assert "vertraege/neu" not in seite


def test_neues_dokument_bietet_noch_nichts_an(c):
    _beleg(c)
    assert "Übernehmen in" not in c.get("/dokumente/8").text


def test_rechnung_aus_dokument(c):
    pid = _beleg(c)
    seite = c.get(f"/projekte/{pid}/rechnungen/neu?dokument=7").text
    assert 'value="Badwerk Beispiel"' in seite and 'value="1234,50"' in seite
    assert 'value="2026-03-02"' in seite and 'value="/dokumente/7"' in seite
    daten = {"firma": "Badwerk Beispiel", "betrag": "1234,50", "datum": "2026-03-02"}
    r = c.post(f"/projekte/{pid}/rechnungen/neu", data={**daten, "link": "/dokumente/7"})
    assert r.status_code == 303
    assert 'href="/dokumente/7"' in c.get("/projekte/rechnungen/1").text
    angebot = c.get(f"/projekte/{pid}/angebote/neu?dokument=7").text
    assert 'value="Badwerk Beispiel"' in angebot and 'value="1234,50"' in angebot


def test_geraet_aus_dokument(c):
    _beleg(c, betrag=None)
    seite = c.get("/haushalt/geraete/neu?dokument=7").text
    assert 'value="Rechnung Bad"' in seite and 'value="2026-03-02"' in seite
    daten = {"art": "geraet", "name": "Waschmaschine", "kauf": "2026-03-02"}
    r = c.post("/haushalt/geraete/neu", data={**daten, "link": "/dokumente/7"})
    assert r.status_code == 303
    seite = c.get(r.headers["location"]).text
    assert 'href="/dokumente/7"' in seite and "Garantie bis" in seite
    for link in ("//fremd.example", "/a\\b", "javascript:alert(1)"):
        r = c.post("/haushalt/geraete/neu", data={**daten, "link": link})
        assert r.status_code == 422, link


def test_vertrag_aus_dokument(c):
    _beleg(c)
    seite = c.get("/finanzen/vertraege/neu?dokument=7").text
    assert 'value="Rechnung Bad"' in seite and 'value="1234,50"' in seite
    assert 'name="anbieter" type="text" value="Badwerk Beispiel"' in seite
    assert 'value="/dokumente/7"' in seite


def test_versicherung_aus_dokument(c, attrappen):
    """Paperless nennt im Text den Jahresbeitrag, der Bereich die Gruppe."""
    _beleg(c)
    c.post(
        "/einstellungen/verbindungen/paperless", data={"adresse": PAPERLESS, "schluessel": TOKEN}
    )
    absender, titel = "Musterschutz Versicherung", "Beitragsrechnung Hausrat"
    bis = heute() + timedelta(days=20)
    with c.app.state.db.schreiben() as con:
        e = d.Eintrag(2, titel, absender, heute(), "versicherung", betrag=12640, frist=bis)
        d.speichern(con, replace(e, art="zahlen"))
    seite = c.get("/finanzen/vertraege/neu?dokument=2").text
    assert f'value="{titel}"' in seite and f'value="{absender}"' in seite
    assert '<option value="versicherung" selected>' in seite
    assert '<option value="jahr" selected>' in seite and f'value="{bis}"' in seite


def _offene_frist(c, **mehr):
    pid = _beleg(c, frist=heute() + timedelta(days=5), art="zahlen", **mehr)
    daten = {"firma": "Badwerk Beispiel", "betrag": "1234,50", "datum": "2026-03-02"}
    return pid, {**daten, "link": "/dokumente/7", "ueberweisung": "1"}


def _dokument(c):
    with c.app.state.db.lesen() as con:
        return d.eintrag(con, 7)


def _bezahlt(c):
    with c.app.state.db.lesen() as con:
        return [r.bezahlt for r in pr.alle(con, pr.Rechnung)]


def _steht_an(c):
    with c.app.state.db.lesen() as con:
        return [p.titel for p in anstehend.alle(con, heute(), ALLE)]


def test_rechnung_uebernimmt_frist_und_bezahlen_erledigt_beides(c):
    pid, daten = _offene_frist(c)
    bis = (heute() + timedelta(days=5)).isoformat()
    seite = c.get(f"/projekte/{pid}/rechnungen/neu?dokument=7").text
    assert f'name="faellig" type="date" value="{bis}"' in seite
    c.post(f"/projekte/{pid}/rechnungen/neu", data={**daten, "faellig": bis})
    assert _steht_an(c) == ["Zahlen: Rechnung Bad"], "nicht zweimal dasselbe"
    assert _dokument(c).erledigt is None
    c.post("/projekte/rechnungen/1/bezahlt")
    assert _dokument(c).erledigt and _steht_an(c) == []


def test_als_bezahlt_eingetragene_rechnung_erledigt_die_frist(c):
    pid, daten = _offene_frist(c)
    heute_ = heute().isoformat()
    c.post(f"/projekte/{pid}/rechnungen/neu", data={**daten, "bezahlt": heute_})
    assert _dokument(c).erledigt == heute_
    c.post("/projekte/rechnungen/1", data={**daten, "bezahlt": ""})  # war ein Irrtum
    assert _bezahlt(c) == [None] and _dokument(c).erledigt is None


def test_andere_fristen_bleiben_beim_bezahlen(c):
    pid, daten = _offene_frist(c)
    with c.app.state.db.schreiben() as con:
        d.speichern(con, replace(d.eintrag(con, 7), art="widerspruch"))
    c.post(f"/projekte/{pid}/rechnungen/neu", data=daten)
    c.post("/projekte/rechnungen/1/bezahlt")
    assert _dokument(c).erledigt is None
    c.post("/dokumente/7/erledigt")
    assert _dokument(c).erledigt


def test_erledigte_zahlfrist_bezahlt_die_rechnung_im_projekt(c):
    pid, daten = _offene_frist(c)
    c.post(f"/projekte/{pid}/rechnungen/neu", data=daten)
    r = c.post("/dokumente/7/erledigt")
    assert _bezahlt(c) == [heute()]
    assert "„Bad renovieren“ ist als bezahlt eingetragen" in c.get(r.headers["location"]).text


def test_auch_vom_start_aus_wird_die_zweite_wirkung_gesagt(c):
    pid, daten = _offene_frist(c)
    c.post(f"/projekte/{pid}/rechnungen/neu", data=daten)
    r = c.post("/dokumente/7/erledigt", headers={"HX-Request": "true"})
    assert r.headers["HX-Refresh"] == "true" and _bezahlt(c) == [heute()]
    assert "als bezahlt eingetragen" in c.get("/dokumente").text


def test_bei_zwei_offenen_rechnungen_entscheidet_ein_mensch(c):
    pid, daten = _offene_frist(c)
    for _ in range(2):
        c.post(f"/projekte/{pid}/rechnungen/neu", data=daten)
    c.post("/dokumente/7/erledigt")
    assert _bezahlt(c) == [None, None]


def test_zugeordnetes_projekt_steht_vorn_auch_als_idee(c):
    pid = _beleg(c)
    with c.app.state.db.schreiben() as con:
        idee = next(p.id for p in pr.alle(con, pr.Projekt) if p.name == "Hochbeet")
        pr.unterlage_merken(con, idee, "/dokumente/7", "rechnung", "Badwerk", None)
    seite = c.get("/dokumente/7").text
    vorn, eigenes = seite.index("Ein anderes Projekt"), seite.index("Projekt Hochbeet")
    assert eigenes < vorn < seite.index("Projekt Bad renovieren")
    assert f"/projekte/{pid}/rechnungen/neu?dokument=7" in seite
    # Auch von der Projektseite führt ein Weg dorthin, solange es keine Rechnung gibt
    weg = f"/projekte/{idee}/rechnungen/neu"
    assert f'href="{weg}?dokument=7"' in c.get(f"/projekte/{idee}").text
    daten = {"firma": "Badwerk", "betrag": "5", "datum": "2026-03-02", "link": "/dokumente/7"}
    c.post(weg, data=daten)
    assert f'href="{weg}?dokument=7"' not in c.get(f"/projekte/{idee}").text


def test_lohntabelle_in_der_steuermappe(c):
    pid, daten = _offene_frist(c)
    jahr = heute().year
    bezahlt = {"bezahlt": heute().isoformat()}
    c.post(f"/projekte/{pid}/rechnungen/neu", data={**daten, "lohn": "700", **bezahlt})
    bar = {**daten, "lohn": "50", "firma": "=Bar", "ueberweisung": "", **bezahlt}
    c.post(f"/projekte/{pid}/rechnungen/neu", data=bar)
    assert "sind es 700,00" in c.get(f"/dokumente/steuer?jahr={jahr}").text
    assert c.get("/dokumente/steuer/1/mappe.zip").status_code == 303  # vor jeder Regel: leer
    r = c.get(f"/dokumente/steuer/{jahr}/mappe.zip")  # ohne Belege und ohne Paperless
    z = zipfile.ZipFile(io.BytesIO(r.content))
    text = z.read("Handwerkerlohn aus Projekten.csv").decode("utf-8-sig")
    zeilen = [z.split(";") for z in text.splitlines()]
    assert zeilen[1][0] == "Bad renovieren" and zeilen[1][4:] == ["1234,50", "700,00", "ja"]
    assert zeilen[2][1] == "'=Bar" and zeilen[2][6] == "nein, nicht überwiesen"
    assert zeilen[3][5] == "700,00" and zeilen[4][5] == "140,00"


def test_unbekanntes_dokument_fuellt_nichts_aus(c):
    pid = _beleg(c)
    for nr in ("99", "0", "-1", str(2**70)):
        for pfad in (f"/projekte/{pid}/rechnungen/neu", "/haushalt/geraete/neu"):
            r = c.get(f"{pfad}?dokument={nr}")
            assert r.status_code == 200 and "Badwerk" not in r.text, (pfad, nr)
        assert "Badwerk" not in c.get(f"/finanzen/vertraege/neu?dokument={nr}").text


def _aufgaben(c, *vor_tagen):
    c.post("/einstellungen/bereiche", data={"bereich": ["haushalt"]})
    for i, tage in enumerate(vor_tagen):
        faellig = (heute() - timedelta(days=tage)).isoformat()
        daten = {"name": f"Aufgabe {i}", "art": "putzen", "faellig": faellig}
        assert c.post("/haushalt/neu", data=daten).status_code == 303


def test_liegengebliebenes_verteilen(c):
    _aufgaben(c, 24, 21, 19, 14, 9, 4, 3, 1, 0, -5)
    seite = c.get("/haushalt").text
    assert "8 sind liegen geblieben" in seite
    assert c.post("/haushalt/verteilen").status_code == 303
    with c.app.state.db.lesen() as con:
        tage = {a.name: (a.faellig - heute()).days for a in haushalt.aufgaben(con)}
    alt = [tage[f"Aufgabe {i}"] for i in range(8)]
    assert alt == [0, 0, 1, 2, 3, 4, 5, 6]  # das Älteste zuerst, nichts mehr überfällig
    assert tage["Aufgabe 8"] == 0 and tage["Aufgabe 9"] == 5  # der Rest bleibt
    seite = c.get("/haushalt").text
    assert "8 Aufgaben auf die nächsten sieben Tage verteilt" in seite
    assert "liegen geblieben" not in seite
    assert c.post("/haushalt/verteilen").status_code == 303  # nichts mehr zu tun


def test_wenig_liegengebliebenes_bekommt_kein_angebot(c):
    _aufgaben(c, 5, 3, 1)
    assert "liegen geblieben" not in c.get("/haushalt").text


def test_bausteine_stehen_im_menue_hinter_den_bereichen():
    m = menue(["b0", "haushalt", "finanzen", "dokumente", "projekte"], _bausteine(1))
    klein = [p["name"] for p in m if p["klasse"] != "nur-gross"]
    assert klein == ["Start", "Haushalt", "Finanzen", "Dokumente", "Mehr"]
    gross = [p["name"] for p in m if p["klasse"] != "nur-klein"]
    assert gross[-3:] == ["Projekte", "B0", "Einstellungen"]


def test_zugang_loeschen_fragt_nach(c):
    seite = c.get("/einstellungen/personen").text
    assert "<summary>Zugang löschen" in seite and "kann sich dann nicht mehr anmelden" in seite


def test_dokumente_ohne_paperless_zeigen_keine_leeren_faecher(c):
    c.post("/einstellungen/bereiche", data={"bereich": ["dokumente"]})
    seite = c.get("/dokumente").text
    assert "Unterlagen" not in seite and "Steuermappe" not in seite
    with c.app.state.db.schreiben() as con:
        d.speichern(con, d.Eintrag(7, "Beleg", "Amt Beispiel", date(2026, 3, 2), "haus"))
    assert "Unterlagen" in c.get("/dokumente").text


def test_steuer_verweist_auf_die_andere_stelle(c):
    c.post("/einstellungen/bereiche", data={"bereich": ["dokumente", "projekte"]})
    assert 'href="/projekte/steuer"' in c.get("/dokumente/steuer").text
    assert 'href="/dokumente/steuer"' in c.get("/projekte/steuer").text
    c.post("/einstellungen/bereiche", data={"bereich": ["dokumente"]})
    assert 'href="/projekte/steuer"' not in c.get("/dokumente/steuer").text
