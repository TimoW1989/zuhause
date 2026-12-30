"""Zutaten lesen, umrechnen, zusammenzählen."""

import pytest

from app import zutaten as zt
from app.zutaten import Zutat, lesen


@pytest.mark.parametrize(
    ("zeile", "menge", "bis", "einheit", "name"),
    [
        ("200 g Rote Linsen", 200, None, "g", "Rote Linsen"),
        ("200g Mehl", 200, None, "g", "Mehl"),
        ("1,5 kg Kartoffeln", 1.5, None, "kg", "Kartoffeln"),
        ("1.5 l Wasser", 1.5, None, "l", "Wasser"),
        ("1.500 g Mehl", 1500, None, "g", "Mehl"),
        ("1.000 g Mehl", 1000, None, "g", "Mehl"),
        ("1.234,5 g Mehl", 1234.5, None, "g", "Mehl"),
        ("Mehl 1.234,56 g", 1234.56, None, "g", "Mehl"),
        ("0.125 l Milch", 0.125, None, "l", "Milch"),
        ("½ TL Salz", 0.5, None, "TL", "Salz"),
        ("1½ EL Öl", 1.5, None, "EL", "Öl"),
        ("1 ½ EL Öl", 1.5, None, "EL", "Öl"),
        ("1 1/2 Tassen Mehl", 1.5, None, "Tasse", "Mehl"),
        ("1/4 Liter Sahne", 0.25, None, "l", "Sahne"),
        ("3⁄4 l Brühe", 0.75, None, "l", "Brühe"),
        ("2-3 Zehen Knoblauch", 2, 3, "Zehe", "Knoblauch"),
        ("2 – 3 Zehe/n Knoblauch", 2, 3, "Zehe", "Knoblauch"),
        ("1 bis 2 Zwiebeln", 1, 2, "Stück", "Zwiebeln"),
        ("1 Zwiebel(n)", 1, None, "Stück", "Zwiebel(n)"),
        ("1 große Zwiebel", 1, None, "Stück", "große Zwiebel"),
        ("2 Dose/n Tomaten, stückige", 2, None, "Dose", "Tomaten, stückige"),
        ("2 Dosen (à 400 g) Tomaten", 2, None, "Dose", "Tomaten (à 400 g)"),
        ("2 x 400 g Tomaten", 800, None, "g", "Tomaten"),
        ("ca. 300 ml Brühe", 300, None, "ml", "Brühe"),
        ("• 3 EL. Öl", 3, None, "EL", "Öl"),
        ("- 3 Eier", 3, None, "Stück", "Eier"),
        ("eine Prise Zucker", 1, None, "Prise", "Zucker"),
        ("Prise Salz", 1, None, "Prise", "Salz"),
        ("Mehl 200 g", 200, None, "g", "Mehl"),
        ("Mehl: 200 g", 200, None, "g", "Mehl"),
        ("2 Becher", 2, None, "Stück", "Becher"),
        ("etwas Salz", None, None, "", "etwas Salz"),
        ("Salz und Pfeffer", None, None, "", "Salz und Pfeffer"),
        ("7-Kräuter-Mischung", None, None, "", "7-Kräuter-Mischung"),
        ("30 % Sahne", None, None, "", "30 % Sahne"),
        ("Mehl Type 405", None, None, "", "Mehl Type 405"),
        ("1/0 Zwiebel", None, None, "", "1/0 Zwiebel"),
        ("0 g Zucker", None, None, "", "0 g Zucker"),
        ("5", None, None, "", "5"),
    ],
)
def test_zeilen_lesen(zeile, menge, bis, einheit, name):
    z = lesen(zeile)
    assert (z.menge, z.bis, z.einheit, z.name) == (menge, bis, einheit, name)


def test_zwischenueberschrift():
    assert lesen("Für den Teig:") == Zutat("Für den Teig", titel=True)
    assert lesen("Für den Teig:").mal(2).menge is None


def test_lange_und_seltsame_zeilen_kosten_keine_zeit():
    for zeile in ("9" * 5000, "1/" * 3000, "1 " * 3000, "- " * 3000, "(" * 3000, "a, " * 3000):
        lesen(zeile), zt.stichwort(zeile), zt.abteilung(zeile), zt.mengen(zeile)


@pytest.mark.parametrize(
    ("zeile", "faktor", "text"),
    [
        ("200 g Linsen", 0.5, "100 g"),
        ("250 g Linsen", 1 / 3, "83 g"),
        ("15 g Hefe", 0.5, "7,5 g"),
        ("1 Zwiebel", 0.5, "½ Stück"),
        ("3 Zwiebeln", 0.5, "1½ Stück"),
        ("1 Zehe Knoblauch", 2, "2 Zehen"),
        ("2 Zehen Knoblauch", 0.5, "1 Zehe"),
        ("1 TL Salz", 0.25, "¼ TL"),
        ("1 TL Salz", 1 / 3, "⅓ TL"),
        ("1 EL Öl", 1.2, "1,2 EL"),
        ("2-3 Zehen Knoblauch", 2, "4–6 Zehen"),
        ("1 kg Mehl", 0.25, "250 g"),
        ("1 TL Safran", 0.01, "0,1 TL"),
        ("3 Zwiebeln", 1 / 3, "1 Stück"),
        ("Salz", 5, ""),
    ],
)
def test_umrechnen(zeile, faktor, text):
    assert lesen(zeile).mal(faktor).text == text


def _zusammen(*zeilen):
    return zt.zusammenzaehlen([(i, [lesen(z)]) for i, z in enumerate(zeilen)])


def test_zusammenzaehlen_ueber_schreibweisen():
    (p,) = _zusammen("1 Zwiebel", "2 große Zwiebeln, gewürfelt", "1 Zwiebel(n)").values()
    assert (p.name, p.menge, p.tage) == ("Zwiebel", 4, [0, 1, 2])
    (p,) = _zusammen("400 g Mehl", "0,6 kg Mehl").values()
    assert zt.kauf_text(p.menge, p.einheit) == "1 kg"
    (p,) = _zusammen("1/4 l Milch", "350 ml Milch").values()
    assert zt.kauf_text(p.menge, p.einheit) == "600 ml"
    assert len(_zusammen("1 Dose Mais", "200 g Mais")) == 2, "verschiedene Einheiten bleiben"
    assert len(_zusammen("1 rote Zwiebel", "1 Zwiebel")) == 2, "rote sind andere"
    (p,) = _zusammen("Salz", "etwas Salz").values()
    assert zt.kauf_text(p.menge, p.einheit) == ""
    assert not _zusammen("Für den Teig:")
    (p,) = _zusammen("1-2 Möhren").values()
    assert p.menge == 2, "eingekauft wird die Obergrenze"


@pytest.mark.parametrize(
    ("menge", "einheit", "text"),
    [
        (2.5, "Stück", "3 Stück"),
        (3.0000000001, "Stück", "3 Stück"),
        (1.01, "Zehe", "2 Zehen"),
        (999, "g", "999 g"),
        (999.6, "g", "1 kg"),
        (1000, "g", "1 kg"),
        (1250, "g", "1,25 kg"),
        (1500, "ml", "1,5 l"),
        (2.5, "EL", "2½ EL"),
        (0.3, "Bund", "1 Bund"),
    ],
)
def test_einkaufsmenge(menge, einheit, text):
    assert zt.kauf_text(menge, einheit) == text


@pytest.mark.parametrize(
    ("name", "abteilung"),
    [
        ("Rote Linsen", "trocken"),
        ("Kokosmilch", "trocken"),
        ("Milch (3,5 %)", "kuehl"),
        ("Kartoffeln, festkochend", "gemuese"),
        ("Kartoffelmehl", "vorrat"),
        ("Cocktailtomaten", "gemuese"),
        ("Gehackte Tomaten", "trocken"),
        ("Tomatenmark", "trocken"),
        ("Olivenöl", "vorrat"),
        ("Öl", "vorrat"),
        ("Gemüsebrühe", "vorrat"),
        ("Paprikapulver", "vorrat"),
        ("Eier", "kuehl"),
        ("Ei", "kuehl"),
        ("Brei", "sonst"),
        ("Hackfleisch", "kuehl"),
        ("Knoblauch", "gemuese"),
        ("Kaugummi", "sonst"),
        ("Salz und Pfeffer", "vorrat"),
        ("123", "sonst"),
    ],
)
def test_abteilung(name, abteilung):
    assert zt.abteilung(name) == abteilung
