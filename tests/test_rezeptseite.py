"""Rezepte aus Webseiten lesen. Alle Seiten sind erfunden."""

import json
import time

import pytest

from app import rezeptseite as rs

ADRESSE = "https://rezepte.example/suppe"


def seite(*daten, rumpf="") -> str:
    ld = "".join(f'<script type="application/ld+json">{json.dumps(d)}</script>' for d in daten)
    return f"<html><head><title>Seite</title>{ld}</head><body>{rumpf}</body></html>"


def lesen(quelle):
    return rs.lesen(quelle, ADRESSE)[0]


GRUND = {"@type": "Recipe", "name": "Suppe", "recipeIngredient": ["1 Zwiebel"]}


@pytest.mark.parametrize(
    "daten",
    [
        GRUND,
        [{"@type": "WebSite"}, GRUND],
        {"@context": "https://schema.org", "@graph": [{"@type": "Person", "name": "X"}, GRUND]},
        {"@type": "WebPage", "mainEntity": GRUND},
        {**GRUND, "@type": ["Recipe", "NewsArticle"]},
        {**GRUND, "@type": "http://schema.org/Recipe"},
        {"name": "Suppe", "@type": "Recipe", "ingredients": "1 Zwiebel"},
    ],
)
def test_wo_das_rezept_steckt(daten):
    f = lesen(seite(daten))
    assert (f.name, f.zutaten) == ("Suppe", ("1 Zwiebel",))


def test_alles_auf_einmal():
    f = lesen(
        seite(
            {
                **GRUND,
                "name": "Omas &amp; Opas <b>Suppe</b>",
                "recipeIngredient": ["½ kg&nbsp;Kartoffeln", " 1,5  l Wasser\n", "", "Salz"],
                "recipeYield": ["4", "4 Portionen"],
                "totalTime": "PT1H10M",
                "suitableForDiet": "https://schema.org/VegetarianDiet",
                "image": {"@type": "ImageObject", "url": "/bild.jpg"},
                "recipeInstructions": [
                    {
                        "@type": "HowToSection",
                        "name": "Vorbereiten",
                        "itemListElement": [{"@type": "HowToStep", "text": "1. Schälen."}],
                    },
                    {"@type": "HowToStep", "name": "Kochen", "text": "<p>20 Minuten\nkochen.</p>"},
                    "Schritt 3: Servieren.",
                ],
            }
        )
    )
    assert f.name == "Omas & Opas Suppe"
    assert f.zutaten == ("½ kg Kartoffeln", "1,5 l Wasser", "Salz")
    assert (f.portionen, f.minuten, f.vegetarisch) == (4, 70, True)
    assert f.schritte == ("Vorbereiten:", "Schälen.", "20 Minuten kochen.", "Servieren.")
    assert f.bilder == ("https://rezepte.example/bild.jpg",)
    assert rs.Fund.aus_json(f.als_json()) == f


def test_kaputtes_daneben_stoert_nicht():
    quelle = seite(GRUND).replace("<head>", '<head><script type="application/ld+json">{x</script>')
    assert lesen(quelle).name == "Suppe"
    # Zeilenumbruch mitten im Text ist kein gültiges JSON, aber häufig
    roh = '{"@type":"Recipe","name":"Suppe","recipeIngredient":["1\nZwiebel"]};'
    assert lesen(f'<script type="application/ld+json">{roh}</script>').zutaten == ("1 Zwiebel",)
    tief = "[" * 100_000
    assert lesen(f'<script type="application/ld+json">{tief}</script>') is None


@pytest.mark.parametrize(
    "falsch",
    [
        {**GRUND, "recipeIngredient": []},
        {**GRUND, "name": ""},
        {**GRUND, "name": {"x": 1}},
        {**GRUND, "recipeIngredient": {"a": 1}},
        {"@type": "Article", "name": "Suppe", "recipeIngredient": ["1 Zwiebel"]},
        "Text",
        None,
    ],
)
def test_ohne_rezept(falsch):
    assert lesen(seite(falsch)) is None


def test_seltsame_felder_werfen_nichts():
    for wert in (None, 5, True, [], {}, [[["x"]]], {"@type": "x"}, ["", None, 7], "x" * 9999):
        for k in ("recipeInstructions", "recipeYield", "totalTime", "image", "keywords"):
            assert lesen(seite({**GRUND, k: wert})).name == "Suppe"
        lesen(seite({**GRUND, "recipeIngredient": wert}))


def test_das_vollstaendigste_gewinnt():
    voll = {**GRUND, "name": "Voll", "recipeInstructions": "Kochen."}
    assert lesen(seite(GRUND, voll)).name == "Voll"


@pytest.mark.parametrize(
    ("wert", "soll"),
    [
        ("PT30M", 30),
        ("PT1H30M", 90),
        ("P0DT0H45M", 45),
        ("P1DT2H", 1560),
        ("PT5400S", 90),
        ("PT1.5H", 90),
        ("pt20m", 20),
        ("1 Std. 30 Min.", 90),
        ("45 Minuten", 45),
        ("45", 45),
        (45, 45),
        ("PT0M", None),
        ("P9D", None),
        ("PT1.2.3H", None),
        ("bald", None),
        (None, None),
    ],
)
def test_dauer(wert, soll):
    assert rs.minuten(wert) == soll


def test_dauer_aus_vorbereiten_und_kochen():
    assert lesen(seite({**GRUND, "prepTime": "PT10M", "cookTime": "PT25M"})).minuten == 35


@pytest.mark.parametrize(
    ("wert", "soll"),
    [
        (4, (4, "")),
        ("4", (4, "")),
        ("4 Portionen", (4, "")),
        ("für 4–6 Personen", (4, "")),
        ("Portionen: 3", (3, "")),
        ("6 servings", (6, "")),
        ("4.0", (4, "")),
        (["2", "2 Portionen"], (2, "")),
        ("1 Blech", (None, "1 Blech")),
        ("12 Stück", (None, "12 Stück")),
        ("viele", (None, "viele")),
        ("0", (None, "0")),
        ("400 Portionen", (None, "400 Portionen")),
        (None, (None, "")),
    ],
)
def test_portionen(wert, soll):
    assert rs.portionen(wert) == soll


def test_mikrodaten():
    f = lesen(
        """<p itemprop="name">Nicht im Rezept</p>
        <div itemscope itemtype="https://schema.org/Recipe">
          <span itemprop="author" itemscope><b itemprop="name">Koch</b></span>
          <h1 itemprop="name">Kartoffelsuppe</h1>
          <meta itemprop="recipeYield" content="4 Portionen"><time itemprop="totalTime"
            datetime="PT40M">40 Min.</time><img itemprop="image" src="/s.jpg">
          <ul><li itemprop="recipeIngredient"><b>600 g</b> Kartoffeln
            <li itemprop="recipeIngredient">1 Stange Lauch</ul>
          <ol itemprop="recipeInstructions"><li>Schneiden.</li><li>Kochen.</li></ol>
        </div><h2 itemprop="name">Danach</h2>"""
    )
    assert f.name == "Kartoffelsuppe"
    assert f.zutaten == ("600 g Kartoffeln", "1 Stange Lauch")
    assert f.schritte == ("Schneiden.", "Kochen.")
    assert (f.portionen, f.minuten, f.bilder) == (4, 40, ("https://rezepte.example/s.jpg",))


def test_seitentext_ohne_drumherum():
    s = rs.zerlegen(
        "<nav>Menü</nav><script>böse()</script><style>x{}</style><main><h1>Suppe</h1>"
        "<table><tr><td>200 g</td><td> Linsen</td></tr><tr><td>1</td> <td>Zwiebel</td></tr></table>"
        "<p>Gut&nbsp;kochen</p></main><footer>Impressum</footer>",
    )
    assert s.text == "Suppe\n200 g Linsen\n1 Zwiebel\nGut kochen"


def test_langer_text_wird_auf_das_rezept_gekuerzt():
    vorn = "Hier geht es um Zutaten und Geschichten.\n" + "Bla bla.\n" * 4000
    text = rs.nur_rezept(vorn + "Zutaten\n200 g Linsen\n1 Zwiebel\n" + "Ende.\n" * 9000)
    assert "200 g Linsen" in text and len(text) <= rs.TEXT_MAX
    assert rs.nur_rezept("kurz") == "kurz"


def test_zeichensatz():
    assert rs.als_html("Möhre".encode("latin-1"), "text/html; charset=ISO-8859-1") == "Möhre"
    quelle = '<meta charset="iso-8859-1">Möhre'.encode("latin-1")
    assert rs.als_html(quelle, "text/html").endswith("Möhre")
    assert rs.als_html("Möhre".encode(), "text/html; charset=gibtsnicht") == "Möhre"


def test_grenzen():
    f = lesen(
        seite(
            {
                "@type": "Recipe",
                "name": "x" * 900,
                "recipeIngredient": ["1 Zwiebel" * 200] * 900,
                "recipeInstructions": ["y" * 9000] * 900,
            }
        )
    )
    assert len(f.name) == rs.NAME_MAX and len(f.zutaten) == rs.ZUTATEN_MAX
    assert len(f.schritte) == rs.SCHRITTE_MAX and len(f.schritte[0]) == rs.SCHRITT_MAX


def test_grosse_und_boesartige_seiten_kosten_kaum_zeit():
    anfang = time.monotonic()
    for stueck in (
        "<div>",
        "<",
        "<li itemprop=x>",
        "&#",
        "<a ",
        "<!--",
        "<![CDATA[",
        "</",
        "<p x='",
    ):
        quelle = f'<div itemscope itemtype="https://schema.org/Recipe">{stueck * 100_000}'
        assert lesen(quelle) is None
        rs.klartext(stueck * 100_000)
    assert time.monotonic() - anfang < 20


def test_kaputtes_html():
    s = rs.zerlegen("<p title='a > b'>eins</p><p x=\"offen>zwei</p>< 200 Grad<br/>drei <b")
    assert s.text == "eins\nzwei\n< 200 Grad\ndrei"


def test_verrutschtes_komma_in_der_menge():
    assert rs.zutatenzeilen(["2 ,5 Liter Brühe", "1 Ei"]) == ["2,5 Liter Brühe", "1 Ei"]
