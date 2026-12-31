"""App für die Browsertests: Alles außerhalb kommt aus Attrappen, nie aus dem Netz."""

import json
import struct
import sys
import zlib
from pathlib import Path

import httpx

from app.dienste import fremdseite
from app.main import create_app as _create_app
from tests.attrappen import Attrappen, quellen_bereitstellen

sys.path.append(str(Path(__file__).parent.parent / "tests"))  # für den Baustein „beispiel“


def _bild(breite=480, hoehe=320) -> bytes:
    """Ein Farbverlauf als PNG, damit zu sehen ist, wie Bilder zugeschnitten werden."""

    def teil(art: bytes, inhalt: bytes) -> bytes:
        pruefsumme = struct.pack(">I", zlib.crc32(art + inhalt))
        return struct.pack(">I", len(inhalt)) + art + inhalt + pruefsumme

    zeilen = b"".join(
        b"\0" + bytes(w for x in range(breite) for w in (220 - y // 4, 120 + x // 6, 60))
        for y in range(hoehe)
    )
    kopf = struct.pack(">IIBBBBB", breite, hoehe, 8, 2, 0, 0, 0)
    daten = teil(b"IHDR", kopf) + teil(b"IDAT", zlib.compress(zeilen)) + teil(b"IEND", b"")
    return b"\x89PNG\r\n\x1a\n" + daten


REZEPT = {
    "@context": "https://schema.org",
    "@type": "Recipe",
    "name": "Kartoffelsuppe mit Lauch",
    "recipeYield": "4 Portionen",
    "totalTime": "PT40M",
    "image": "https://rezepte.example/suppe.png",
    "recipeIngredient": [
        "1,2 kg Kartoffeln",
        "2 Stangen Lauch",
        "3 Möhren",
        "200 ml Sahne",
        "2 EL Öl",
        "Salz",
    ],
    "recipeInstructions": [
        {"@type": "HowToStep", "text": "Kartoffeln, Möhren und Lauch klein schneiden."},
        {"@type": "HowToStep", "text": "Im Öl andünsten, mit Wasser 20 Minuten kochen."},
        {"@type": "HowToStep", "text": "Grob pürieren und die Sahne unterrühren."},
    ],
}
# Ohne maschinenlesbares Rezept. Das nachgebaute Sprachmodell antwortet mit „250 g Tellerlinsen“.
TEXT = """<h1>Linsensuppe</h1><p>Für 4 Personen, in 40 Minuten fertig.</p>
<ul><li>200 g Tellerlinsen</li><li>2 Möhren</li><li>1 EL Öl</li></ul>
<p>Möhren schneiden und im Öl anbraten. Mit den Linsen 30 Minuten kochen.</p>"""


def create_app():
    fremdseite.aufloesen = lambda name: ["93.184.215.14"]
    attrappen = Attrappen()
    ld = f'<script type="application/ld+json">{json.dumps(REZEPT)}</script>'
    attrappen.seiten = {
        "rezepte.example/suppe": httpx.Response(200, html=ld),
        "rezepte.example/suppe.png": httpx.Response(200, content=_bild()),
        "rezepte.example/text": httpx.Response(200, html=TEXT),
        "rezepte.example/leer": httpx.Response(200, html=TEXT),
    }
    quellen_bereitstellen(attrappen)
    attrappen.zustaende = {
        "input_boolean.tonne_steht": ("off", "Tonne steht an der Straße", {}),
        "sensor.wind_warnstufe": (
            "3",
            "Warnstufe Wind",
            {
                "warning_count": 1,
                "warning_1_level": 3,
                "warning_1_headline": "Sturmböen bis zum Abend",
            },
        ),
        "sensor.filter_rest": ("12", "Filter Rest", {"unit_of_measurement": "%"}),
    }
    attrappen.modell_dauer = 3  # damit „entsteht gerade“ auch auf langsamen Rechnern zu messen ist
    return _create_app(transport=attrappen)
