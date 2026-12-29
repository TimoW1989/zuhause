"""Jede Seite muss auf Handy, iPad und PC passen, hell und dunkel."""

import os
import re
import socket
import subprocess
import sys
import time
import urllib.request

import pytest
from playwright.sync_api import expect, sync_playwright

from tests.attrappe_paperless import PAPERLESS, PDF
from tests.attrappen import HA, IMMICH, MODELL, TOKEN

GROESSEN = {
    "handy": (390, 844),
    "ipad-hoch": (820, 1180),
    "ipad-quer": (1180, 820),
    "pc": (1360, 900),
}
SEITEN = [
    "/",
    "/mehr",
    "/astro",
    "/dokumente",
    "/dokumente/neu",
    "/dokumente/1",
    "/dokumente/3",
    "/dokumente/bereich/versicherung",
    "/dokumente/suche?q=hausrat",
    "/dokumente/hochladen",
    "/dokumente/regeln",
    "/dokumente/regeln/4",
    "/dokumente/steuer",
    "/lernen",
    "/lernen/themen/neu",
    "/lernen/themen/1",
    "/lernen/themen/1/bearbeiten",
    "/lernen/themen/1/karte",
    "/lernen/lektion/1",
    "/lernen/lektion/4",
    "/lernen/lektion/4/bearbeiten",
    "/lernen/lektion/9",
    "/lernen/karte/1",
    "/lernen/einstellungen",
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
        """() => [...document.querySelectorAll('.knopf, .zuhause-punkte a, .seiten a, .links a')]
            .filter(e => e.offsetParent && e.getBoundingClientRect().height < 44)
            .map(e => e.textContent.trim())"""
    )
    assert not zu_klein, "zu klein zum Tippen"


def lernen(s):
    """Eine ganze Einheit: Startplan, Lektion, Fragen. Danach ein Thema vom Sprachmodell."""
    s.goto("/lernen")
    pruefen(s, "handy", "light", "lernen-anfang")
    s.get_by_role("button", name="Mit Linux").click()
    pruefen(s, "handy", "light", "lernen-lektion-dran")
    s.get_by_role("link", name="Lektion lesen").click()
    s.get_by_role("button", name="Gelesen, weiter").click()
    for i, note in enumerate(("Gewusst", "Ging so", "Gewusst")):
        s.get_by_text("Antwort zeigen").click()
        if i == 0:
            pruefen(s, "handy", "light", "lernen-antwort")
        s.get_by_role("button", name=note).click()
    expect(s.get_by_text("Für heute geschafft")).to_be_visible()
    pruefen(s, "handy", "light", "lernen-geschafft")
    s.goto("/lernen/themen/1/karte")
    s.get_by_label("Frage").fill("Mit welchem Befehl siehst du, wie voll die Platten sind?")
    s.get_by_label("Antwort").fill("df -h")
    s.get_by_role("button", name="Speichern").click()
    s.goto("/lernen/themen/neu")
    s.get_by_label("Thema", exact=True).fill("Brot mit Sauerteig")
    s.get_by_label("Was willst du danach können?").fill("Ein gutes Brot ohne Rezept backen.")
    s.get_by_role("button", name="Thema anlegen").click()
    expect(s.get_by_text("Der Lernplan entsteht gerade")).to_be_visible()
    pruefen(s, "handy", "light", "lernen-entsteht")
    # Die Seite lädt von selbst neu, erst mit dem Plan, dann mit der ersten Lektion
    expect(s.get_by_text("Mehl und Wasser")).to_be_visible(timeout=15000)
    expect(s.get_by_text("entsteht gerade")).to_have_count(0, timeout=15000)


def dokumente(s):
    """Neue Post: ein Tipp, „immer so“, Frist bestätigen, Regel auf den Bestand, hochladen."""
    s.goto("/dokumente")
    expect(s.get_by_text("4 Dokumente")).to_be_visible()
    pruefen(s, "handy", "light", "dokumente-anfang")
    s.locator(".post > li", has_text="Beitragsrechnung").get_by_text("Bereich wählen").click()
    pruefen(s, "handy", "light", "dokumente-bereich-offen")
    s.get_by_role("button", name="Versicherung", exact=True).click()
    expect(s.get_by_text("liegt unter Versicherung")).to_be_visible()
    pruefen(s, "handy", "light", "dokumente-immer-so")
    s.get_by_role("button", name="Immer so für Musterschutz").click()
    expect(s.get_by_text("schlägt ab jetzt Versicherung vor")).to_be_visible()
    s.get_by_role("link", name="Frist prüfen").first.click()
    pruefen(s, "handy", "light", "dokumente-pruefen")
    s.get_by_label("Haus", exact=True).check()
    s.get_by_label("Zahlen bis").check()
    s.get_by_role("radio", name=re.compile("^84,50")).check()
    s.get_by_role("button", name="Speichern", exact=True).click()
    expect(s.get_by_role("heading", name="Fristen")).to_be_visible()
    for feld, wort, bereich, thema in (
        ("Titel", "Versicherungsschein", "Versicherung", "Versicherungen"),
        ("Titel", "Jahresabrechnung", "Haus", "Photovoltaik"),
        ("Titel", "Sommerfest", "Sonstiges", "nicht für die Steuer"),
    ):
        s.goto("/dokumente/regeln")
        s.get_by_label("Wo").select_option(feld)
        s.get_by_label("enthält").fill(wort)
        s.get_by_label(bereich, exact=True).check()
        s.get_by_label("Für die Steuer").select_option(thema)
        s.get_by_role("button", name="Speichern und Vorschau zeigen").click()
        if wort == "Sommerfest":
            pruefen(s, "handy", "light", "dokumente-regel-vorschau")
        else:
            s.get_by_role("button", name="Einordnen").click()
            expect(s.get_by_role("status")).to_contain_text("Ein Dokument unter")
    s.goto("/dokumente/3")
    s.get_by_label("Für die Steuer").select_option("Handwerker und haushaltsnahe Leistungen")
    s.get_by_label("Haus", exact=True).check()
    s.get_by_text("Anderer Betrag").click()
    s.get_by_label("Betrag in Euro").fill("700")
    s.get_by_role("button", name="Speichern", exact=True).click()
    pdf = {"name": "brief.pdf", "mimeType": "application/pdf", "buffer": PDF}
    s.goto("/dokumente/hochladen")
    s.get_by_label("Foto oder PDF").set_input_files(pdf)
    s.get_by_role("button", name="An Paperless schicken").click()
    expect(s.get_by_text("Angekommen")).to_be_visible()
    pruefen(s, "handy", "light", "dokumente-hochgeladen")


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
    for bereich in (
        "Beispiel",
        "Müllabfuhr",
        "Dokumente",
        "Lernen",
        "Astro",
        "Energie",
        "Foto des Tages",
    ):
        s.get_by_label(bereich).first.check()
    s.get_by_role("button", name="Weiter").click()
    for titel, adresse, schluessel in (
        ("Home Assistant", HA, TOKEN),
        ("Immich", IMMICH, TOKEN),
        ("Paperless", PAPERLESS, TOKEN),
        ("Sprachmodell", MODELL, TOKEN),
    ):
        karte = s.get_by_role("region", name=titel)
        karte.get_by_label("Adresse", exact=True).fill(adresse)
        karte.locator("input[type=password]").fill(schluessel)
        if titel == "Sprachmodell":
            karte.get_by_label("Modellname").fill("beispiel/klein")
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
    lernen(s)
    dokumente(s)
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
        if pfad == "/":
            expect(seite.get_by_text("Biotonne rausstellen")).to_be_visible()
            sichtbar = seite.get_by_text("Elternabend").filter(visible=True)
            expect(sichtbar.last).to_be_visible()
            expect(seite.get_by_text("120 €")).to_be_visible()
            expect(seite.get_by_alt_text("Foto des Tages")).to_have_js_property("naturalWidth", 1)
            expect(seite.get_by_text("lädt den Akku")).to_be_visible()
            expect(seite.get_by_text("Astro heute Nacht")).to_be_visible()
            expect(seite.get_by_role("link", name="Weiterlernen")).to_be_visible()
            expect(seite.get_by_text("Zahlen: Abschlag Strom")).to_be_visible()
            expect(seite.get_by_role("heading", name="Neue Post")).to_be_visible()
            assert len(teile) == 8, "jeder Teil wird genau einmal geladen"
        if pfad == "/lernen":
            expect(seite.get_by_text("wie voll die Platten sind")).to_be_visible()
        if pfad.startswith("/dokumente/neu") or pfad == "/dokumente":
            expect(seite.get_by_text("Einladung zum Sommerfest")).to_be_visible()
        if pfad == "/astro":
            expect(seite.get_by_text("Klarer Himmel in Prozent")).to_be_visible()
        pruefen(seite, groesse, schema, re.sub(r"\W", "-", pfad.strip("/")) or "start")
        assert not fehler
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
