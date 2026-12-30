# ruff: noqa: F811  (Fixtures aus test_essen)
"""Rezeptsammlung: Foto, Kategorien, Mengen in Stücken, Kuchen dazu, PDF und Heft. Erfunden."""

import io
import json
import re
from datetime import timedelta

import httpx
import pytest
from PIL import Image

from app import essen, foto, morgen, rezeptpdf
from app import essen_kategorien as kat
from app import zutaten as zt
from app.einstellungen import EingabeFehler
from app.rezeptseite import portionen
from tests.attrappen import PNG, REZEPT
from tests.test_bilder import ORT
from tests.test_essen import (  # noqa: F401
    LD,
    MO,
    ORIGINAL,
    PFANNE,
    SUPPE,
    _anlegen,
    _einkauf,
    _gefragt,
    _holen,
    _html,
    _lesen,
    _planen,
    _tag,
    _warten,
    e,
    modell,
    uhr,
)

KUCHEN = {
    "name": "Kirschkuchen",
    "portionen": "1",
    "einheit": "Springform 26 cm",
    "zutaten": "250 g Mehl\n1 Glas Kirschen\n3 Eier",
    "anleitung": "Teig rühren.\nBei 180 °C 45 Minuten backen.",
    "k-6": "1",
}


def _rezept(c, nr=1):
    return _lesen(c, essen.rezept, nr, MO)


def _namen(c, nr=1):
    return [k.name for k in _rezept(c, nr).kategorien]


def _foto(breite=3000, hoehe=2000, ausrichtung=0, art="JPEG", **mehr) -> bytes:
    im, out = Image.new("RGB", (breite, hoehe), "white"), io.BytesIO()
    im.paste("red", (0, 0, breite // 2, hoehe // 2))  # oben links rot
    exif = Image.Exif()
    exif[0x010F] = ORT.decode()
    if ausrichtung:
        exif[0x0112] = ausrichtung
    im.save(out, art, exif=exif, **mehr)
    return out.getvalue()


# --- Foto ----------------------------------------------------------------------------------------


def _hochladen(c, *dateien, nr=1):
    # Von Hand gebaut wie im Browser: ein leeres Feld schickt filename=""
    koerper = b"".join(
        b'--grenze\r\nContent-Disposition: form-data; name="foto"; filename="%s"\r\n'
        b"Content-Type: image/jpeg\r\n\r\n%s\r\n" % (n.encode(), d)
        for n, d in dateien
    )
    kopf = {"content-type": "multipart/form-data; boundary=grenze"}
    r = c.post(f"/essen/foto/{nr}", content=koerper + b"--grenze--\r\n", headers=kopf)
    assert r.status_code == 303 and r.headers["location"] == f"/essen/rezepte/{nr}"
    return c.get(f"/essen/rezepte/{nr}").text


def test_foto_hinzufuegen_ersetzen_entfernen(e):
    _anlegen(e, SUPPE)
    seite = e.get("/essen/rezepte/1").text
    assert "Foto hinzufügen" in seite and 'capture="environment"' in seite
    # Kamera leer, Mediathek gefüllt
    assert "Foto gespeichert" in _hochladen(e, ("", b""), ("IMG_1.jpg", _foto(ausrichtung=6)))
    eins = e.get("/essen/rezepte/1/bild")
    assert eins.headers["content-type"] == "image/jpeg" and ORT not in eins.content
    im = Image.open(io.BytesIO(eins.content))
    assert im.size == (1067, 1600) and not im.getexif(), "aufrecht gedreht und verkleinert"
    rot = im.getpixel((im.width - 50, 50))
    assert rot[0] > 200 and rot[1] < 60, "oben links liegt nach dem Drehen oben rechts"
    marke = _rezept(e).bild
    assert "Foto ändern" in _hochladen(e, ("b.png", _foto(300, 200, art="PNG")))
    assert _rezept(e).bild != marke
    e.post("/essen/rezepte/1/bild/entfernen")
    assert e.get("/essen/rezepte/1/bild").status_code == 404 and not _rezept(e).bild


@pytest.mark.parametrize(
    ("datei", "text"),
    [
        (b"", "Bitte ein Foto auswählen"),
        (b"\0\0\0\x18ftypheic" + b"x" * 50, "Format HEIC"),
        (b"\0\0\0\x18ftypmif1" + b"x" * 50, "Format HEIC"),
        (b"<svg/>", "kein lesbares Foto"),
        (b"GIF89a" + b"x" * 50, "kein lesbares Foto"),
        (_foto(200, 100)[:-700], "kein lesbares Foto"),
        (b"\xff" * (foto.DATEI_MAX + 1), "zu groß"),
    ],
)
def test_foto_verstaendlich_abgelehnt(e, datei, text):
    _anlegen(e, SUPPE)
    seite = _hochladen(e, ("x.jpg", datei))
    assert text in seite and "meldung-fehler" in seite and not _rezept(e).bild


def test_foto_grenzen(e):
    assert e.post("/essen/foto/9", files={"foto": ("x.jpg", PNG)}).status_code == 404
    kopf = {"content-length": str(27 * 1024 * 1024)}
    assert e.post("/essen/foto/1", content=b"", headers=kopf).status_code == 413
    kopf = {"content-length": str(3 * 1024 * 1024)}
    assert e.post("/essen/rezepte/1/bearbeiten", content=b"", headers=kopf).status_code == 413


def test_durchsichtiges_wird_weiss():
    out = io.BytesIO()
    Image.new("RGBA", (40, 40), (0, 0, 0, 0)).save(out, "PNG")
    _, neu = foto.vom_handy(out.getvalue())
    assert min(Image.open(io.BytesIO(neu)).getpixel((5, 5))) > 250


# --- Kategorien ----------------------------------------------------------------------------------


def test_mitgelieferte_kategorien(e):
    alle = _lesen(e, kat.alle)
    assert [k.name for k in alle] == [
        "Hauptgericht",
        "Suppe",
        "Salat",
        "Beilage",
        "Frühstück",
        "Kuchen und Torten",
        "Kekse und Gebäck",
        "Brot und Brötchen",
        "Dessert",
        "Snack und Fingerfood",
        "Getränke",
    ]
    assert [k.name for k in alle if not k.woche] == [
        "Kuchen und Torten",
        "Kekse und Gebäck",
        "Dessert",
        "Getränke",
    ]


def test_kategorien_verwalten(e):
    _anlegen(e, SUPPE | {"k-2": "1", "k-1": "1", "k-99": "1", "k-x": "1"})
    assert _namen(e) == ["Hauptgericht", "Suppe"]
    assert e.post("/essen/kategorien", data={"name": " Grillen ", "woche": "1"}).status_code == 303
    assert _lesen(e, kat.alle)[-1].name == "Grillen"
    for falsch in ("", "x" * 41, "GRILLEN", "getränke"):
        r = e.post("/essen/kategorien", data={"name": falsch})
        assert r.status_code == 422 and 'role="alert"' in r.text
    e.post("/essen/kategorien/2", data={"name": "Suppen"})
    k = next(k for k in _lesen(e, kat.alle) if k.id == 2)
    assert (k.name, k.woche, k.art) == ("Suppen", False, "suppe")
    assert e.post("/essen/kategorien/2", data={"name": "Salat"}).status_code == 422
    assert e.post("/essen/kategorien/2/stelle", data={"richtung": "vor"}).status_code == 303
    assert _namen(e) == ["Suppen", "Hauptgericht"]
    e.post("/essen/kategorien/2/stelle", data={"richtung": "vor"})  # steht schon vorn
    assert _namen(e) == ["Suppen", "Hauptgericht"]
    e.post("/essen/kategorien/2/entfernen")
    assert _namen(e) == ["Hauptgericht"], "das Rezept bleibt"
    assert e.post("/essen/kategorien/2/entfernen").status_code == 404
    e.post("/essen/rezepte/1/entfernen")
    assert e.get("/essen/kategorien").status_code == 200


def _treffer(c, **wahl):
    text = c.get("/essen/rezepte", params=wahl).text
    anzahl = {
        n.strip(): int(z)
        for n, z in re.findall(r'kategorie[^>]*>([^<]+)<span class="leise">(\d+)', text)
    }
    return re.findall(r'"name">([^<]+)', text), anzahl


def test_nach_kategorie_filtern(e):
    _anlegen(e, SUPPE | {"k-2": "1"}, PFANNE, KUCHEN, KUCHEN | {"name": "Apfelkuchen", "k-9": "1"})
    namen, anzahl = _treffer(e)
    assert len(namen) == 4
    assert anzahl == {"Suppe": 1, "Kuchen und Torten": 2, "Dessert": 1, "Ohne Kategorie": 1}
    assert _treffer(e, kategorie="6")[0] == ["Apfelkuchen", "Kirschkuchen"]
    assert _treffer(e, kategorie="9")[0] == ["Apfelkuchen"]
    assert _treffer(e, kategorie="ohne")[0] == ["Möhrenpfanne"]
    # zusammen mit Suche und Filter, die Zahlen gehen mit
    namen, anzahl = _treffer(e, kategorie="6", q="apfel")
    assert namen == ["Apfelkuchen"] and anzahl["Kuchen und Torten"] == 1 and anzahl["Suppe"] == 0
    assert _treffer(e, kategorie="6", filter="vegetarisch")[0] == []
    assert _treffer(e, q="torten")[0] == ["Apfelkuchen", "Kirschkuchen"], "auch in der Suche"
    assert len(_treffer(e, kategorie="quatsch")[0]) == 4
    seite = e.get("/essen/rezepte?kategorie=6&filter=lange&q=a").text
    assert "/essen/rezepte?kategorie=6&amp;filter=kurz&amp;q=a" in seite
    assert 'name="kategorie" value="6"' in seite


def test_viele_rezepte_kommen_in_teilen(e):
    with e.app.state.db.schreiben() as con:
        for i in range(200):
            essen.speichern(con, None, essen.pruefen(SUPPE | {"name": f"Rezept {i:03}"}))
    assert len(_treffer(e)[0]) == 40
    seite = e.get("/essen/rezepte").text
    assert "noch 160" in seite and "/essen/rezepte?bis=80#r-40" in seite
    assert len(_treffer(e, bis="80")[0]) == 80 and len(_treffer(e, bis="999")[0]) == 200


def test_einordnen_eins_nach_dem_anderen(e):
    _anlegen(e, PFANNE, SUPPE, KUCHEN | {"k-6": ""}, PFANNE | {"name": "Allerlei"})
    seite = e.get("/essen/einordnen").text
    assert "Noch 4 Rezepte" in seite and "Allerlei" in seite and "Vorschlag" not in seite
    assert not _namen(e, 3), "nur ein Vorschlag, nichts ist geraten"
    r = e.post("/essen/einordnen/4", data={"k-1": "1", "k-4": "1"})
    assert r.headers["location"] == "/essen/einordnen?nach=4"
    seite = e.get("/essen/einordnen?nach=4").text
    assert (
        "Kirschkuchen" in seite and "Vorschlag" in seite and ">Kuchen und Torten</button>" in seite
    )
    seite = e.get("/essen/einordnen?nach=3").text  # übersprungen
    assert "Linsensuppe" in seite and ">Suppe</button>" in seite
    assert e.post("/essen/einordnen/2").headers["location"] == "/essen/einordnen?ab=2"
    assert "Übersprungen: 3" in e.get("/essen/einordnen?nach=1").text
    r = e.post("/essen/einordnen/1", data={"k-1": "1", "einzeln": "1"})
    assert r.headers["location"] == "/essen/rezepte/1"
    e.post("/essen/einordnen/1", data={"einzeln": "1"})
    assert not _namen(e)


@pytest.mark.parametrize(
    ("name", "gattung", "stichworte", "soll"),
    [
        ("Kirschkuchen", (), (), ["Kuchen und Torten"]),
        ("Käsetorte ohne Boden", (), (), ["Kuchen und Torten"]),
        ("Pfannkuchen", (), (), []),
        ("Flammkuchen", (), (), []),
        ("Tortellini in Brodo", (), (), []),
        ("Pancakes", (), (), []),
        ("Linsensuppe", (), (), ["Suppe"]),
        ("Nudelsalat", (), (), ["Salat"]),
        ("Zimtsterne", ("Plätzchen",), (), ["Kekse und Gebäck"]),
        ("Zimtsterne", (), ("Weihnachten", "Kekse"), ["Kekse und Gebäck"]),
        ("Linsensuppe", (), ("Snack", "Party"), ["Suppe"]),  # der Name geht vor
        ("Gulasch", (), (), ["Hauptgericht"]),
        ("Ofengemüse", ("Beilage", "Hauptspeise"), (), ["Hauptgericht", "Beilage"]),
        ("Abendbrot", (), (), []),
        ("Dinkelbrot", (), (), ["Brot und Brötchen"]),
        ("Schoko-Eis", (), (), ["Dessert"]),
        ("Reis mit Ei", (), (), []),
        ("Spieße", ("Grillen",), (), ["Grillen"]),
        ("", (), (), []),
    ],
)
def test_vorschlag(e, name, gattung, stichworte, soll):
    e.post("/essen/kategorien", data={"name": "Grillen"})
    alle = _lesen(e, kat.alle)
    assert [k.name for k in kat.vorschlagen(name, alle, gattung, stichworte)] == soll


# --- Holen ---------------------------------------------------------------------------------------


def test_holen_schlaegt_kategorie_und_menge_vor(e, attrappen):
    ld = LD | {
        "name": "Zitronenkuchen",
        "recipeYield": ["12", "12 Stück"],
        "recipeCategory": "Kuchen",
        "keywords": "Backen, Dessert",
    }
    attrappen.seiten = {"rezepte.example/kuerbis": _html(ld)}
    ort = _holen(e)
    seite = e.get(ort).text
    assert "Dort steht „12 Stück“" in seite and 'value="12"' in seite and 'value="Stücke"' in seite
    assert re.findall(r'name="(k-\d+)" value="1" checked', seite) == ["k-6"]
    assert "umgerechnet" not in seite and "1 kg" in seite
    nr = ort.rsplit("/", 1)[1]
    assert 'name="k-6" value="1" checked' in e.get(f"/essen/rezepte/neu?entwurf={nr}").text
    # Der Mensch entscheidet anders
    e.post(f"{ort}/speichern", data={"portionen": "12", "einheit": "Stücke", "k-9": "1"})
    r = _rezept(e)
    assert (r.portionen, r.einheit, _namen(e)) == (12, "Stücke", ["Dessert"])


def test_gebackenes_mit_portionen_bleibt_im_original(e, attrappen):
    ld = LD | {"name": "Apfelkuchen", "recipeYield": "12 Portionen"}
    attrappen.seiten = {"rezepte.example/kuerbis": _html(ld)}
    seite = e.get(_holen(e)).text
    assert "umgerechnet" not in seite and "1 kg" in seite


def test_modell_waehlt_aus_der_liste(modell, attrappen):
    modell.post("/essen/kategorien", data={"name": "Kims Lieblinge"})
    antwort = REZEPT | {"kategorien": ["Suppe", "Erfunden"], "portionen": "1 Topf"}
    attrappen.modell_antworten = [json.dumps({"rezept": antwort})]
    ort = modell.post("/essen/holen/text", data={"text": ORIGINAL}).headers["location"]
    _warten()
    seite = modell.get(ort).text
    assert re.findall(r'name="(k-\d+)" value="1" checked', seite) == ["k-2"]
    assert "„1 Topf“ steht so nicht im Original" in seite
    gesendet = json.dumps(_gefragt(attrappen), ensure_ascii=False)
    assert "Kuchen und Torten" in gesendet and "Kim" not in gesendet


@pytest.mark.parametrize(
    ("text", "soll"),
    [
        ("1 Blech", (1, "Blech")),
        ("12 Stück", (12, "Stücke")),
        ("1 Springform (26 cm)", (1, "Springform 26 cm")),
        ("ca. 20 Kekse", (20, "Kekse")),
        ("ergibt ein Brot", (1, "Brot")),
        ("eine Kastenform", (1, "Kastenform")),
        ("2-3 Gläser", (2, "Gläser")),
        ("viele", None),
        ("0 Stück", None),
        ("900 Stück", None),
        ("", None),
    ],
)
def test_menge_lesen(text, soll):
    assert essen.menge_lesen(text) == soll


def test_menge_aus_der_seite():
    assert portionen(["12", "12 Stücke"]) == (None, "12 Stücke")
    assert portionen(["4", "4 Portionen"]) == (4, "")


# --- Mengen --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("basis", "einheit", "anzahl", "text"),
    [
        (4, "", 1, "1 Portion"),
        (1, "Springform 26 cm", 1, "1 Springform 26 cm"),
        (1, "Springform 26 cm", 2, "2 Springformen 26 cm"),
        (2, "Bleche", 1, "1 Blech"),
        (12, "Stücke", 24, "24 Stücke"),
        (1, "Backrahmen", 3, "3 × Backrahmen"),
        (40, "Taler", 80, "80 Taler"),
    ],
)
def test_menge_als_text(basis, einheit, anzahl, text):
    r = essen.Rezept(1, "x", basis, None, False, "Salz", "", "", einheit=einheit)
    assert r.menge(anzahl) == text


def test_kuchen_wird_nicht_umgerechnet_nur_vervielfacht(e):
    zwoelf = KUCHEN | {"name": "Muffins", "portionen": "12", "einheit": "Stücke"}
    _anlegen(e, KUCHEN, zwoelf, SUPPE | {"einheit": "Personen"})
    seite = e.get("/essen/rezepte/1").text
    assert "1 Springform 26 cm" in seite and "250 g" in seite and "Umgerechnet" not in seite
    assert "?p=2" in seite and "?p=0" not in seite
    assert "500 g" in e.get("/essen/rezepte/1?p=2").text
    seite = e.get("/essen/rezepte/2?p=24").text
    assert "24 Stücke" in seite and "?p=12" in seite and "?p=36" in seite
    assert "120 Stücke" in e.get("/essen/rezepte/2?p=999").text, "höchstens zehnfach"
    assert _rezept(e, 3).einheit == "" and "2 Portionen" in e.get("/essen/rezepte/3").text
    for falsch in ({"portionen": "201"}, {"einheit": "x" * 41}, {"einheit": "2 Bleche"}):
        assert e.post("/essen/rezepte/neu", data=KUCHEN | falsch).status_code == 422


def test_kategorie_backen_mit_portionen(e):
    _anlegen(e, KUCHEN | {"portionen": "12", "einheit": ""}, SUPPE | {"k-9": "1"})
    assert _rezept(e).normal == 12 and _rezept(e, 2).normal == 2


def test_andere_einheit_setzt_den_plan_zurueck(e):
    _anlegen(e, PFANNE)
    _planen(e, MO, 1, 4)
    e.post("/essen/rezepte/1/bearbeiten", data=PFANNE | {"portionen": "1", "einheit": "Blech"})
    assert _lesen(e, essen.gericht, MO, MO).portionen == 1


# --- Wochenplan ----------------------------------------------------------------------------------


def test_kuchen_wird_nicht_vorgeschlagen_bleibt_aber_waehlbar(e):
    _anlegen(e, SUPPE, KUCHEN, KUCHEN | {"name": "Süßes Frühstück", "k-5": "1"})
    seite = e.get(f"/essen/tag/{MO}").text
    vorn, hinten = seite.split("Kuchen, Desserts und mehr (1)")
    assert "Linsensuppe" in vorn and "Süßes Frühstück" in vorn and "Kirschkuchen" not in vorn
    assert "Kirschkuchen als Gericht planen" in hinten
    e.post(f"/essen/tag/{MO}", data={"rezept": "2"})
    assert _lesen(e, essen.gericht, MO, MO).menge == "1 Springform 26 cm"


def test_kuchen_zusaetzlich_zum_gericht(e):
    _anlegen(e, SUPPE, KUCHEN)
    _planen(e, _tag(6), 1, 4)
    blatt = e.get("/teile/essen/rezepte/2/planen?p=2").text
    vorn = blatt.split("Als Gericht des Tages")[0]
    assert "zu: Linsensuppe" in vorn and 'name="dazu" value="1"' in vorn
    e.post(f"/essen/tag/{_tag(6)}", data={"rezept": "2", "portionen": "2", "dazu": "1"})
    seite = e.get("/essen").text
    assert "Linsensuppe" in seite and "dazu: Kirschkuchen" in seite
    z = _einkauf(e)
    assert z["Mehl"].menge == "500 g" and z["Linsen"].menge == "250 g"
    assert "2 Springformen 26 cm" in e.get(f"/essen/tag/{_tag(6)}").text
    assert _lesen(e, morgen._essen, _tag(6)) == "Heute gibt es: Linsensuppe und Kirschkuchen"
    assert _lesen(e, essen.rezept, 2, _tag(8)).zuletzt == _tag(6)
    e.post(f"/essen/tag/{_tag(6)}", data={"leer": "1"})  # der Kuchen bleibt
    assert "Mehl" in _einkauf(e) and "Linsen" not in _einkauf(e)
    e.post(f"/essen/tag/{_tag(6)}", data={"dazu_leer": "2"})
    assert not _einkauf(e)


def test_dazu_hat_grenzen(e):
    _anlegen(e, *(KUCHEN | {"name": f"K{i}"} for i in range(6)))
    for i in range(1, 6):
        assert e.post(f"/essen/tag/{MO}", data={"rezept": i, "dazu": "1"}).status_code == 303
    assert e.post(f"/essen/tag/{MO}", data={"rezept": 1, "dazu": "1"}).status_code == 303
    assert e.post(f"/essen/tag/{MO}", data={"rezept": 6, "dazu": "1"}).status_code == 422
    assert e.post(f"/essen/tag/{MO}", data={"dazu_leer": "x"}).status_code == 422
    assert "Dazu:" in e.get("/teile/essen").text
    e.post("/essen/rezepte/1/entfernen")
    assert len(_lesen(e, essen.dazu, MO, MO, MO)[MO]) == 4


# --- PDF -----------------------------------------------------------------------------------------


def _satz(b):
    """Alle Texte des Satzes, je Seite."""
    seiten = rezeptpdf._Satz().rezept(b)
    return [[s[3] for s in x.stuecke if s[0] == "text"] for x in seiten]


def _blatt(**mehr):
    grund = {"name": "Suppe", "menge": "2 Portionen", "zutaten": zt.liste("1½ kg Möhren\nSalz")}
    return rezeptpdf.Blatt(**grund | {"schritte": ["Kochen."]} | mehr)


def test_pdf_aus_dem_rezept(e):
    _anlegen(e, SUPPE | {"name": "Linsensuppe „Süß/Sauer“", "link": "https://rezepte.example/x"})
    _planen(e, MO)
    r = e.get("/essen/rezepte/1/pdf?p=4")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.content.startswith(b"%PDF-") and r.headers["cache-control"] == "private, no-cache"
    kopf = r.headers["content-disposition"]
    assert kopf.startswith("attachment") and "Linsensuppe%20%E2%80%9ES%C3%BC%C3%9F%20Sauer" in kopf
    assert "frame-ancestors 'self'" in r.headers["content-security-policy"]
    zeigen = e.get("/essen/rezepte/1/pdf?zeigen=1").headers["content-disposition"]
    assert zeigen.startswith("inline")
    assert b"rezepte.example/x" in r.content
    for intern in (b"testserver", b"/essen", b"Alex", b"Kim", b"Zuhause", b"/Author"):
        assert intern not in r.content
    assert e.get("/essen/rezepte/9/pdf").status_code == 404
    e.post("/abmelden")
    e.cookies.clear()
    assert e.get("/essen/rezepte/1/pdf").status_code == 303


def test_pdf_nimmt_die_eingestellte_menge(e, monkeypatch):
    blaetter = []
    monkeypatch.setattr(rezeptpdf, "einzeln", lambda b: blaetter.append(b) or b"%PDF-")
    _anlegen(e, SUPPE)
    _hochladen(e, ("x.jpg", _foto(400, 300)))
    for p in ("", "8"):
        e.get(f"/essen/rezepte/1/pdf?p={p}")
    zwei, acht = blaetter
    assert zwei.menge == "2 Portionen" and zwei.zutaten[0].text == "125 g" and zwei.bild
    assert acht.menge == "8 Portionen" and acht.zutaten[0].text == "500 g"


def test_zeichen_im_pdf():
    zeichen = rezeptpdf._Satz().zeichen
    for text, soll in (
        (
            "Äpfel, Öl, süß, ½ TL, 180 °C, „gut“ – 2 × 3",
            "Äpfel, Öl, süß, ½ TL, 180 °C, „gut“ – 2 × 3",
        ),
        ("1⅓ EL", "1 1/3 EL"),
        ("⅔ Tasse", "2/3 Tasse"),
        ("Şiş łosoś", "Sis losos"),
        ("Lecker 🌶️!", "Lecker !"),
        ("a\u200bb\u00a0c\u202ed\x07", "ab cd"),
        ("Борщ", "????"),
        ("A\u0308pfel", "Äpfel"),
    ):
        assert rezeptpdf.lesbar(text, zeichen) == soll


def test_langes_rezept_laeuft_auf_folgeseiten():
    schritte = ["Teil:", *(f"Nummer{i} " + "rühren und warten " * 30 for i in range(40))]
    zutaten = zt.liste("\n".join(f"{i} g Zutat{i}" for i in range(1, 101)))
    seiten = _satz(_blatt(zutaten=zutaten, schritte=schritte))
    alles = " ".join(t for s in seiten for t in s)
    assert 5 < len(seiten) < 20 and all(seiten)
    assert all(f"Nummer{i} " in alles for i in range(40)) and "Zutat100" in alles
    rein = rezeptpdf._Satz().rezept(_blatt(zutaten=zutaten, schritte=schritte))
    for s in rein:
        for x in s.stuecke:
            if x[0] == "text":
                assert 0 < x[2] <= rezeptpdf.UNTEN


def test_nichts_laeuft_ueber_den_rand():
    satz, lang = rezeptpdf._Satz(), "Donaudampfschifffahrtskapitänspfannkuchen" * 6
    b = _blatt(
        name=lang[:120],
        zutaten=zt.liste(f"200 g {lang[:190]}\n1 Packung {lang[:80]}\n{lang[:90]}:"),
        schritte=[lang, f"{lang[:70]}:", "W" * 2000],
        link="https://rezepte.example/" + "x" * 400,
    )
    for s in satz.rezept(b):
        for x in s.stuecke:
            if x[0] == "text":
                ende = x[1] + satz.breite(x[3], x[4], x[5])
                assert ende <= rezeptpdf.BREIT - rezeptpdf.RAND + 0.1, x
    text = "".join(t.rstrip("-") for s in _satz(b) for t in s)
    assert text.count("W") >= 2000


def test_menge_und_einheit_bleiben_zusammen():
    zeilen = [t for s in _satz(_blatt(schritte=["Etwa " * 13 + "30 Minuten kochen."])) for t in s]
    assert not any(z.endswith(" 30") for z in zeilen)


def test_schlimmster_fall_bleibt_begrenzt(monkeypatch):
    b = _blatt(schritte=["Wort " * 400] * 60, zutaten=zt.liste("x" * 199 + "\n" + "Salz\n" * 99))
    assert len(rezeptpdf._Satz().rezept(b)) < rezeptpdf.SEITEN_JE_REZEPT
    monkeypatch.setattr(rezeptpdf, "SEITEN_JE_REZEPT", 3)
    with pytest.raises(EingabeFehler, match="zu lang"):
        rezeptpdf.einzeln(b)
    monkeypatch.setattr(rezeptpdf, "FRIST_S", -1)
    with pytest.raises(EingabeFehler, match="zu lang"):
        rezeptpdf.einzeln(_blatt())


@pytest.mark.parametrize("bild", [b"", b"kein Bild", PNG, _foto(400, 900), _foto(900, 400, 6)])
def test_pdf_mit_jedem_bild(bild):
    assert rezeptpdf.einzeln(_blatt(bild=bild)).startswith(b"%PDF-")


def test_pdf_ohne_schritte_und_fremde_auszeichnung():
    assert rezeptpdf.einzeln(_blatt(schritte=[]))
    text = " ".join(
        t for s in _satz(_blatt(schritte=["**fett** <b>x</b> [l](file:///etc)"])) for t in s
    )
    assert "**fett** <b>x</b> [l](file:///etc)" in text


@pytest.mark.parametrize(
    ("link", "bleibt"),
    [
        ("https://www.rezepte.example/a?b=1", True),
        ("http://drucker.local/x", False),
        ("https://dash.beispiel.example/essen", False),
        ("http://server/x", False),
        ("http://192.0.2.7/x", False),
        ("http://127.0.0.1:8000/", False),
        ("https://wer:geheim@rezepte.example/", False),
        ("javascript:alert(1)", False),
        ("", False),
    ],
)
def test_nur_oeffentliche_quellen(link, bleibt):
    assert rezeptpdf.quelle(link, "dash.beispiel.example") == (link if bleibt else "")


@pytest.mark.parametrize(
    ("name", "datei"),
    [
        ("Kirschkuchen", "Kirschkuchen.pdf"),
        ("../../x: y?", "x y.pdf"),
        ("Süß \r\n<b>", "Süß b.pdf"),
        ("...", "Rezept.pdf"),
        ("a" * 200, "a" * 80 + ".pdf"),
    ],
)
def test_dateiname(name, datei):
    assert rezeptpdf.dateiname(name) == datei


def test_heft(e, monkeypatch):
    _anlegen(e, SUPPE | {"k-2": "1"}, PFANNE, KUCHEN | {"k-9": "1"})
    seite = e.get("/essen/heft?kategorie=9").text
    assert 'value="Dessert"' in seite and "Kirschkuchen" in seite and "Linsensuppe" not in seite
    assert "Unsere Rezepte" in e.get("/essen/heft").text
    r = e.get("/essen/heft.pdf?r=1&r=2&r=3&r=77&r=x&titel=Für%20Oma")
    assert (
        r.content.startswith(b"%PDF-") and "F%C3%BCr%20Oma.pdf" in r.headers["content-disposition"]
    )
    r = e.get("/essen/heft.pdf?titel=Leer")
    assert r.status_code == 422 and "mindestens ein Rezept" in r.text
    gebaut = []
    monkeypatch.setattr(rezeptpdf, "heft", lambda t, b: gebaut.append((t, b)) or b"%PDF-")
    e.get("/essen/heft.pdf?r=1&r=2&r=3&titel=")
    titel, blaetter = gebaut[0]
    assert titel == "Unsere Rezepte"
    assert [(b.gruppe, b.menge) for b in blaetter] == [
        ("Suppe", "4 Portionen"),
        ("Kuchen und Torten", "1 Springform 26 cm"),
        ("Weitere Rezepte", "2 Portionen"),
    ]
    e.get("/essen/heft.pdf?r=3&kategorie=9")
    assert gebaut[1][1][0].gruppe == "Dessert"
    monkeypatch.setattr(rezeptpdf, "REZEPTE_MAX", 2)
    assert e.get("/essen/heft.pdf?r=1&r=2&r=3").status_code == 422


def test_heft_seitenzahlen_stimmen():
    lang = _blatt(name="Lang", schritte=["rühren " * 280] * 9)
    satz = rezeptpdf._Satz()
    n = len(satz.rezept(lang))
    assert n > 1
    eintraege = [("A", "Lang", 1), ("B", "Kurz", n + 1)]
    vorn = satz.verzeichnis("Heft", eintraege)
    ziele = [x[4] for s in vorn for x in s.stuecke if x[0] == "eintrag"]
    assert ziele == [1, n + 1]
    daten = rezeptpdf.heft("Heft", [lang, _blatt(name="Kurz")])
    assert daten.count(b"/Type /Page\n") == len(vorn) + n + 1
    viele = satz.verzeichnis("Heft", [("A", f"Rezept {i}", i) for i in range(1, 101)])
    assert len(viele) == 4 and sum(x[0] == "eintrag" for s in viele for x in s.stuecke) == 100


def test_neues_nur_im_eingeschalteten_bereich(c):
    c.post("/einstellungen/bereiche", data={"bereich": ["haushalt"]})
    for pfad in ("/essen/kategorien", "/essen/einordnen", "/essen/heft", "/essen/rezepte/1/pdf"):
        assert c.get(pfad).status_code == 404


def test_link_ohne_kategorieangabe_bleibt_ohne(e, attrappen):
    attrappen.seiten = {"rezepte.example/kuerbis": _html(LD | {"name": "Ofengemüse"})}
    assert " checked" not in e.get(_holen(e)).text
    assert isinstance(attrappen.seiten["rezepte.example/kuerbis"], httpx.Response)


def test_plan_vier_wochen_spaeter_zeigt_dazu_auch(e):
    _anlegen(e, KUCHEN)
    tag = MO + timedelta(days=28)
    e.post(f"/essen/tag/{tag}", data={"rezept": "1", "dazu": "1"})
    seite = e.get(f"/essen?ab={tag}").text
    assert "dazu: Kirschkuchen" in seite and "Einkauf: " in seite
