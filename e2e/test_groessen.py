"""Jede Seite muss auf Handy, iPad und PC passen, hell und dunkel."""

import io
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import timedelta

import pytest
from PIL import Image
from playwright.sync_api import expect, sync_playwright

from app.web import heute
from tests.attrappe_paperless import PAPERLESS, PDF
from tests.attrappen import HA, IMMICH, OPENROUTER, PNG, TOKEN

GROESSEN = {
    "handy": (390, 844),
    "ipad-hoch": (820, 1180),
    "ipad-quer": (1180, 820),
    "pc": (1360, 900),
}
SEITEN = [
    "/",
    "/mehr",
    "/eintragen",
    "/eintragen?was=einkauf",
    "/suche?q=staub",
    "/haushalt?ansicht=bereiche",
    "/haushalt/bereiche/1",
    "/haushalt/bereiche/7",
    "/haushalt?ansicht=termin",
    "/haushalt/vorschlaege",
    "/haushalt/neu",
    "/haushalt/aufgaben/1",
    "/haushalt/verlauf",
    "/haushalt/woche",
    "/haushalt/woche?ab=2000-01-03",  # die älteste
    "/haushalt/woche?ab=2099-01-01",  # höchstens die nächste
    "/haushalt/einkauf",
    "/haushalt/einkauf?liste=todo.einkauf",
    "/haushalt/geraete",
    "/haushalt/geraete/neu",
    "/haushalt/geraete/1",
    "/haushalt/geraete/2",
    "/haushalt/nachricht",
    "/essen",
    f"/essen?ab={heute() + timedelta(days=7)}",
    f"/essen/tag/{heute()}",
    f"/essen/tag/{heute() + timedelta(days=8)}",
    "/essen/rezepte",
    "/essen/rezepte?q=pizza",
    "/essen/rezepte/1?p=3",
    "/essen/rezepte/2",
    "/essen/rezepte/7",
    "/essen/rezepte/7/planen",
    "/essen/rezepte?kategorie=6",
    "/essen/kategorien",
    "/essen/einordnen",
    "/essen/einordnen?ab=7&einzeln=1",
    "/essen/heft",
    "/essen/rezepte/1/bearbeiten",
    "/essen/rezepte/1/planen",
    "/essen/rezepte/1/kochen",
    "/essen/rezepte/neu",
    "/essen/holen",
    "/essen/holen/2",
    "/essen/holen/3",
    "/essen/holen/4",
    "/essen/einkauf",
    f"/essen/einkauf?ab={heute() + timedelta(days=7)}",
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
    "/finanzen/vorhaben",
    "/finanzen/ziele/3",
    "/finanzen/import",
    "/projekte",
    "/projekte/plan",
    "/projekte/plan?teil=jahre",
    "/projekte/plan/vorschlag",
    "/projekte/steuer",
    "/projekte/1",
    "/projekte/1/bearbeiten",
    "/projekte/1/fertig",
    "/projekte/1/angebote/neu",
    "/projekte/angebote/1",
    "/projekte/rechnungen/1",
    "/projekte/rechnungen/4",
    "/projekte/1/rechnungen/neu?geplant=1",
    "/projekte/4",
    "/projekte/1/rechnungen/neu?dokument=1",
    "/projekte/10",
    "/projekte/10/bearbeiten",
    "/projekte/10/fertig",
    "/projekte/10/vergleich",
    "/projekte/zuschlag/7",
    "/projekte/angebote/4",
    "/projekte/10/zahlungsplan?angebot=7",
    "/projekte/rechnungen/6",
    "/projekte/10/rechnungen/neu?dokument=3",
    "/projekte/10/rechnungen/neu?geplant=1",
    "/projekte/10/nachtraege/neu",
    "/projekte/nachtraege/1",
    "/projekte/abnahme/4",
    "/projekte/10/unterlagen",
    "/projekte/10/unterlagen?q=rechnung",
    "/projekte/10/tagebuch",
    "/projekte/eintraege/1",
    "/haushalt/geraete/neu?dokument=1",
    "/projekte/2",
    "/projekte/3",
    "/astro",
    "/astro/objekte/m31",
    "/astro/aufnahmen",
    "/astro/aufnahmen/1",
    "/astro/aufnahmen/2",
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
    "/lernen/themen",
    "/lernen/themen/neu",
    "/lernen/themen/1",
    "/lernen/themen/1/karte",
    "/lernen/themen/2",
    "/lernen/themen/2?station=projekt-1",
    "/lernen/themen/2/bearbeiten",
    "/lernen/themen/2/einstufung?a=0",
    "/lernen/themen/2/einstufung?a=0xxxx",
    "/lernen/themen/2/quellen",
    "/lernen/lektion/1",
    "/lernen/lektion/7",
    "/lernen/lektion/14?schritt=ueben",
    "/lernen/lektion/14?schritt=karten",
    "/lernen/lektion/14?schritt=fertig",
    "/lernen/lektion/7/bearbeiten",
    "/lernen/lektion/14",
    "/lernen/projekt/1",
    "/lernen/pruefung/1",
    "/lernen/karten",
    "/lernen/karten/alle",
    "/lernen/karten/alle?thema=1",
    "/lernen/karte/1",
    "/lernen/recherche/1",
    "/lernen/einstellungen",
    "/einstellungen/astro",
    "/einstellungen/personen",
    "/einstellungen/bereiche",
    "/einstellungen",
    "/einstellungen/start",
    "/einstellungen/verbindungen",
    "/einstellungen/verbindungen/homeassistant",
    "/einstellungen/verbindungen/immich",
    "/einstellungen/verbindungen/paperless",
    "/einstellungen/verbindungen/sprachmodell",
    "/einstellungen/verbindungen/sprachmodell?anbieter=anderer",
    "/einstellungen/verbindungen/hausmeldungen",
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
            ' .reiter a, .chips a, .sprung a, .einstellliste a, .handykachel,' +
            ' .abhaken, .artikel, .rechnung a, .export')]
            .filter(e => e.offsetParent && e.getBoundingClientRect().height < 44)
            .map(e => e.textContent.trim())"""
    )
    assert not zu_klein, "zu klein zum Tippen"


def lernen(s):
    """Eine ganze Einheit, ein Plan mit Stufen, der Tutor und eine Recherche bis zur Freigabe."""
    s.goto("/lernen")
    pruefen(s, "handy", "light", "lernen-anfang")
    s.get_by_role("button", name="Mit Linux").click()
    s.goto("/lernen")
    pruefen(s, "handy", "light", "lernen-lektion-dran")
    s.get_by_role("link", name="Lektion beginnen").first.click()
    s.get_by_role("button", name="Einfacher erklären").click()
    expect(s.get_by_text("Der Tutor denkt nach")).to_be_visible()
    # Die Seite lädt von selbst neu
    expect(s.get_by_text("wie einen Schwamm vor")).to_be_visible(timeout=15000)
    s.get_by_role("link", name="Gelesen, weiter").click()
    s.get_by_role("link", name="Weiter", exact=True).click()
    s.get_by_role("button", name="Sitzt", exact=True).click()
    s.get_by_role("link", name="Karten wiederholen").click()
    s.get_by_text("Antwort zeigen").click()
    pruefen(s, "handy", "light", "lernen-antwort")
    s.get_by_role("button", name="Gut").click()
    expect(s.get_by_text("Noch 2")).to_be_visible()
    # Dasselbe mit der Tastatur: zurücknehmen, zeigen, bewerten
    s.keyboard.press("z")
    expect(s.get_by_text("Noch 3")).to_be_visible()
    for rest in ("Noch 2", "Noch 1", "Für heute geschafft"):
        s.keyboard.press("3")  # vor dem Zeigen passiert nichts
        s.keyboard.press("Space")
        expect(s.get_by_role("button", name="Leicht")).to_be_visible()
        s.keyboard.press("3")
        expect(s.get_by_text(rest)).to_be_visible()
    pruefen(s, "handy", "light", "lernen-geschafft")
    s.goto("/lernen/themen/1/karte")
    s.get_by_label("Frage", exact=True).fill(
        "Mit {{c1::df -h}} siehst du, wie voll die Platten sind."
    )
    s.get_by_role("button", name="Speichern").click()
    expect(s.get_by_role("status")).to_contain_text("Karte gespeichert")

    s.goto("/lernen/themen/neu")
    s.get_by_role("button", name="Mit Astrofotografie").click()
    s.goto("/lernen/themen/2/bearbeiten")
    s.get_by_label("Gemeinsam lernen").check()
    s.get_by_role("button", name="Speichern").click()
    for lid, urteil in ((7, "Sitzt"), (8, "Wackelt noch")):
        s.goto(f"/lernen/lektion/{lid}?schritt=fertig")
        s.get_by_role("button", name=urteil, exact=True).click()
    s.goto("/lernen/projekt/1")
    s.get_by_role("checkbox").first.check()
    s.get_by_label("Notiz").fill("Der Wind war zu stark, beim nächsten Mal im Windschatten.")
    s.get_by_role("button", name="Zwischenstand speichern").click()
    s.goto("/lernen/themen/2/quellen")
    s.get_by_role("button", name="Passt nicht").last.click()

    s.goto("/lernen/themen/neu")
    s.get_by_label("Thema", exact=True).fill("Brot mit Sauerteig")
    s.get_by_label("Was willst du danach können?").fill("Ein gutes Brot ohne Rezept backen.")
    s.get_by_role("button", name="Lernplan vorbereiten").click()
    expect(s.get_by_text("Zusammen")).to_be_visible()
    pruefen(s, "handy", "light", "lernen-vorschau")
    s.get_by_role("button", name="Recherche starten").click()
    expect(s.get_by_text("Der Lernplan entsteht gerade")).to_be_visible()
    pruefen(s, "handy", "light", "lernen-entsteht")
    expect(s.get_by_role("button", name="Plan übernehmen")).to_be_visible(timeout=20000)


def haushalt_fuellen(s):
    """Vom ersten Öffnen bis zum gefüllten Haushalt, mit allem, was sich ohne Neuladen ändert."""
    s.goto("/haushalt")
    pruefen(s, "handy", "light", "haushalt-anfang")
    for name in ("Kaffeemaschine", "Photovoltaik: Ertrag", "Winterreifen", "TÜV"):
        s.get_by_label(name).first.check()
    s.locator("#d-tuev").fill((heute() + timedelta(days=24)).isoformat())
    s.get_by_label("Wer macht das?").select_option("wechsel")
    s.get_by_role("button", name="Übernehmen").click()
    expect(s.get_by_role("status")).to_contain_text("Aufgaben angelegt")
    # abhaken, zurücknehmen, verschieben
    s.get_by_role("button", name="Staubsaugen erledigt").click()
    s.get_by_role("button", name="Rückgängig: Staubsaugen").click()
    zeile = s.get_by_role("listitem").filter(has_text="Staubsaugen")
    zeile.get_by_text("Später").click()
    s.screenshot(path=f"{BILDER}/haushalt-spaeter.png") if BILDER else None
    s.get_by_role("button", name="Morgen").click()
    expect(zeile).to_contain_text("morgen")
    lang = "Geschirrspülmaschinenreinigungstabsvorratsbehälter"  # darf nichts breiter machen
    for name, vor_tagen in (
        ("Altglas wegbringen", 3),
        ("Paket abholen", 0),
        ("Müll sortieren", 0),
        (lang, -20),
    ):
        s.goto("/haushalt/neu")
        s.get_by_label("Was ist zu tun?").fill(name)
        s.get_by_label("Fällig am").fill((heute() - timedelta(days=vor_tagen)).isoformat())
        s.get_by_role("button", name="Speichern").click()
    s.get_by_role("button", name="Paket abholen erledigt").click()
    expect(s.get_by_role("button", name="Rückgängig: Paket abholen")).to_be_focused()
    s.goto("/haushalt/aufgaben/1")
    s.get_by_role("button", name="Erledigt", exact=True).click()
    expect(s.get_by_role("button", name="Rückgängig")).to_be_visible()
    # Wochenrückblick: Termine laden nach, abhaken und zurücknehmen geht auch dort
    s.request.post(
        "/haushalt/aufgaben/1/eintragen",
        form={"tag": (heute() - timedelta(days=9)).isoformat(), "wer": "1"},
    )
    s.goto("/haushalt/woche")
    expect(s.get_by_text("Elternabend")).to_be_visible()
    s.get_by_role("button", name="Altglas wegbringen erledigt").click()
    s.get_by_role("button", name="Rückgängig: Altglas wegbringen").click()
    expect(s.get_by_role("button", name="Altglas wegbringen erledigt")).to_be_focused()
    expect(s.get_by_text("Elternabend")).to_be_visible()
    # Bereiche: einen antippen, auf einmal füllen, im Bereich abhaken
    s.goto("/haushalt?ansicht=bereiche")
    s.get_by_role("button", name="Garten").click()
    s.get_by_label("Rasen mähen").check()
    s.get_by_label("Eigene Aufgaben").fill(f"Beete jäten\nTerrasse fegen\n{lang}")
    s.get_by_label("Wer macht das?").select_option("beide")
    s.get_by_label("Wie oft?").select_option("1-tage")
    s.get_by_role("button", name="Eintragen").click()
    expect(s.get_by_role("status")).to_contain_text("4 Aufgaben angelegt")
    s.get_by_role("button", name="Beete jäten erledigt").click()
    expect(s.get_by_role("button", name="Rückgängig: Beete jäten")).to_be_focused()
    s.goto("/haushalt/neu?bereich=7")
    s.get_by_label("Was ist zu tun?").fill("Gartenhaus streichen")
    s.get_by_label("Fällig am").fill("")
    s.get_by_text("Mehr einstellen").click()
    s.get_by_label("Checkliste").fill("Farbe kaufen\nAbschleifen\nStreichen")
    pruefen(s, "handy", "light", "haushalt-neu-mehr")
    s.get_by_role("button", name="Speichern").click()
    s.get_by_role("link", name="Gartenhaus streichen").click()
    s.get_by_role("button", name="Farbe kaufen").click()
    expect(s.get_by_role("button", name="Farbe kaufen")).to_have_attribute("aria-pressed", "true")
    pruefen(s, "handy", "light", "haushalt-checkliste")
    s.goto("/haushalt/bereiche/1")
    s.get_by_text("Pause", exact=True).click()
    s.get_by_role("button", name="Pause einlegen").click()
    expect(s.get_by_text("Solange steht von hier nichts an")).to_be_visible()
    # Wie viel am Tag? Mit Grenze steht der Rest unter „Kann warten“
    s.goto("/haushalt?ansicht=termin")
    s.locator("summary", has_text="Wie viel am Tag?").click()
    s.get_by_label("Höchstens").select_option("15")
    s.get_by_role("button", name="Speichern").click()
    s.locator("summary", has_text="Kann warten").click()
    pruefen(s, "handy", "light", "haushalt-kann-warten")
    s.locator("summary", has_text="Wie viel am Tag?").click()
    s.get_by_label("Höchstens").select_option("0")
    s.get_by_role("button", name="Speichern").click()
    s.goto("/haushalt/geraete/neu")
    s.get_by_label("Name").fill("Waschmaschine")
    s.get_by_label("Gekauft am").fill("2025-06-14")
    s.get_by_label("Link").fill("https://anleitung.example/waschmaschine")
    s.get_by_label("Notiz").fill("Steht im Keller.\nFlusensieb vorn unten rechts.")
    s.get_by_role("button", name="Speichern").click()
    expect(s.get_by_role("term").filter(has_text="Garantie")).to_be_visible()
    s.goto("/haushalt/einkauf")
    expect(s.get_by_label("Baumarkt")).to_be_checked()
    s.get_by_role("button", name="Diese Listen nehmen").click()
    s.get_by_label("Was fehlt?").fill("Spülmaschinentabs")
    s.get_by_role("button", name="Auf die Liste Drogerie").click()
    expect(s.get_by_role("button", name="Abhaken: Spülmaschinentabs")).to_be_visible()
    expect(s.get_by_label("Was fehlt?")).to_be_focused()
    s.get_by_label("Was fehlt?").fill("Schwamm")
    s.get_by_label("Was fehlt?").press("Enter")  # nimmt die zuletzt benutzte Liste
    expect(s.get_by_label("Was fehlt?")).to_have_value("")
    s.get_by_role("link", name="Drogerie", exact=True).click()
    expect(s.get_by_role("link", name="Alle Listen")).to_be_visible()
    expect(s.get_by_role("button", name="Abhaken: Schwamm")).to_be_visible()
    expect(s.get_by_role("button", name="Abhaken: Milch")).to_have_count(0)
    s.get_by_role("button", name="Abhaken: Schwamm").click()
    expect(s.get_by_role("button", name="Wieder auf die Liste: Schwamm")).to_be_visible()
    s.get_by_role("link", name="Alle Listen").click()
    s.get_by_role("button", name="Abhaken: Brot").click()
    expect(s.get_by_role("button", name="Abhaken: Brot")).to_have_count(0)
    s.get_by_text("Zuletzt abgehakt").click()
    expect(s.get_by_role("button", name="Wieder auf die Liste: Brot")).to_be_visible()
    # dasselbe von der Startseite aus
    s.goto("/")
    s.get_by_text("weitere zeigen").filter(visible=True).click()
    s.get_by_role("button", name="Müll sortieren erledigt").click()
    s.get_by_role("button", name="Rückgängig: Müll sortieren").click()
    expect(s.get_by_role("button", name="Müll sortieren erledigt")).to_be_visible()
    expect(s.locator(".platz-haushalt .handykachel")).to_contain_text("Milch")
    s.locator(".platz-haushalt .handykachel").click()
    s.get_by_role("button", name="Abhaken: Milch").click()
    expect(s.get_by_role("button", name="Abhaken: Milch")).to_have_count(0)
    s.get_by_text("Zuletzt abgehakt").click()
    s.get_by_role("button", name="Wieder auf die Liste: Milch").click()
    expect(s.get_by_role("button", name="Wieder auf die Liste: Brot")).to_be_visible()  # bleibt auf
    # auch wenn die Liste von selbst nachlädt (sonst alle 30 Sekunden)
    with s.expect_response("**/teile/haushalt/einkauf"):
        s.evaluate(
            "htmx.ajax('GET', '/teile/haushalt/einkauf',"
            " {target: '#artikelliste', select: '#artikelliste', swap: 'outerHTML'})"
        )
    expect(s.get_by_role("button", name="Abhaken: Milch")).to_be_visible()
    expect(s.get_by_role("button", name="Wieder auf die Liste: Brot")).to_be_visible()
    expect(s.get_by_role("button", name="Abhaken: Milch")).to_be_visible()


def essen_fuellen(s):
    """Vom Link bis zur Einkaufsliste, dazu ein Entwurf vom Sprachmodell und einer vom Foto."""
    s.goto("/essen")
    pruefen(s, "handy", "light", "essen-anfang")
    s.get_by_role("link", name="Rezept per Link holen").click()
    s.get_by_label("Link zum Rezept").fill("rezepte.example/suppe")
    s.get_by_role("button", name="Rezept holen").click()
    expect(s.get_by_text("umgerechnet auf 2 Portionen")).to_be_visible()
    pruefen(s, "handy", "light", "essen-pruefen")
    s.get_by_label("Vegetarisch").check()
    s.get_by_role("button", name="Speichern").click()
    expect(s.get_by_role("status")).to_contain_text("Rezept gespeichert")
    s.get_by_role("link", name="Mehr Portionen").click()
    expect(s.get_by_text("3 Portionen")).to_be_visible()
    expect(s.get_by_text("900 g")).to_be_visible()
    lang = "Donaudampfschifffahrtskapitänsfrühstückspfannkuchen"  # darf nichts breiter machen
    for name, zutaten, dauer in (
        ("Linsencurry mit Spinat", "200 g Rote Linsen\n1 Zwiebel\n400 ml Kokosmilch", "30"),
        ("Ofengemüse mit Feta", "500 g Kartoffeln\n2 Paprika\n200 g Feta\n3 EL Öl", "45"),
        ("Pfannkuchen", "200 g Mehl\n3 Eier\n350 ml Milch", "20"),
        ("Spaghetti Bolognese", "250 g Spaghetti\n300 g Hackfleisch\n1 Zwiebel", "50"),
        (lang, f"1 {lang}mischung", ""),
    ):
        s.goto("/essen/rezepte/neu")
        s.get_by_label("Name").fill(name)
        s.get_by_label("Dauer in Minuten").fill(dauer)
        s.get_by_label("Zutaten").fill(zutaten)
        s.get_by_label("Zubereitung").fill(f"Alles schneiden.\n{dauer or 90} Minuten garen.")
        s.get_by_role("button", name="Speichern").click()
        expect(s.get_by_role("status")).to_contain_text("Rezept gespeichert")
    # planen: heute über das Blatt, den Rest direkt
    s.goto("/essen")
    s.locator(".plantag-heute").click()
    blatt = s.get_by_role("dialog", name="Heute")
    if BILDER:
        s.wait_for_timeout(350)
        s.screenshot(path=f"{BILDER}/essen-blatt.png")
    blatt.get_by_role("button", name="Kartoffelsuppe").click()
    expect(s.locator(".plantag-heute")).to_contain_text("Kartoffelsuppe")
    for tage, rezept in ((-1, 5), (1, 3), (2, 2), (7, 4), (9, 6)):
        ziel = f"/essen/tag/{in_tagen(tage)}"
        assert s.request.post(ziel, form={"rezept": str(rezept)}).ok
    assert s.request.post(f"/essen/tag/{in_tagen(3)}", form={"text": "Bei Freunden"}).ok
    s.goto("/essen/rezepte/2")
    s.get_by_role("link", name="In den Plan").click()
    expect(s.get_by_role("dialog", name="Wann gibt es das?")).to_contain_text("ersetzt:")
    # einkaufen: abwählen, schicken, danach ist nichts mehr offen
    s.goto("/essen/einkauf")
    sahne = s.get_by_role("button", name="Sahne")
    sahne.click()
    expect(sahne).to_have_attribute("aria-pressed", "false")
    expect(sahne).to_be_focused()
    pruefen(s, "handy", "light", "essen-einkauf-auswahl")
    s.get_by_label("Auf welche Liste?").select_option(label="Drogerie")
    s.get_by_role("button", name="auf die Einkaufsliste").click()
    expect(s.get_by_role("status")).to_contain_text("jetzt auf der Liste Drogerie")
    pruefen(s, "handy", "light", "essen-einkauf-verschickt")
    s.get_by_role("button", name="Sahne").click()  # doch keine da
    expect(s.get_by_role("button", name="Ein Artikel auf die")).to_be_enabled()
    # vom Sprachmodell: die erfundene Menge ist markiert
    s.goto("/essen/holen")
    s.get_by_label("Link zum Rezept").fill("https://rezepte.example/text")
    s.get_by_role("button", name="Rezept holen").click()
    s.get_by_role("button", name="Vom Sprachmodell lesen lassen").click()
    expect(s.get_by_text("Das Rezept wird gelesen")).to_be_visible()
    pruefen(s, "handy", "light", "essen-wird-gelesen")
    expect(s.get_by_text("Eine Angabe steht so nicht im Original")).to_be_visible(timeout=15000)
    s.goto("/essen/holen")
    s.get_by_label("Link zum Rezept").fill("https://rezepte.example/leer")
    s.get_by_role("button", name="Rezept holen").click()
    expect(s.get_by_text("kein lesbares Rezept")).to_be_visible()
    s.goto("/essen/holen")
    foto = {"name": "zettel.png", "mimeType": "image/png", "buffer": PNG}
    s.get_by_label("Foto aus dem Kochbuch").set_input_files(foto)
    s.get_by_role("button", name="Foto lesen lassen").click()
    expect(s.get_by_text("ohne Gegenprobe")).to_be_visible(timeout=15000)
    sammlung_fuellen(s)


def grosses_foto():
    im, out = Image.linear_gradient("L").resize((2400, 3200)).convert("RGB"), io.BytesIO()
    im.save(out, "JPEG")
    return {"name": "IMG_0815.jpg", "mimeType": "image/jpeg", "buffer": out.getvalue()}


def sammlung_fuellen(s):
    """Ein Kuchen mit Foto und Kategorie, zusätzlich zum Gericht geplant."""
    s.goto("/essen/rezepte/neu")
    s.get_by_label("Name").fill("Kirschkuchen vom Blech")
    s.get_by_label("Kuchen und Torten").check()
    s.get_by_label("Menge", exact=True).fill("1")
    s.get_by_label("Einheit").fill("Springform 26 cm")
    s.get_by_label("Zutaten").fill("250 g Mehl\n1 Glas Kirschen\n3 Eier")
    s.get_by_label("Zubereitung").fill("Teig rühren.\nBei 180 °C 45 Minuten backen.")
    s.get_by_role("button", name="Speichern").click()
    expect(s.get_by_text("1 Springform 26 cm").first).to_be_visible()
    s.get_by_label("Foto auswählen").set_input_files(grosses_foto())  # schickt von selbst ab
    expect(s.get_by_role("status")).to_contain_text("Foto gespeichert")
    s.get_by_role("link", name="Größere Menge").click()
    expect(s.get_by_text("2 Springformen 26 cm").first).to_be_visible()
    s.get_by_role("link", name="In den Plan").click()
    blatt = s.get_by_role("dialog", name="Wann gibt es das?")
    blatt.get_by_role("button", name="zu: Kartoffelsuppe").first.click()
    s.goto("/essen")
    expect(s.locator(".plantag-heute")).to_contain_text("dazu: Kirschkuchen vom Blech")
    s.goto("/essen/einordnen?ab=2")
    s.get_by_label("Hauptgericht").check()
    s.get_by_role("button", name="Speichern und weiter").click()
    expect(s.get_by_role("heading", name="Linsencurry")).to_have_count(0)


def in_tagen(tage):
    return (heute() + timedelta(days=tage)).isoformat()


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


def plan_fuellen(s):
    """Vom leeren Plan bis zu sechs Jahren, die nicht alle reichen."""
    jahr = heute().year

    def senden(pfad, **felder):
        r = s.request.post(pfad, form=felder, max_redirects=0)
        assert r.status == 303, r.text()

    gehalt = {"art": "einnahme", "rhythmus": "monatlich", "naechste": in_tagen(2)}
    senden("/finanzen/vertraege/neu", name="Gehalt Kim", betrag="1.900", **gehalt)
    s.goto("/finanzen/vorhaben")
    pruefen(s, "handy", "light", "finanzen-vorhaben-anfang")
    s.get_by_label("Tagesgeld").check()
    s.get_by_label("Notgroschen").fill("3.000")
    s.get_by_role("button", name="Speichern").click()
    expect(s.get_by_role("status")).to_contain_text("Investitionsplan rechnet jetzt damit")
    s.goto("/projekte/plan")
    pruefen(s, "handy", "light", "plan-anfang")
    s.get_by_label("Neues Vorhaben").fill("Heizung erneuern")
    s.get_by_role("button", name="Vorhaben", exact=True).click()
    s.get_by_label("Wie dringend?").select_option("Muss")
    s.get_by_label("In welchem Jahr?").select_option(str(jahr + 1))
    s.get_by_label("Kosten von").fill("22.000")
    s.get_by_label("Kosten bis").fill("26.000")
    s.get_by_text("Förderung und Finanzierung").click()
    s.get_by_label("Förderung", exact=True).fill("7.000")
    s.get_by_label("Auszahlung erwartet").fill(f"{jahr + 2}-03-15")
    pruefen(s, "handy", "light", "plan-vorhaben")
    s.get_by_role("button", name="Speichern").click()
    expect(s).to_have_url(re.compile("/projekte/plan#v-"))
    for name, dringend, wann, von, bis in (
        ("Fenster nach Süden", "soll", jahr + 3, "9.000", "14.000"),
        ("Einfahrt pflastern", "kann", jahr + 5, "6.000", "9.000"),
        ("Dachboden ausbauen", "kann", "", "25.000", "40.000"),
    ):
        r = s.request.post("/projekte/plan/neu", form={"name": name}, max_redirects=0)
        pfad = r.headers["location"].split("?")[0]
        werte = {"name": name, "stand": "idee", "dringend": dringend, "jahr": str(wann)}
        senden(pfad, **werte, kosten_von=von, kosten_bis=bis)
    s.goto("/projekte/1")
    abschnitt(s, "Kosten")
    s.get_by_role("link", name="Zahlung planen").click()
    s.get_by_label("Wofür?").fill("Schlussrechnung")
    s.get_by_label("An wen?").fill("Badwerk Beispiel")
    s.get_by_label("Gehört zu").select_option("a1")
    s.get_by_label("Betrag").fill("3.700")
    s.get_by_label("Wann?").fill(in_tagen(45))
    s.get_by_role("button", name="Speichern").click()
    expect(s.get_by_role("status")).to_contain_text("Zahlung gespeichert")
    senden("/finanzen/ziele/neu", name="Warm durch den Winter", projekt="6")


def entsperren(seite):
    seite.get_by_label("Passwort").fill(PASSWORT)
    seite.get_by_role("button", name="Weiter").click()
    expect(seite).not_to_have_url(re.compile("entsperren"))


def abschnitt(s, name):
    """Am Handy zeigt ein großes Projekt immer nur einen Abschnitt."""
    s.locator(".sprung").get_by_role("link", name=name).click()


def projekte_fuellen(s):
    """Ein laufendes Bad mit Angeboten und Rechnungen, eine Idee, ein fertiges Zimmer."""

    def tag(plus):
        return (heute() + timedelta(days=plus)).isoformat()

    s.goto("/projekte")
    pruefen(s, "handy", "light", "projekte-anfang")
    for teil in ("liste", "jahre"):
        s.goto(f"/projekte/plan?teil={teil}")
        pruefen(s, "handy", "light", f"plan-leer-{teil}")
    s.goto("/projekte")
    s.get_by_role("button", name="Bad renovieren").click()
    expect(s.get_by_role("status")).to_contain_text("Schritten zum Anpassen")
    s.get_by_role("button", name="Los geht es").click()
    s.get_by_role("button", name="Wünsche sammeln").click()
    haken = s.get_by_role("button", name="Wünsche sammeln und Maße aufschreiben wieder öffnen")
    expect(haken).to_be_focused()
    s.get_by_role("button", name="Budget festlegen erledigt").click()
    expect(s.get_by_text("2 von 11 erledigt")).to_be_visible()
    zeile = s.get_by_role("listitem").filter(has_text="Angebote für Sanitär")
    zeile.get_by_text("Ändern", exact=True).click()
    s.screenshot(path=f"{BILDER}/projekte-schritt.png") if BILDER else None
    s.locator("#faellig-3").fill(tag(0))
    zeile.get_by_role("button", name="Speichern").click()
    for firma, preis, wofuer, plus in (
        ("Badwerk Beispiel", "11.900", "Sanitär", 40),
        ("Rohr und Wanne", "13.250", "Sanitär", 5),
        ("Fliesen Muster", "4.800", "Fliesen", 3),
    ):
        s.goto("/projekte/1/angebote/neu")
        s.get_by_label("Firma").fill(firma)
        s.get_by_label("Preis").fill(preis)
        s.get_by_label("Wofür?").fill(wofuer)
        s.get_by_label("Gültig bis").fill(tag(plus))
        s.get_by_label("Link").fill("https://dokumente.example/angebot")
        s.get_by_label("Notiz").fill("Mit Entsorgung, ohne Armaturen")
        s.get_by_role("button", name="Speichern").click()
    s.get_by_role("link", name="Badwerk Beispiel den Zuschlag erteilen").click()
    s.get_by_role("button", name="Nur erteilen").click()
    s.goto("/projekte/1/bearbeiten")
    s.get_by_label("Wann?").fill("Frühjahr")
    s.get_by_label("Budget").fill("18.000")
    s.get_by_label("Notiz").fill("Dusche ohne Stufe, Handtuchheizung.")
    s.get_by_role("button", name="Speichern").click()
    for firma, preis, lohn, bezahlt in (
        ("Badwerk Beispiel", "5.000", "2.400", ""),
        ("Badwerk Beispiel", "3.200,40", "1.850", tag(0)),
        ("Baumarkt", "84,90", "", tag(0)),
    ):
        s.goto("/projekte/1/rechnungen/neu")
        s.get_by_label("Gehört zu").select_option("a1" if firma != "Baumarkt" else "0")
        s.get_by_label("Firma oder Laden").fill(firma)
        s.get_by_label("Betrag").fill(preis)
        s.get_by_label("Davon Lohn").fill(lohn)
        s.get_by_label("Bezahlt am").fill(bezahlt)
        s.get_by_role("button", name="Speichern").click()
    for idee in ("Hochbeet bauen", "Zimmer oben", "Markise für die Terrasse"):
        s.goto("/projekte")
        s.get_by_label("Was habt ihr vor?").fill(idee)
        s.get_by_label("Was habt ihr vor?").press("Enter")
        expect(s.get_by_role("status")).to_contain_text("Idee gemerkt")
    s.goto("/projekte/3/fertig")
    s.get_by_label("Gewährleistung").select_option("5")
    s.get_by_label("Was verbaut wurde").fill(
        "Wandfarbe Salbei, seidenmatt\nSockelleiste Eiche 58 mm"
    )
    s.get_by_role("button", name="Fertig").click()
    s.goto("/projekte")
    s.get_by_text("Mit fertigen Schritten beginnen").click()
    s.get_by_role("button", name="Garten oder Terrasse").click()
    s.goto("/")
    s.get_by_text("weitere zeigen").filter(visible=True).click()
    name = "Angebote für Sanitär, Fliesen und Elektro einholen"
    s.get_by_role("button", name=f"{name} erledigt").click()
    s.get_by_role("button", name=f"Rückgängig: {name}").click()
    expect(s.get_by_role("button", name=f"{name} erledigt")).to_be_visible()


def grossprojekt(s):
    """Ein Dach mit drei Angeboten: vergleichen, Zuschlag, Zahlungen, Nachtrag, Akten, Mangel."""
    r = s.request.post("/projekte", form={"name": "Dach neu decken", "vorlage": ""})
    assert r.ok
    s.goto("/projekte/10")
    pruefen(s, "handy", "light", "gross-anfang")
    for schritt in ("Dachdecker aussuchen", "Gerüst steht", "Ziegel liefern", "Dach gedeckt"):
        s.request.post("/projekte/10/schritte", form={"name": schritt})
    s.request.post("/projekte/10/stand", form={"stand": "laeuft"})
    skonto = "30/40/30, 2 % Skonto innerhalb von 10 Tagen"
    for firma, preis, mehr in (
        ("Dachdeckerei Hochoben", "21.400", {"lohn": "9.800", "bedingungen": skonto}),
        ("Ziegel und Balken Beispiel GmbH", "19.900", {"gueltig": in_tagen(5)}),
        ("Zimmerei Muster", "23.150", {"lohn": "11.000", "beginn": in_tagen(60)}),
    ):
        form = {"firma": firma, "betrag": preis, "wofuer": "Dach", **mehr}
        assert s.request.post("/projekte/10/angebote/neu", form=form).ok
    solar = {"firma": "Solar Beispiel", "betrag": "7.000", "wofuer": "Solar"}
    assert s.request.post("/projekte/10/angebote/neu", form=solar).ok
    s.goto("/projekte/10")
    s.get_by_role("link", name="Vergleichen").click()
    dach = s.get_by_role("region", name="Dach")
    dach.get_by_label("Neuer Punkt").fill("Demontage und Entsorgung enthalten?")
    dach.get_by_role("button", name="Hinzufügen").click()
    dach.get_by_text("Eigene Punkte").click()
    dach.get_by_label("Neuer Punkt").fill("Gerüst enthalten?")
    dach.get_by_role("button", name="Hinzufügen").click()
    s.get_by_role("link", name="Angebot von Dachdeckerei Hochoben ergänzen").click()
    s.get_by_role("combobox", name="Enthalten?").first.select_option("ja")
    s.get_by_role("combobox", name="Enthalten?").last.select_option("nein")
    s.get_by_label("Aufschlag").last.fill("1.200")
    s.get_by_label("Anmerkung").last.fill("Bauseits, steht auf Seite 2")
    pruefen(s, "handy", "light", "gross-angebot-punkte")
    s.get_by_role("button", name="Speichern").click()
    s.goto("/projekte/10/vergleich")
    pruefen(s, "handy", "light", "gross-vergleich-offen")
    s.get_by_role("link", name="Dachdeckerei Hochoben den Zuschlag erteilen").click()
    s.get_by_label("Warum dieses?").fill("Demontage dabei, früher Termin")
    pruefen(s, "handy", "light", "gross-zuschlag")
    s.get_by_role("button", name="Erteilen und Zahlungen planen").click()
    expect(s.get_by_text("Vorschlag aus den Zahlungsbedingungen")).to_be_visible()
    erste = s.get_by_role("group", name="1. Zahlung")
    expect(erste.get_by_label("Prozent")).to_have_value("30")
    erste.get_by_label("Termin").fill(in_tagen(3))
    s.get_by_role("group", name="2. Zahlung").get_by_label("Oder nach Schritt").select_option(
        "Ziegel liefern"
    )
    pruefen(s, "handy", "light", "gross-zahlungsplan")
    s.get_by_role("button", name="Zahlungen anlegen").click()
    s.get_by_role("link", name="Rechnung oder Beleg").click()
    s.get_by_label("Gehört zu").select_option("5")
    s.get_by_label("Betrag").fill("6.420")
    s.get_by_label("Davon Lohn").fill("2.900")
    s.get_by_text("Skonto, Einbehalt, Schlussrechnung").click()
    s.get_by_label("Skonto in Prozent").fill("2")
    s.get_by_label("Skonto bis").fill(in_tagen(6))
    pruefen(s, "handy", "light", "gross-rechnung")
    s.get_by_role("button", name="Speichern").click()
    s.goto("/projekte/10")
    abschnitt(s, "Kosten")
    pruefen(s, "handy", "light", "gross-skonto-moeglich")
    s.get_by_role("button", name="mit Skonto bezahlt").click()
    expect(s.get_by_text("Skonto ist abgezogen")).to_be_visible()
    for was, grund, betrag in (
        ("Morsche Sparren tauschen", "Zeigte sich erst beim Abdecken", "1.850"),
        ("Dachfenster größer", "", "640"),
    ):
        s.goto("/projekte/10/nachtraege/neu")
        s.get_by_label("Was kommt dazu?").fill(was)
        s.get_by_label("Warum?").fill(grund)
        s.get_by_label("Betrag").fill(betrag)
        s.get_by_role("button", name="Speichern").click()
    s.get_by_role("button", name="Morsche Sparren tauschen freigeben").click()
    s.request.post("/projekte/10/bearbeiten", form={
        "name": "Dach neu decken", "stand": "laeuft", "budget": "25.000",
        "foerderung": "3.000", "foerderung_am": in_tagen(120),
    })  # fmt: skip
    # Unterlagen aus Paperless: suchen, anhängen, hochladen
    s.goto("/projekte/10/unterlagen")
    pruefen(s, "handy", "light", "gross-unterlagen-leer")
    s.get_by_role("searchbox", name="Suchen").fill("rechnung")
    s.get_by_role("button", name="Suchen").click()
    s.get_by_label("Art: Rechnung Treppenhaus streichen").select_option("Rechnung")
    s.get_by_role("button", name="Rechnung Treppenhaus streichen anhängen").click()
    expect(s.get_by_role("status")).to_contain_text("gehört jetzt zu „Dach neu decken“")
    pdf = {"name": "statik.pdf", "mimeType": "application/pdf", "buffer": PDF}
    s.get_by_label("Foto oder PDF").set_input_files(pdf)
    s.get_by_label("Was ist es?").select_option("Plan")
    s.get_by_role("button", name="An Paperless schicken").click()
    expect(s.get_by_role("status")).to_contain_text("An Paperless geschickt")
    # Tagebuch mit Foto, dann ein Mangel
    foto = io.BytesIO()
    Image.linear_gradient("L").resize((1200, 900)).convert("RGB").save(foto, "JPEG")
    bild = {"name": "dach.jpg", "mimeType": "image/jpeg", "buffer": foto.getvalue()}
    s.goto("/projekte/10/tagebuch")
    pruefen(s, "handy", "light", "gross-tagebuch-leer")
    s.get_by_label("Was war?").fill("Gerüst steht, alte Ziegel sind ab.\nLattung sieht gut aus.")
    s.get_by_label("Fotos").set_input_files([bild, bild])
    s.get_by_role("button", name="Eintragen").click()
    expect(s.get_by_role("status")).to_contain_text("Eintrag gespeichert")
    s.get_by_label("Was war?").fill("Regenrinne tropft an der Ecke")
    s.get_by_label("Das ist ein Mangel").check()
    s.get_by_label("Beheben bis").fill(in_tagen(4))
    s.get_by_role("button", name="Eintragen").click()
    expect(s.get_by_role("heading", name="Offene Mängel")).to_be_visible()
    s.goto("/projekte/abnahme/4")
    s.get_by_label("Abnahme am").fill(in_tagen(5))
    s.get_by_label("Gewährleistung ab der Abnahme").select_option("5")
    s.get_by_role("button", name="Speichern").click()
    abschnitt(s, "Schritte")
    s.get_by_role("button", name="Dachdecker aussuchen erledigt").click()
    expect(s.get_by_text("1 von 4 erledigt")).to_be_visible()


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
    # die Rechnung nicht noch einmal eintippen: aus dem Dokument ins Projekt
    s.goto("/dokumente/1")
    s.get_by_text("Übernehmen in einen anderen Bereich").click()
    pruefen(s, "handy", "light", "dokumente-uebernehmen")
    s.get_by_role("listitem").filter(has_text="Bad renovieren").get_by_role(
        "link", name="Rechnung"
    ).click()
    expect(s.get_by_label("Firma oder Laden")).to_have_value("Stadtwerke Beispiel")
    expect(s.get_by_label("Betrag")).to_have_value("84,50")


@pytest.fixture(scope="session")
def zustand(browser, server):
    """Klickt sich einmal durch die ganze Einrichtung, am Handy."""
    url, code = server
    kontext = browser.new_context(
        base_url=url, viewport={"width": 390, "height": 844}, color_scheme="light"
    )
    s = kontext.new_page()
    s.set_default_timeout(15000)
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
        "Haushalt",
        "Essen",
        "Finanzen",
        "Projekte",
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
        ("Sprachmodell", OPENROUTER, TOKEN),
    ):
        karte = s.get_by_role("region", name=titel)
        if titel != "Sprachmodell":  # OpenRouter ist schon ausgewählt, die Modelle auch
            karte.get_by_label("Adresse", exact=True).fill(adresse)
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
    s.get_by_label("Süd", exact=True).fill("20")
    s.get_by_label("Album mit deinen Astrobildern").select_option("Sternenhimmel")
    s.get_by_role("button", name="Speichern", exact=True).click()
    expect(s.get_by_role("status")).to_contain_text("Astro gespeichert")
    s.goto("/astro/objekte/m31")
    s.get_by_label("Belichtet, in Minuten").fill("95")
    s.get_by_label("Notiz").fill("Klarer Himmel, wenig Wind.\nBeim nächsten Mal als Mosaik.")
    s.get_by_role("button", name="Festhalten").click()
    expect(s.get_by_text("1 Std. 35 Min. belichtet")).to_be_visible()
    s.goto("/astro/aufnahmen")
    neu = s.get_by_role("region", name="Neue Bilder aus Immich")
    expect(neu.get_by_label("Objekt").first).to_have_value("M42")
    neu.get_by_role("button", name="Festhalten").first.click()
    expect(s.get_by_role("status")).to_contain_text("Aufnahme mit Bild")
    s.goto("/einstellungen")
    expect(s.get_by_text("verbunden", exact=True)).to_have_count(4)
    s.get_by_role("link", name="Hinweise fürs Haus").click()
    s.get_by_label("Schalter „Müll steht draußen“").select_option("Tonne steht an der Straße")
    s.get_by_label("Sensor mit der Warnstufe").select_option("Warnstufe Wind")
    s.get_by_role("button", name="Speichern", exact=True).click()
    expect(s.get_by_role("status")).to_contain_text("Hinweise gespeichert")
    s.get_by_text("Messwert hinzufügen").click()
    s.get_by_label("So heißt es unter „Zu tun“").fill("Filter wechseln")
    s.get_by_label("Wert in Home Assistant").select_option("Filter Rest")
    s.get_by_label("dieser Schwelle liegt").fill("20")
    s.get_by_role("button", name="Hinzufügen").click()
    expect(s.get_by_text("unter 20, jetzt 12 %")).to_be_visible()
    lernen(s)
    haushalt_fuellen(s)
    essen_fuellen(s)
    finanzen_fuellen(s)
    projekte_fuellen(s)
    plan_fuellen(s)
    dokumente(s)
    grossprojekt(s)
    stand = kontext.storage_state()
    kontext.close()
    return stand


def startseite_am_handy(s):
    """Kurz: der Tag, drei Aufgaben und je Bereich höchstens eine kleine Kachel."""
    for kennung in ("haushalt", "dokumente", "essen", "energie", "lernen", "foto"):
        expect(s.locator(f".platz-{kennung} .handykachel")).to_be_visible()
    expect(s.locator(".bild img")).to_have_js_property("naturalWidth", 1)
    zeilen = s.locator(".zu-tun li:not(.erledigt)").filter(visible=True)
    expect(zeilen).to_have_count(3)
    s.get_by_text("weitere zeigen").filter(visible=True).click()
    assert zeilen.count() > 3
    expect(s.get_by_text("Altglas wegbringen")).to_be_visible()
    s.get_by_text("Weniger zeigen").click()
    expect(zeilen).to_have_count(3)
    # Ein Tipp auf den Tag zeigt, was dort steht
    termin = s.locator(".tagesplan").get_by_text("Elternabend")
    tage = s.locator(".tagewahl-woche label.voll")
    gefunden = False
    for i in range(tage.count()):
        tage.nth(i).click()
        gefunden = gefunden or termin.is_visible()
    assert gefunden
    s.locator(".tagewahl-woche label").first.click()
    hoehe = s.evaluate("document.documentElement.scrollHeight")
    assert hoehe < 2.2 * 844, f"{hoehe} px sind zu viel zum Wischen"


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
            expect(seite.get_by_text("Sturmböen bis zum Abend")).to_be_visible()
            if groesse == "handy":
                startseite_am_handy(seite)
            else:
                sichtbar = seite.get_by_text("Elternabend").filter(visible=True)
                expect(sichtbar.last).to_be_visible()
                expect(seite.get_by_text("120 €")).to_be_visible()
                bild = seite.locator(".foto img")
                expect(bild).to_have_js_property("naturalWidth", 1)
                expect(seite.get_by_text("lädt den Akku")).to_be_visible()
                expect(seite.get_by_text("Astro heute Nacht")).to_be_visible()
                expect(seite.get_by_role("link", name="Weiterlernen")).to_be_visible()
                expect(seite.get_by_text("Altglas wegbringen")).to_be_visible()
                expect(seite.get_by_role("button", name="Abhaken: Milch")).to_be_visible()
                expect(seite.get_by_role("heading", name="Neue Post")).to_be_visible()
                assert not seite.locator(".handykachel").filter(visible=True).count()
            einzeln = [t for t in teile if not t.endswith("/anstehend")]
            assert len(einzeln) == 10, "jeder Teil wird genau einmal geladen"
        if pfad == "/haushalt/woche":
            expect(seite.get_by_text("Elternabend")).to_be_visible()
        if pfad == "/lernen/karten":
            expect(seite.get_by_text("Antwort zeigen")).to_be_visible()
        if pfad.startswith("/dokumente/neu") or pfad == "/dokumente":
            expect(seite.get_by_text("Einladung zum Sommerfest")).to_be_visible()
        if pfad == "/astro/aufnahmen":
            expect(seite.get_by_role("heading", name="Neue Bilder aus Immich")).to_be_visible()
        if pfad == "/astro":
            expect(seite.get_by_text("Punkte je Stunde")).to_be_visible()
        pruefen(seite, groesse, schema, re.sub(r"\W+", "-", pfad.strip("/")) or "start")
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
            tag = f"{heute() - timedelta(days=30 * i):%d.%m.%Y}"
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


@pytest.mark.parametrize(("groesse", "schema"), [("handy", "light"), ("pc", "dark")])
def test_ausgabe_von_der_startseite(browser, server, zustand, groesse, schema):
    breite, hoehe = GROESSEN[groesse]
    kontext = browser.new_context(
        base_url=server[0],
        viewport={"width": breite, "height": hoehe},
        color_scheme=schema,
        storage_state=zustand,
    )
    seite, frage = kontext.new_page(), "/einstellungen/finanzen-nachfrage"
    try:
        assert seite.request.post(frage, form={"passwort": PASSWORT}).ok
        seite.goto("/")
        if groesse == "handy":
            seite.get_by_role("link", name="Eintragen").click()
            blatt = seite.get_by_role("dialog")
            blatt.get_by_role("link", name="Ausgabe").click()
            expect(blatt.get_by_label("Betrag")).to_be_focused()
            seite.screenshot(path=f"{BILDER}/eintragen-ausgabe.png") if BILDER else None
        else:
            expect(seite.get_by_role("heading", name="Ausgabe eintragen")).to_be_visible()
            expect(seite.locator("#einkauf")).to_be_visible()
            pruefen(seite, groesse, schema, "start-ausgabe")
        wo = blatt if groesse == "handy" else seite
        wo.get_by_label("Betrag").fill("3,20")
        wo.get_by_role("button", name="Freizeit").click()
        expect(seite.get_by_role("status")).to_contain_text("3,20\u00a0€ bei Freizeit eingetragen")
        assert seite.url.rstrip("/") == server[0].rstrip("/")
    finally:
        seite.request.post(frage, form={"an": "true"})
        kontext.close()


GROSSE_SCHRIFT = [(b, s) for s in (24, 32) for b in (360, 390, 820, 1440, 1920)]

ZU_BREIT = """breite => {
  const name = e => e.tagName.toLowerCase() + (e.className?.baseVal ?? e.className ? '.' + String(
    e.className?.baseVal ?? e.className).trim().replace(/\\s+/g, '.') : '');
  const alle = [...document.querySelectorAll('body *')].filter(
    e => e.offsetParent && !e.closest('.nur-sr, table, .leiste'));
  const raus = document.documentElement.scrollWidth <= breite ? [] : ['zu breit',
    ...alle.filter(e => e.getBoundingClientRect().right > breite + 1).slice(0, 4).map(name)];
  // Text, der aus seinem Knopf oder Feld ragt, überdeckt den Nachbarn
  const eng = [...document.querySelectorAll('.knopf, .zuhause-punkte a, .tag, .naechte li, .marke')]
    .filter(e => e.offsetParent && !e.closest('.leiste') && e.scrollWidth > e.clientWidth + 2)
    .slice(0, 4).map(e => name(e) + ': ' + e.textContent.trim().slice(0, 30));
  // Ein Buchstabe je Zeile passt zwar, ist aber unlesbar. Ein kurzes Wort ist nur kurz
  const schmal = [...document.querySelectorAll('.text')]
    .filter(e => e.offsetParent && e.textContent.trim())
    .filter(e => e.clientWidth && e.clientWidth < 3 * parseFloat(getComputedStyle(e).fontSize))
    .filter(e => e.clientHeight > 2 * parseFloat(getComputedStyle(e).fontSize))
    .slice(0, 4).map(e => 'schmal ' + e.textContent.trim().slice(0, 30));
  const leiste = [...document.querySelectorAll('.zuhause-punkte a')].filter(e => e.offsetParent)
    .filter(e => e.getBoundingClientRect().right > breite).map(e => e.textContent.trim());
  return [...raus, ...eng, ...schmal, ...leiste];
}"""


@pytest.mark.parametrize(("breite", "schrift"), GROSSE_SCHRIFT)
def test_grosse_schrift(browser, server, zustand, breite, schrift):
    """Grundschrift des Geräts auf 150 und 200 Prozent: Nichts ragt hinaus oder in den Nachbarn."""
    b = browser.browser_type.launch(args=[f"--blink-settings=defaultFontSize={schrift}"])
    try:
        s = b.new_page(
            base_url=server[0], viewport={"width": breite, "height": 900}, storage_state=zustand
        )
        s.set_default_timeout(10000)
        schlecht = {}
        for pfad in SEITEN:
            assert s.goto(pfad).status == 200
            if "/entsperren" in s.url:
                entsperren(s)
            s.wait_for_load_state("networkidle")
            if BILDER:
                name = re.sub(r"\W+", "-", pfad.strip("/")) or "start"
                s.screenshot(path=f"{BILDER}/{name}-{breite}-{schrift}.png", full_page=True)
            if funde := s.evaluate(ZU_BREIT, breite):
                schlecht[pfad] = funde
        assert s.evaluate("getComputedStyle(document.documentElement).fontSize") == f"{schrift}px"
    finally:
        b.close()
    assert not schlecht, "\n".join(f"{k}: {v}" for k, v in schlecht.items())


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


@pytest.mark.parametrize(
    ("groesse", "schema"), [("handy", "light"), ("ipad-quer", "light"), ("ipad-quer", "dark")]
)
def test_kochen(browser, server, zustand, groesse, schema):
    """Schritt für Schritt, der Wecker übersteht das Neuladen und meldet sich."""
    breite, hoehe = GROESSEN[groesse]
    kontext = browser.new_context(
        base_url=server[0],
        viewport={"width": breite, "height": hoehe},
        color_scheme=schema,
        storage_state=zustand,
    )
    s, fehler = kontext.new_page(), []
    s.on("pageerror", lambda e: fehler.append(str(e)))
    s.on("console", lambda m: fehler.append(m.text) if m.type == "error" else None)
    s.clock.install()
    try:
        s.goto("/essen/rezepte/1/kochen")
        expect(s.locator(".kochschritt:visible")).to_have_count(1)
        expect(s.get_by_role("button", name="Zurück")).to_be_disabled()
        s.get_by_role("button", name="Weiter").click()
        expect(s.get_by_role("heading", name="Schritt 2 von 3")).to_be_visible()
        s.get_by_role("button", name="20 Minuten stellen").click()
        wecker = s.get_by_role("list", name="Wecker")
        expect(wecker).to_contain_text("Schritt 2: noch 20:00")
        s.clock.run_for(61_000)
        expect(wecker).to_contain_text("noch 18:59")
        if BILDER:
            s.screenshot(path=f"{BILDER}/essen-kochen-wecker-{groesse}-{schema}.png")
        s.reload()
        expect(s.get_by_role("heading", name="Schritt 2 von 3")).to_be_visible()
        expect(wecker).to_contain_text("noch 18:5")
        s.get_by_role("button", name="Weiter").click()
        expect(s.get_by_role("button", name="Weiter")).to_be_hidden()
        s.clock.run_for(20 * 60_000)
        expect(s.get_by_role("alert")).to_have_text("Schritt 2: Die Zeit ist um")
        s.get_by_role("button", name="Wecker für Schritt 2 stoppen").click()
        expect(wecker).to_be_hidden()
        s.get_by_role("link", name="Fertig").click()
        s.wait_for_url("**/essen")
        assert not fehler
    finally:
        kontext.close()


TEILEN = """
window.geteilt = [];
navigator.canShare = () => true;
navigator.share = async ({files}) => {
  const [f] = files, kopf = await f.slice(0, 5).text();
  if (!window.geteilt.length && window.erstVerweigern) {
    window.erstVerweigern = false;
    throw new DOMException("zu spät", "NotAllowedError");
  }
  window.geteilt.push([f.name, f.type, kopf]);
};
"""


def geteilt(s, anzahl):
    """Von Hand gewartet, wait_for_function verbietet die Sicherheitsregel der Seite."""
    for _ in range(100):
        if s.evaluate("window.geteilt.length") == anzahl:
            return
        s.wait_for_timeout(50)
    raise AssertionError(s.evaluate("window.geteilt"))


@pytest.mark.parametrize("als_app", [False, True])
def test_rezept_weitergeben_am_handy(browser, server, zustand, als_app):
    kontext = browser.new_context(
        base_url=server[0],
        viewport={"width": 390, "height": 844},
        has_touch=True,
        is_mobile=True,
        storage_state=zustand,
    )
    kontext.add_init_script(TEILEN)
    if als_app:
        kontext.add_init_script("Object.defineProperty(navigator, 'standalone', {value: true})")
    s = kontext.new_page()
    try:
        s.goto("/essen/rezepte/7")
        expect(s.get_by_text("Aufnehmen")).to_have_count(1)
        s.evaluate("window.erstVerweigern = true")
        s.get_by_role("button", name="Teilen").tap()
        expect(s.get_by_text("Bitte noch einmal antippen")).to_be_visible()
        s.get_by_role("button", name="Teilen").tap()
        geteilt(s, 1)
        datei = ["Kirschkuchen vom Blech.pdf", "application/pdf", "%PDF-"]
        assert s.evaluate("window.geteilt") == [datei]
        # nach dem Ändern der Menge gibt es den Knopf noch, das PDF folgt der Menge
        s.get_by_role("link", name="Größere Menge").tap()
        expect(s.get_by_text("2 Springformen 26 cm").first).to_be_visible()
        with s.expect_request("**/essen/rezepte/7/pdf?p=2"):
            s.get_by_role("button", name="Teilen").tap()
        geteilt(s, 2)
        if als_app:  # kein Fenster ohne Zurück, beides geht ins Teilen-Menü
            for i, name in enumerate(("PDF laden", "Drucken"), 1):
                s.get_by_role("link", name=name).tap()
                geteilt(s, 2 + i)
            assert len(kontext.pages) == 1
        else:
            with s.expect_download() as laden:
                s.get_by_role("link", name="PDF laden").tap()
            assert laden.value.suggested_filename == "Kirschkuchen vom Blech.pdf"
        assert "/essen/rezepte/7" in s.url and "pdf" not in s.url
        s.goto("/essen/heft")
        s.get_by_label("Titel").fill("Für Oma")
        s.get_by_role("button", name="Teilen").tap()
        geteilt(s, 1)
        assert s.evaluate("window.geteilt[0][0]") == "Für Oma.pdf"
    finally:
        kontext.close()


def test_rezept_drucken_am_pc(browser, server, zustand):
    kontext = browser.new_context(base_url=server[0], storage_state=zustand)
    kontext.add_init_script("Object.defineProperty(navigator, 'pdfViewerEnabled', {value: true})")
    s, fehler = kontext.new_page(), []
    s.on("console", lambda m: fehler.append(m.text) if m.type == "error" else None)
    try:
        s.goto("/essen/rezepte/7?p=2")
        expect(s.get_by_text("Aufnehmen")).to_be_hidden()
        with s.expect_request("**/essen/rezepte/7/pdf?p=2&zeigen=1"):
            s.get_by_role("link", name="Drucken").click()
        expect(s.locator(".druckrahmen")).to_have_count(1)
        assert not [f for f in fehler if "Security Policy" in f or "frame" in f]
        s.goto("/essen/heft")
        with s.expect_download() as laden:
            s.get_by_role("button", name="PDF laden").click()
        assert laden.value.suggested_filename == "Unsere Rezepte.pdf"
    finally:
        kontext.close()


@pytest.fixture
def angemeldet(browser, server, zustand):
    """Öffnet eine Seite in der gewünschten Größe."""
    offen = []

    def oeffnen(groesse, pfad):
        breite, hoehe = GROESSEN[groesse]
        kontext = browser.new_context(
            base_url=server[0],
            viewport={"width": breite, "height": hoehe},
            storage_state=zustand,
        )
        offen.append(kontext)
        s = kontext.new_page()
        s.goto(pfad)
        return s

    yield oeffnen
    for kontext in offen:
        kontext.close()


@pytest.mark.parametrize("groesse", GROESSEN)
def test_karteikarte_springt_nicht(angemeldet, groesse):
    s = angemeldet(groesse, "/lernen/karten")
    karte, zeigen = s.locator("#abfrage"), s.get_by_text("Antwort zeigen")
    vorher = karte.bounding_box(), s.locator("#t-frage").bounding_box(), zeigen.bounding_box()["y"]
    zeigen.click()
    gut = s.get_by_role("button", name="Gut")
    nachher = karte.bounding_box(), s.locator("#t-frage").bounding_box(), gut.bounding_box()["y"]
    assert nachher == vorher


@pytest.mark.parametrize("groesse", GROESSEN)
def test_quellen_und_tutor_neben_der_lektion(angemeldet, groesse):
    s = angemeldet(groesse, "/lernen/lektion/14")
    neben, text = s.locator("#neben"), s.locator(".lektion-haupt")
    if GROESSEN[groesse][0] < 1024:
        assert neben.bounding_box()["y"] > text.bounding_box()["y"] + text.bounding_box()["height"]
        s.goto("/lernen/lektion/14?schritt=fertig")
        expect(neben).to_be_hidden()
        return
    assert neben.bounding_box()["x"] > text.bounding_box()["x"] + text.bounding_box()["width"]
    # Ein langer Tutortext neben einer noch längeren Lektion: Das Ende ist mitten im Lesen zu sehen
    s.evaluate("""() => {
        const fuelle = (e, n) => e.append(...Array.from({length: n}, () => {
            const p = document.createElement("p"); p.textContent = "Zeile"; return p; }));
        fuelle(document.querySelector("#tutor"), 40);
        fuelle(document.querySelector(".lektion-haupt"), 120);
    }""")
    hoehe = GROESSEN[groesse][1]
    s.mouse.move(100, 400)
    s.mouse.wheel(0, 2000)
    ende = s.locator("#tutor > p").last
    expect(ende).to_be_in_viewport()
    assert neben.bounding_box()["y"] < 0
    assert hoehe - 40 < neben.bounding_box()["y"] + neben.bounding_box()["height"] < hoehe
    # Wer beim Bewerten fragt, bleibt dort
    s.goto("/lernen/lektion/14?schritt=fertig")
    expect(neben).to_be_visible()
    assert s.locator("#tutor input[name=schritt]").first.input_value() == "fertig"


@pytest.mark.parametrize(("groesse", "reihen"), [("handy", 7), ("ipad-quer", 1), ("pc", 1)])
def test_wochenplan_sieben_nebeneinander(angemeldet, groesse, reihen):
    s = angemeldet(groesse, "/essen")
    oben = s.locator(".plantag").evaluate_all("t => t.map(e => e.getBoundingClientRect().top)")
    assert len(oben) == 7 and len(set(oben)) == reihen


def test_essen_handy_ohne_javascript(browser, server, zustand):
    kontext = browser.new_context(
        base_url=server[0],
        viewport={"width": 360, "height": 740},
        java_script_enabled=False,
        storage_state=zustand,
    )
    s = kontext.new_page()
    try:
        s.goto("/essen/rezepte/1/kochen")
        expect(s.locator(".kochschritt:visible")).to_have_count(3)
        expect(s.get_by_role("button")).to_have_count(0)
        s.goto(f"/essen?ab={in_tagen(14)}")
        s.locator(".plantag").first.click()
        s.get_by_role("button", name="Wir kochen nicht").click()
        expect(s.locator(".plantag").first).to_contain_text("Wir kochen nicht")
        s.locator(".plantag").first.click()
        s.get_by_role("button", name="Aus dem Plan nehmen").click()
        expect(s.locator(".plantag").first).to_contain_text("Gericht aussuchen")
        s.goto(f"/essen/einkauf?ab={in_tagen(7)}")
        knopf = s.locator(".posten[aria-pressed=true]").first
        name = knopf.locator(".name").inner_text()
        knopf.click()
        aus = s.locator(".posten[aria-pressed=false]", has_text=name)
        expect(aus).to_be_visible()
        aus.click()
        # Foto und PDF gehen auch so
        s.goto("/essen/rezepte/3")
        s.get_by_label("Foto auswählen").set_input_files(grosses_foto())
        s.get_by_role("button", name="Hochladen").click()
        expect(s.get_by_text("Foto gespeichert")).to_be_visible()
        s.get_by_text("Foto ändern").click()
        s.get_by_role("button", name="Foto entfernen").click()
        expect(s.get_by_text("Foto entfernt")).to_be_visible()
        expect(s.get_by_role("button", name="Teilen")).to_be_hidden()
        with s.expect_download() as laden:
            s.get_by_role("link", name="PDF laden").click()
        assert laden.value.suggested_filename == "Ofengemüse mit Feta.pdf"
        seiten = ("", "/rezepte", "/rezepte/1", "/rezepte/7", "/holen/2", "/kategorien", "/heft")
        for pfad in (f"/essen{x}" for x in seiten):
            s.goto(pfad)
            breite = s.evaluate("document.documentElement.scrollWidth")
            assert breite <= 360, pfad
    finally:
        kontext.close()


def test_langsame_antwort_zeigt_sich(browser, server, zustand):
    """Erst nach einem Augenblick, sonst flackert jede schnelle Antwort."""
    kontext = browser.new_context(
        base_url=server[0], viewport={"width": 390, "height": 844}, storage_state=zustand
    )
    s = kontext.new_page()
    halten = []
    s.route("**/*", lambda r: halten.append(r) if r.request.method == "POST" else r.continue_())
    try:
        s.goto("/haushalt/einkauf?liste=todo.einkauf")
        s.get_by_placeholder("Was fehlt?").fill("Senf")
        s.locator("#artikel-dazu").click()
        streifen = "+getComputedStyle(document.body, '::after').opacity"
        assert s.evaluate(streifen) == 0
        s.wait_for_timeout(900)
        assert s.evaluate(streifen) == 1
        if BILDER:
            s.screenshot(path=f"{BILDER}/laedt-handy.png")
        assert float(s.locator("#artikel-dazu").evaluate("e => getComputedStyle(e).opacity")) < 0.7
        halten[0].abort()
        s.wait_for_timeout(300)
        assert s.evaluate("getComputedStyle(document.body, '::after').content") == "none"
    finally:
        kontext.close()


def test_doppelter_tipp_am_handy_traegt_nur_einmal_ein(browser, server, zustand):
    kontext = browser.new_context(
        base_url=server[0], viewport={"width": 390, "height": 844}, storage_state=zustand
    )
    seite, gesendet = kontext.new_page(), []

    def langsam(route):
        """Der zweite Tipp kommt, während der Server noch am ersten arbeitet."""
        if route.request.method == "POST":
            gesendet.append(route)
        else:
            route.continue_()

    try:
        seite.goto("/projekte")
        name = seite.locator("input[name=name]").first
        name.fill("Regentonne kaufen")
        seite.route("**/projekte", langsam)
        knopf = name.locator("xpath=ancestor::form").get_by_role("button").first
        knopf.evaluate("k => [0, 200].forEach((ms) => setTimeout(() => k.click(), ms))")
        seite.wait_for_timeout(500)
        assert len(gesendet) == 1
        gesendet[0].continue_()
        seite.unroute("**/projekte")
        expect(seite.get_by_role("status")).to_contain_text("Idee gemerkt")
        # Danach geht es normal weiter
        name.fill("Rankgitter bauen")
        name.press("Enter")
        expect(seite.get_by_text("Rankgitter bauen")).to_be_visible()
        expect(seite.get_by_role("link", name="Regentonne kaufen")).to_have_count(1)
    finally:
        kontext.close()


def test_plan_verschieben_am_pc(browser, server, zustand):
    """Mit Knopf, Auswahl und Ziehen, ohne Neuladen. Jahre und Kredit stehen am Ende wie zuvor."""
    kontext = browser.new_context(  # hoch genug, dass beim Ziehen nichts rollt
        base_url=server[0], viewport={"width": 1440, "height": 3600}, storage_state=zustand
    )
    s, fehler, jahr = kontext.new_page(), [], heute().year
    s.on("pageerror", lambda e: fehler.append(str(e)))
    s.on("console", lambda m: fehler.append(m.text) if m.type == "error" else None)

    def ruhig():
        """Neues hört erst einen Augenblick nach dem Einsetzen zu, schneller ist nur ein Test."""
        neu = ".htmx-added, .htmx-swapping, .htmx-settling, .htmx-request"
        expect(s.locator(neu)).to_have_count(0)

    try:
        s.goto("/projekte/plan?teil=jahre")
        if "/entsperren" in s.url:
            entsperren(s)
        if s.get_by_role("link", name="Finanzen aufschließen").count():
            s.get_by_role("link", name="Finanzen aufschließen").click()
            entsperren(s)
            expect(s).to_have_url(re.compile("/projekte/plan"))
        s.evaluate("window.geblieben = true")
        namen = s.locator(".rang .text > a:first-child")
        vorher = namen.all_text_contents()
        hoch = s.get_by_role("button", name="Einfahrt pflastern nach oben")
        hoch.click()
        platz = vorher.index("Einfahrt pflastern")
        expect(namen.nth(platz - 1)).to_have_text("Einfahrt pflastern")
        expect(hoch).to_be_focused()
        ruhig()
        s.get_by_role("button", name="Einfahrt pflastern nach unten").click()
        expect(namen).to_have_text(vorher)
        # Ziehen: auf eine Zeile und auf ein Jahr
        zeile = s.locator("[data-zieh]").filter(has_text="Einfahrt pflastern")
        ruhig()
        zeile.drag_to(s.locator("[data-zieh]").first, source_position={"x": 12, "y": 12})
        expect(namen.first).to_have_text("Einfahrt pflastern")
        ruhig()
        zeile.drag_to(s.locator(f"#j-{jahr + 4}"), source_position={"x": 12, "y": 12})
        meldung = s.locator(".plan-jahre [role=status]")
        expect(meldung).to_contain_text(f"„Einfahrt pflastern“ steht jetzt in {jahr + 4}")
        ruhig()
        s.get_by_role("button", name="Rückgängig").click()
        expect(meldung).to_contain_text("Zurückgenommen")
        ruhig()
        wahl = s.get_by_label("Jahr: Einfahrt pflastern", exact=True)
        expect(wahl).to_have_value(str(jahr + 5))
        wahl.select_option(str(jahr + 3))
        expect(s.locator(f"#j-{jahr + 3}")).to_contain_text("Einfahrt pflastern")
        ruhig()
        s.get_by_role("button", name="Einfahrt pflastern ein Jahr später").click()
        expect(meldung).to_contain_text(f"steht jetzt in {jahr + 4}")
        ruhig()
        s.get_by_label("Jahr: Einfahrt pflastern", exact=True).select_option(str(jahr + 5))
        expect(s.locator(f"#j-{jahr + 5}")).to_contain_text("Einfahrt pflastern")
        ruhig()
        s.get_by_role("button", name=re.compile("finanzieren$")).first.click()
        expect(meldung).to_contain_text("finanziert: jetzt")
        assert not fehler
        if BILDER:  # das Bild selbst setzt einen Stil in die Seite, den die Sperre meldet
            s.screenshot(path=f"{BILDER}/plan-finanziert-pc-light.png", full_page=True)
        ruhig()
        s.get_by_role("button", name="Rückgängig").click()
        expect(meldung).to_contain_text("Zurückgenommen")
        assert s.evaluate("window.geblieben")
    finally:
        kontext.close()


@pytest.mark.parametrize("schema", ["light", "dark"])
@pytest.mark.parametrize("groesse", GROESSEN)
def test_sprachmodell_auswaehlen(browser, server, zustand, groesse, schema):
    """Auswahl, eigenes Modell und der Hinweis auf den Nachfolger, alles ohne JavaScript."""
    breite, hoehe = GROESSEN[groesse]
    kontext = browser.new_context(
        base_url=server[0],
        viewport={"width": breite, "height": hoehe},
        color_scheme=schema,
        storage_state=zustand,
        java_script_enabled=False,
    )
    s = kontext.new_page()

    def bild(name):
        if BILDER:
            karte.screenshot(path=f"{BILDER}/sprachmodell-{name}-{groesse}-{schema}.png")

    try:
        s.goto("/einstellungen/verbindungen/sprachmodell")
        karte = s.get_by_role("region", name="Zugang")
        neu = karte.locator("#sprachmodell-schluessel")  # Ersetzen geht auch ohne JavaScript
        expect(karte.get_by_text("Ist gespeichert")).to_be_visible()
        expect(neu).to_be_hidden()
        karte.get_by_text("Ersetzen").click()
        expect(neu).to_be_visible()
        karte.get_by_text("Doch nicht").click()
        wahl = karte.get_by_label("Lektionen und Tutor")
        kennung = karte.locator("#sprachmodell-lektion-anderes")
        expect(wahl).to_have_value("~anthropic/claude-sonnet-latest")
        expect(kennung).to_be_hidden()
        bild("auswahl")
        wahl.select_option("anderes")
        kennung.fill("anthropic/claude-sonnet-5.5")
        bild("anderes")
        karte.get_by_role("button", name="Prüfen und speichern").click()
        expect(karte.get_by_text("Neuer in derselben Reihe")).to_be_visible()
        expect(wahl).to_have_value("anthropic/claude-sonnet-5.5")
        bild("nachfolger")
        karte.get_by_role("button", name="Auf Claude Sonnet 5.6 wechseln").click()
        expect(wahl).to_have_value("anthropic/claude-sonnet-5.6")
        wahl.select_option("~anthropic/claude-sonnet-latest")
        karte.get_by_role("button", name="Prüfen und speichern").click()
        expect(s.get_by_role("status")).to_contain_text("Sprachmodell ist verbunden")
    finally:
        kontext.close()


@pytest.mark.parametrize("schema", ["light", "dark"])
@pytest.mark.parametrize("groesse", GROESSEN)
def test_leiste_und_eintragen(browser, server, zustand, groesse, schema):
    breite, hoehe = GROESSEN[groesse]
    kontext = browser.new_context(
        base_url=server[0],
        viewport={"width": breite, "height": hoehe},
        color_scheme=schema,
        storage_state=zustand,
    )
    s, fehler = kontext.new_page(), []
    s.on("pageerror", lambda e: fehler.append(str(e)))
    s.on("console", lambda m: fehler.append(m.text) if m.type == "error" else None)

    def bild(name):
        if BILDER:
            s.wait_for_timeout(350)
            s.screenshot(path=f"{BILDER}/{name}-{groesse}-{schema}.png")

    leiste, blatt = s.locator(".zuhause-menue"), s.locator(".vonunten")
    knopf = leiste.get_by_role("link", name="Eintragen")
    try:
        s.goto("/")
        leiste.get_by_role("link", name="Haushalt").click()  # führt sofort in den Bereich
        s.wait_for_url("**/haushalt")
        reiter = s.get_by_role("navigation", name="Haushalt")
        reiter.get_by_role("link", name="Einkauf").click()
        s.wait_for_url("**/haushalt/einkauf")
        expect(reiter.locator("[aria-current]")).to_have_text("Einkauf")
        if breite >= 1024:
            expect(knopf).to_be_hidden()
            return
        expect(leiste.get_by_role("link")).to_have_count(5)
        expect(knopf).to_have_attribute("aria-expanded", "false")
        knopf.click()
        expect(blatt.get_by_role("link", name="Rezept")).to_be_visible()
        expect(knopf).to_have_attribute("aria-expanded", "true")
        bild("eintragen")
        klein = blatt.evaluate(
            "b => [...b.querySelectorAll('a, button')].filter(e => e.offsetParent &&"
            " e.getBoundingClientRect().height < 44).map(e => e.textContent)"
        )
        assert not klein, "zu klein zum Tippen"
        knopf.click()  # noch einmal schließt
        expect(blatt).to_be_hidden()
        knopf.click()
        s.locator(".schleier").click(position={"x": 20, "y": 20})
        expect(blatt).to_be_hidden()
        knopf.click()
        s.keyboard.press("Escape")
        expect(blatt).to_be_hidden()
        expect(knopf).to_be_focused()
        # Einkauf: bleibt offen und sagt, was angekommen ist
        knopf.click()
        blatt.get_by_role("link", name="Einkauf").click()
        feld = blatt.get_by_label("Was fehlt?")
        expect(feld).to_be_focused()
        artikel = f"Hefe {groesse} {schema}"
        feld.fill(artikel)
        bild("eintragen-einkauf")
        liste = blatt.locator(".eintragsknoepfe button").first
        liste.click()
        expect(blatt.get_by_role("status")).to_contain_text(f"„{artikel}“ steht auf der Liste")
        expect(feld).to_have_value("")
        feld.fill(artikel)
        liste.click()
        expect(blatt.get_by_role("status")).to_contain_text("steht dort schon")
        expect(feld).to_have_value(artikel)
        fehler[:] = [f for f in fehler if "422" not in f]
        blatt.get_by_role("button", name="Zurück zur Auswahl").click()
        blatt.get_by_role("link", name="Aufgabe").click()
        s.wait_for_url("**/haushalt/neu")
        # Alles: jede Unterseite einen Tipp entfernt
        leiste.get_by_role("link", name="Alles").click()
        s.wait_for_url("**/mehr")
        s.get_by_role("link", name="Investitionsplan").click()
        s.wait_for_url("**/projekte/plan")
        assert not fehler
    finally:
        kontext.close()


@pytest.mark.parametrize("schema", ["light", "dark"])
@pytest.mark.parametrize("groesse", GROESSEN)
def test_projekt_in_abschnitten(browser, server, zustand, groesse, schema):
    breite, hoehe = GROESSEN[groesse]
    kontext = browser.new_context(
        base_url=server[0],
        viewport={"width": breite, "height": hoehe},
        color_scheme=schema,
        storage_state=zustand,
    )
    s = kontext.new_page()
    try:
        s.goto("/projekte/10")
        reihe, kosten = s.locator(".sprung"), s.locator("#kosten")
        if groesse != "handy":  # hier passt alles nebeneinander
            expect(kosten).to_be_visible()
            expect(s.locator("#angebote")).to_be_visible()
            return
        expect(kosten).to_be_hidden()
        reihe.get_by_role("link", name="Kosten").click()
        expect(kosten).to_be_visible()
        expect(s.locator("#angebote")).to_be_hidden()
        expect(reihe.locator("[aria-current]")).to_have_text("Kosten")
        pruefen(s, groesse, schema, "projekt-kosten")
        s.go_back()
        expect(kosten).to_be_hidden()
        s.goto("/projekte/10#nachtraege")  # ein Ziel mitten im Abschnitt
        s.reload()
        expect(s.locator("#nachtraege")).to_be_visible()
        expect(reihe.locator("[aria-current]")).to_have_text("Kosten")
    finally:
        kontext.close()


@pytest.mark.parametrize("schema", ["light", "dark"])
@pytest.mark.parametrize("groesse", ["handy", "ipad-hoch"])
def test_raum_als_blatt(browser, server, zustand, groesse, schema):
    breite, hoehe = GROESSEN[groesse]
    kontext = browser.new_context(
        base_url=server[0],
        viewport={"width": breite, "height": hoehe},
        color_scheme=schema,
        storage_state=zustand,
    )
    s, name = kontext.new_page(), f"Dachboden {groesse} {schema}"
    fehler = []
    s.on("pageerror", lambda e: fehler.append(str(e)))
    s.on("console", lambda m: fehler.append(m.text) if m.type == "error" else None)
    try:
        s.goto("/haushalt?ansicht=bereiche")
        s.get_by_label("Eigener Bereich").fill(name)
        s.get_by_role("button", name="Anlegen").click()
        s.wait_for_url("**/haushalt/bereiche/*")
        seite = s.url
        s.goto("/haushalt?ansicht=bereiche")
        s.get_by_role("link", name=name).click()
        blatt = s.get_by_role("dialog", name=name)
        for aufgabe in ("Lüften", "Kartons aussortieren"):
            blatt.get_by_label("Neue Aufgabe").fill(aufgabe)
            blatt.get_by_role("button", name="Eintragen").click()
            expect(blatt.get_by_role("link", name=aufgabe)).to_be_visible()
            expect(blatt.get_by_label("Neue Aufgabe")).to_have_value("")
        blatt.get_by_role("button", name="Lüften erledigt").click()
        expect(blatt.get_by_role("button", name="Rückgängig: Lüften")).to_be_visible()
        blatt.get_by_text("Bereich bearbeiten").click()
        if BILDER:
            s.wait_for_timeout(350)
            s.screenshot(path=f"{BILDER}/raum-{groesse}-{schema}.png")
        blatt.get_by_role("button", name="Schließen").click()
        kachel = s.get_by_role("link", name=name)
        expect(kachel).not_to_contain_text("noch leer")  # die Kachel kennt den neuen Stand
        kachel.click()
        blatt.get_by_text("Bereich bearbeiten").click()
        blatt.get_by_role("link", name="Name und Symbol").click()
        expect(s.locator("#name input[name='name']")).to_be_visible()
        s.request.post(f"{seite}/entfernen")
        assert not fehler
    finally:
        kontext.close()


@pytest.mark.parametrize(("groesse", "schema"), [("handy", "light"), ("pc", "dark")])
def test_anmelden_ohne_passwort(browser, server, zustand, groesse, schema):
    """Mit einem eingebauten Prüfgerät statt Face ID."""
    # Eine IP-Adresse geht dafür nicht, es braucht einen Namen
    adresse = server[0].replace("127.0.0.1", "localhost")
    breite, hoehe = GROESSEN[groesse]
    kontext = browser.new_context(
        base_url=adresse, viewport={"width": breite, "height": hoehe}, color_scheme=schema
    )
    s, fehler = kontext.new_page(), []
    s.set_default_timeout(8000)
    s.on("console", lambda m: fehler.append(m.text) if m.type == "error" else None)
    cdp = kontext.new_cdp_session(s)
    cdp.send("WebAuthn.enable")
    wahl = {"protocol": "ctap2", "transport": "internal", "hasResidentKey": True}
    wahl |= {"hasUserVerification": True, "isUserVerified": True}
    geraet = cdp.send("WebAuthn.addVirtualAuthenticator", {"options": wahl})["authenticatorId"]

    def erkannt(ja):
        daten = {"authenticatorId": geraet, "isUserVerified": ja}
        cdp.send("WebAuthn.setUserVerified", daten)

    s.goto("/login")
    s.get_by_label("Name").fill("Alex")
    s.get_by_label("Passwort").fill(PASSWORT)
    s.get_by_role("button", name="Anmelden", exact=True).click()
    s.wait_for_url(adresse + "/")
    s.goto("/einstellungen/zugang")
    s.get_by_text("Gerät einrichten").first.click()
    feld = s.get_by_label("Dein Passwort zur Sicherheit")
    einrichten = s.get_by_role("button", name=re.compile("einrichten$"))
    feld.fill("falsch")
    einrichten.click()
    s.get_by_text("Das Passwort ist falsch.").wait_for()
    feld.fill(PASSWORT)
    pruefen(s, groesse, schema, "passkey-einrichten")
    einrichten.click()
    s.get_by_text("Beim nächsten Mal geht das Anmelden ohne Passwort.").wait_for()
    pruefen(s, groesse, schema, "passkey-eingerichtet")

    s.get_by_role("button", name="Abmelden").click()
    s.wait_for_url("**/login")
    s.goto("/login?weiter=/haushalt")
    pruefen(s, groesse, schema, "passkey-login")
    knopf = s.get_by_role("button", name=re.compile("Face ID"))
    erkannt(False)
    knopf.click()
    s.get_by_text("Abgebrochen oder nicht erkannt.").wait_for()
    erkannt(True)
    knopf.click()
    s.get_by_role("heading", name="Haushalt", level=1).wait_for()

    s.goto("/einstellungen/zugang")
    s.locator("summary", has_text="Entfernen").first.click()
    s.get_by_role("button", name="Jetzt entfernen").first.click()
    s.get_by_text("Alle anderen Geräte sind abgemeldet.").wait_for()
    assert [f for f in fehler if "422" not in f] == []
    kontext.close()
