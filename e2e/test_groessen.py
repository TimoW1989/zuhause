"""Jede Seite muss auf Handy, iPad und PC passen, hell und dunkel."""

import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import date, timedelta

import pytest
from playwright.sync_api import expect, sync_playwright

from tests.attrappen import HA, IMMICH, TOKEN

GROESSEN = {
    "handy": (390, 844),
    "ipad-hoch": (820, 1180),
    "ipad-quer": (1180, 820),
    "pc": (1360, 900),
}
SEITEN = [
    "/",
    "/mehr",
    "/finanzen",
    "/finanzen/budget",
    "/finanzen/vertraege",
    "/finanzen/vertraege/3",
    "/finanzen/vertraege/neu",
    "/finanzen/ziele",
    "/finanzen/ziele/1",
    "/finanzen/kredit",
    "/finanzen/kredit/1",
    "/finanzen/vermoegen",
    "/finanzen/import",
    "/astro",
    "/einstellungen/astro",
    "/einstellungen/personen",
    "/einstellungen/bereiche",
    "/einstellungen/verbindungen",
    "/einstellungen/links",
    "/einstellungen/zugang",
]
PASSWORT = "nur fuer browsertests"
BILDER = os.environ.get("BILDER")  # Ordner, in den jede Ansicht als Bild soll


@pytest.fixture(scope="session")
def server(tmp_path_factory):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    ordner = tmp_path_factory.mktemp("zuhause")
    protokoll = (ordner / "server.log").open("w+", encoding="utf-8")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "e2e.anwendung:create_app",
            "--factory",
            "--port",
            str(port),
        ],
        env={
            **os.environ,
            "SECRET_KEY": "nur-fuer-tests-" + "x" * 32,
            "DATA_DIR": str(ordner),
            "BAUSTEINE": "beispiel",
            "PYTHONUTF8": "1",
        },
        stdout=protokoll,
        stderr=subprocess.STDOUT,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"{url}/health", timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("Die App ist nicht gestartet")
        code = re.search(
            r"Einrichtung: (\w+)", (ordner / "server.log").read_text(encoding="utf-8")
        ).group(1)
        yield url, code
    finally:
        proc.terminate()
        proc.wait(10)
        protokoll.close()


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def pruefen(seite, groesse, schema, name):
    breite = GROESSEN[groesse][0]
    if BILDER:
        seite.screenshot(path=f"{BILDER}/{name}-{groesse}-{schema}.png", full_page=True)
    assert seite.locator("h1").count() == 1
    assert seite.evaluate("document.documentElement.scrollWidth") <= breite, "läuft über den Rand"
    dunkel = seite.evaluate("getComputedStyle(document.body).backgroundColor")
    assert (dunkel == "rgb(15, 23, 34)") == (schema == "dark")
    zu_klein = seite.evaluate(
        """() => [...document.querySelectorAll('.knopf, .zuhause-punkte a, .seiten a, .links a,' +
            ' .rechnung a, .export')]
            .filter(e => e.offsetParent && e.getBoundingClientRect().height < 44)
            .map(e => e.textContent.trim())"""
    )
    assert not zu_klein, "zu klein zum Tippen"


def in_tagen(tage):
    return (date.today() + timedelta(days=tage)).isoformat()


def finanzen_fuellen(s):
    """Frei erfundenes Beispiel, dazu eine Ausgabe von Hand wie am Handy."""

    def senden(pfad, **felder):
        r = s.request.post(f"/finanzen/{pfad}", form=felder, max_redirects=0)
        assert r.status == 303, r.text()

    for name, betrag, rhythmus, gruppe, tage, mehr in (
        ("Gehalt Alex", "2.450", "monatlich", "", 3, {"art": "einnahme"}),
        ("Miete", "980", "monatlich", "wohnen", 4, {}),
        ("Hausratversicherung", "148,60", "jahr", "versicherung", 75, {"frist": "1m"}),
        ("Kfz-Versicherung", "612", "jahr", "versicherung", 160, {}),
        ("Rundfunkbeitrag", "55,08", "quartal", "wohnen", 40, {}),
        ("Fitnessstudio", "29,90", "monatlich", "freizeit", 10, {}),
        ("Neue Waschmaschine", "700", "einmalig", "wohnen", 100, {}),
    ):
        felder = {"art": "ausgabe", "naechste": in_tagen(tage), "gruppe": gruppe, **mehr}
        if "frist" in mehr:
            felder |= {"ende": in_tagen(70), "anbieter": "Muster AG", "notiz": "Tarif Basis"}
        senden("vertraege/neu", name=name, betrag=betrag, rhythmus=rhythmus, **felder)
    senden("budget/festlegen", lebensmittel="450", mobilitaet="120", freizeit="80")
    for betrag, gruppe, notiz in (("61,40", "lebensmittel", "Wochenmarkt"), ("95", "freizeit", "")):
        senden("budget/ausgabe", betrag=betrag, gruppe=gruppe, notiz=notiz)
    senden("ziele/neu", name="Urlaub", betrag="1.200", vorhanden="450", bis=in_tagen(240))
    dach = {"laufzeit": "60", "zins": "5,2", "foerderung": "2.000"}
    senden("ziele/neu", name="Neues Dach", betrag="18.000", bis=in_tagen(700), **dach)
    kredit = {"stand": in_tagen(-40), "zins": "2,15", "rate": "390", "sonder": "1.000"}
    senden("kredit/neu", name="Wohnkredit", rest="84.000", bindung=in_tagen(300), **kredit)
    senden("vermoegen/konto", name="Girokonto", betrag="1.830,20")
    senden("vermoegen/konto", name="Tagesgeld", betrag="7.400")
    for tage, giro, tagesgeld in ((-270, "900", "5.200"), (-150, "1.400", "4.100")):
        senden("vermoegen/staende", tag=in_tagen(tage), **{"konto-1": giro, "konto-2": tagesgeld})
    s.goto("/finanzen/budget")
    s.get_by_label("Betrag").fill("12,50")
    s.get_by_role("button", name="Lebensmittel").click()
    expect(s.get_by_role("status")).to_contain_text("12,50\u00a0€ bei Lebensmittel eingetragen")


def entsperren(seite):
    seite.get_by_label("Passwort").fill(PASSWORT)
    seite.get_by_role("button", name="Weiter").click()
    expect(seite.get_by_role("navigation", name="Finanzen")).to_be_visible()


@pytest.fixture(scope="session")
def zustand(browser, server):
    """Klickt sich einmal durch die ganze Einrichtung, am Handy."""
    url, code = server
    kontext = browser.new_context(
        base_url=url, viewport={"width": 390, "height": 844}, color_scheme="light"
    )
    s = kontext.new_page()
    s.goto("/")
    pruefen(s, "handy", "light", "einrichten")
    s.get_by_label("Einmalcode").fill(code)
    s.get_by_label("Name").fill("Alex")
    s.get_by_label("Passwort", exact=True).fill(PASSWORT)
    s.get_by_label("Passwort wiederholen").fill(PASSWORT)
    s.get_by_role("button", name="Zugang anlegen").click()
    pruefen(s, "handy", "light", "schritt-personen")
    s.get_by_label("Name").fill("Kim")
    s.get_by_label("Passwort", exact=True).fill(PASSWORT)
    s.get_by_label("Passwort wiederholen").fill(PASSWORT)
    s.get_by_role("button", name="Person anlegen").click()
    s.get_by_role("link", name="Weiter").click()
    for bereich in ("Beispiel", "Müllabfuhr", "Finanzen", "Astro", "Energie", "Foto des Tages"):
        s.get_by_label(bereich).first.check()
    s.get_by_role("button", name="Weiter").click()
    for titel, adresse, schluessel in (
        ("Home Assistant", HA, TOKEN),
        ("Immich", IMMICH, TOKEN),
    ):
        karte = s.get_by_role("region", name=titel)
        karte.get_by_label("Adresse").fill(adresse)
        karte.locator("input[type=password]").fill(schluessel)
        karte.get_by_role("button", name="Prüfen und speichern").click()
        expect(s.get_by_role("status")).to_contain_text(f"{titel} ist verbunden")
    pruefen(s, "handy", "light", "schritt-verbindungen")
    s.get_by_role("button", name="Sensoren speichern").click()
    expect(s.get_by_role("status")).to_contain_text("Sensoren gespeichert")
    s.get_by_label("Kalender der Müllabfuhr").select_option("Müllabfuhr")
    s.get_by_label("Familie").check()
    s.get_by_role("button", name="Kalender speichern").click()
    s.get_by_role("link", name="Weiter").click()
    for name, symbol in (("Fotos", "Fotos"), ("Dokumente", "Dokumente"), ("Router", "WLAN")):
        s.get_by_label("Name").last.fill(name)
        s.get_by_label("Adresse").last.fill(f"http://{name.lower()}.example")
        s.get_by_label("Symbol").last.select_option(
            label=symbol if symbol != "WLAN" else "WLAN und Router"
        )
        s.get_by_role("button", name="Link anlegen").click()
        expect(s.get_by_role("status")).to_contain_text("Link gespeichert")
    s.get_by_role("button", name="Einrichtung abschließen").click()
    expect(s.get_by_role("status")).to_contain_text("Alles eingerichtet")
    s.goto("/einstellungen/astro")
    s.get_by_role("button", name="Aus Home Assistant übernehmen").click()
    expect(s.get_by_role("status")).to_contain_text("Standort aus Home Assistant")
    finanzen_fuellen(s)
    stand = kontext.storage_state()
    kontext.close()
    return stand


@pytest.mark.parametrize("schema", ["light", "dark"])
@pytest.mark.parametrize("groesse", GROESSEN)
@pytest.mark.parametrize("pfad", ["/login", *SEITEN])
def test_passt_auf_den_bildschirm(browser, server, zustand, pfad, groesse, schema):
    breite, hoehe = GROESSEN[groesse]
    kontext = browser.new_context(
        base_url=server[0],
        viewport={"width": breite, "height": hoehe},
        color_scheme=schema,
        storage_state=None if pfad == "/login" else zustand,
    )
    seite = kontext.new_page()
    fehler = []
    teile = []
    seite.on("request", lambda r: teile.append(r.url) if "/teile/" in r.url else None)
    seite.on("pageerror", lambda e: fehler.append(str(e)))
    seite.on("console", lambda m: fehler.append(m.text) if m.type == "error" else None)
    try:
        assert seite.goto(pfad).status == 200
        if "/entsperren" in seite.url:  # der Durchlauf dauert länger als die Pause
            entsperren(seite)
        if pfad == "/":
            expect(seite.get_by_text("Biotonne rausstellen")).to_be_visible()
            sichtbar = seite.get_by_text("Elternabend").filter(visible=True)
            expect(sichtbar.last).to_be_visible()
            expect(seite.get_by_text("120 €")).to_be_visible()
            expect(seite.get_by_alt_text("Foto des Tages")).to_have_js_property("naturalWidth", 1)
            expect(seite.get_by_text("lädt den Akku")).to_be_visible()
            expect(seite.get_by_text("Astro heute Nacht")).to_be_visible()
            assert len(teile) == 6, "jeder Teil wird genau einmal geladen"
        if pfad == "/astro":
            expect(seite.get_by_text("Klarer Himmel in Prozent")).to_be_visible()
        pruefen(seite, groesse, schema, pfad.strip("/").replace("/", "-") or "start")
        assert not fehler
    finally:
        kontext.close()


@pytest.mark.parametrize("schema", ["light", "dark"])
@pytest.mark.parametrize("groesse", GROESSEN)
def test_finanzen_unterwegs(browser, server, zustand, groesse, schema, tmp_path):
    """Was erst nach einer Eingabe erscheint: Vergleich, Vorschläge und die Sperre."""
    breite, hoehe = GROESSEN[groesse]
    kontext = browser.new_context(
        base_url=server[0],
        viewport={"width": breite, "height": hoehe},
        color_scheme=schema,
        storage_state=zustand,
    )
    seite = kontext.new_page()
    try:
        seite.goto("/finanzen/kredit")
        if "/entsperren" in seite.url:
            entsperren(seite)
        seite.get_by_label("Betrag").fill("5.000")
        seite.get_by_role("button", name="Ausrechnen").click()
        expect(seite.get_by_role("status")).to_contain_text("Ihr spart")
        pruefen(seite, groesse, schema, "finanzen-sondertilgung")
        zeilen = ["Buchungstag;Auftraggeber/Empfänger;Betrag"]
        for i in range(7):
            tag = f"{date.today() - timedelta(days=30 * i):%d.%m.%Y}"
            zeilen += [f"{tag};Stadtwerke Musterstadt;-84,00", f"{tag};Arbeitgeber;2.450,00"]
        datei = tmp_path / "auszug.csv"
        datei.write_text("\n".join(zeilen), encoding="cp1252")
        seite.goto("/finanzen/import")
        seite.get_by_label("CSV-Datei").set_input_files(datei)
        seite.get_by_role("button", name="Vorschläge ansehen").click()
        expect(seite.get_by_label("Stadtwerke")).to_be_checked()
        pruefen(seite, groesse, schema, "finanzen-vorschlaege")
        seite.get_by_role("button", name="Sperren").click()
        seite.goto("/finanzen/ziele")
        expect(seite.get_by_label("Passwort")).to_be_visible()
        pruefen(seite, groesse, schema, "finanzen-gesperrt")
        entsperren(seite)
        assert seite.url.endswith("/finanzen/ziele")
    finally:
        kontext.close()


@pytest.mark.parametrize("groesse", ["handy", "ipad-quer"])
def test_oberer_rand_ist_fest_und_einfarbig(browser, server, zustand, groesse):
    """Sonst zeichnet iOS bei Apps vom Home-Bildschirm den oberen Rand weich."""
    breite, hoehe = GROESSEN[groesse]
    kontext = browser.new_context(
        base_url=server[0],
        viewport={"width": breite, "height": hoehe},
        is_mobile=True,
        has_touch=True,
        storage_state=zustand,
    )
    seite = kontext.new_page()
    try:
        seite.goto("/einstellungen/personen")
        seite.mouse.wheel(0, 400)
        rand = seite.locator(".rand-oben")
        assert rand.bounding_box() == {"x": 0, "y": 0, "width": breite, "height": 12}
        stil = rand.evaluate(
            "e => [getComputedStyle(e).position, getComputedStyle(e).backgroundColor]"
        )
        assert stil[0] == "fixed" and stil[1].startswith("rgb(")
    finally:
        kontext.close()
