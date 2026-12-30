"""Zutatenzeilen lesen, umrechnen und zusammenzählen. Ohne Datenbank und ohne Netz.

Gespeichert wird die Zeile so, wie sie jemand geschrieben hat („2–3 Zehen Knoblauch, gehackt“).
Menge, Einheit und Name entstehen erst beim Lesen.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, replace

# Einheit → (Mehrzahl, Schreibweisen in Kleinbuchstaben ohne Punkt)
EINHEITEN = {
    "g": ("g", "g gr gramm"),
    "kg": ("kg", "kg kilo kilogramm"),
    "ml": ("ml", "ml milliliter"),
    "cl": ("cl", "cl zentiliter"),
    "dl": ("dl", "dl deziliter"),
    "l": ("l", "l ltr liter"),
    "EL": ("EL", "el essl esslöffel"),
    "TL": ("TL", "tl teel teelöffel"),
    "cm": ("cm", "cm zentimeter"),
    "Stück": ("Stück", "stück stücke stk stck st"),
    "Zehe": ("Zehen", "zehe zehen knoblauchzehe"),
    "Prise": ("Prisen", "prise prisen pr"),
    "Msp.": ("Msp.", "msp messerspitze messerspitzen"),
    "Spritzer": ("Spritzer", "spritzer"),
    "Schuss": ("Schuss", "schuss"),
    "Tropfen": ("Tropfen", "tropfen"),
    "Handvoll": ("Handvoll", "handvoll handvolle"),
    "Tasse": ("Tassen", "tasse tassen"),
    "Bund": ("Bund", "bund bd bünde"),
    "Dose": ("Dosen", "dose dosen"),
    "Glas": ("Gläser", "glas gläser"),
    "Packung": ("Packungen", "packung packungen pck pkg pkt päckchen paket pakete"),
    "Becher": ("Becher", "becher"),
    "Flasche": ("Flaschen", "flasche flaschen"),
    "Beutel": ("Beutel", "beutel"),
    "Tüte": ("Tüten", "tüte tüten"),
    "Würfel": ("Würfel", "würfel"),
    "Scheibe": ("Scheiben", "scheibe scheiben"),
    "Stange": ("Stangen", "stange stangen"),
    "Zweig": ("Zweige", "zweig zweige"),
    "Stiel": ("Stiele", "stiel stiele"),
    "Blatt": ("Blätter", "blatt blätter"),
    "Kopf": ("Köpfe", "kopf köpfe"),
    "Knolle": ("Knollen", "knolle knollen"),
    "Kugel": ("Kugeln", "kugel kugeln"),
}
_KURZ = {wort: e for e, (_, worte) in EINHEITEN.items() for wort in worte.split()}
# Zum Zusammenzählen auf eine gemeinsame Einheit
GRUND = {"kg": ("g", 1000), "l": ("ml", 1000), "dl": ("ml", 100), "cl": ("ml", 10)}
GROSS = {"g": "kg", "ml": "l"}
# Beim Einkaufen gibt es nur ganze
_GANZE = (
    "Stück Zehe Bund Dose Glas Packung Becher Flasche Beutel Tüte Würfel Scheibe Stange Zweig "
    "Stiel Blatt Kopf Knolle Kugel"
)
GANZE = frozenset(_GANZE.split())
OHNE = "ohne"  # Einheit für Zutaten ohne Menge

ZAHL = (
    r"(?:\d{1,5}\s+\d{1,3}/\d{1,3}|\d{1,3}/\d{1,3}"
    r"|[1-9]\d{0,2}(?:\.\d{3})+,\d{1,4}(?!\d)"  # 1.234,56
    r"|\d{1,3}(?:\.\d{3})+(?![\d,])|\d{1,6}(?:[.,]\d{1,4})?)"
)
_MENGE = re.compile(
    rf"(?<![\w.,/])(?:(?P<mal>\d{{1,2}})\s*[x×]\s*)?(?P<von>{ZAHL})"
    rf"(?:\s*(?:-|bis)\s*(?P<bis>{ZAHL}))?(?![\d/])(?!\s*%)(?!-[^\W\d])"
    r"(?:\s*(?P<einheit>[^\W\d_]+(?:\([a-z]{1,2}\)|/[a-z]{1,2}\b)?)\.?(?![\w]))?"
)
_VORSATZ = re.compile(r"^(?:[•·*–—-]\s+|(?:ca|circa|etwa|ungefähr|rund)\b\.?\s*)+", re.IGNORECASE)
_EIN = re.compile(r"^(?:eine[nr]?|ein)\s+(?=\S)", re.IGNORECASE)
_KLAMMER = re.compile(r"\([^()]*\)")


@dataclass(frozen=True)
class Zutat:
    name: str
    menge: float | None = None
    bis: float | None = None  # obere Grenze bei „2–3 Zehen“
    einheit: str = ""
    titel: bool = False  # Zwischenüberschrift wie „Für den Teig:“

    def mal(self, faktor: float) -> Zutat:
        if self.menge is None or faktor == 1:
            return self
        klein = {"kg": "g", "l": "ml"}.get(self.einheit)
        if klein and (self.bis or self.menge) * faktor < 1:  # 600 g liest sich besser als 0,6 kg
            return replace(self, einheit=klein).mal(faktor * 1000)
        return replace(self, menge=self.menge * faktor, bis=self.bis * faktor if self.bis else None)

    @property
    def text(self) -> str:
        """Menge und Einheit, leer ohne Menge."""
        return menge_text(self.menge, self.einheit, self.bis)


def glatt(text: str) -> str:
    """Brüche wie ½ als „1/2“, alle Striche als „-“, einfache Leerzeichen."""
    out = []
    for z in text:
        zerlegt = unicodedata.normalize("NFKC", z) if unicodedata.category(z) == "No" else ""
        out.append(f" {zerlegt.replace(chr(0x2044), '/')}" if chr(0x2044) in zerlegt else z)
    text = "".join(out).replace(chr(0x2044), "/")
    return " ".join(re.sub(r"[‐‑‒–—−]", "-", text).split())


def zahl(text: str) -> float | None:
    """„1/2“, „1 1/2“, „1,5“, „1.500“ (tausendfünfhundert), „1.234,56“."""
    if "/" in text:
        *ganz, bruch = text.split()
        oben, unten = bruch.split("/")
        if not int(unten):
            return None
        return (int(ganz[0]) if ganz else 0) + int(oben) / int(unten)
    if re.fullmatch(r"[1-9]\d{0,2}(?:\.\d{3})+", text):
        return float(text.replace(".", ""))
    if "." in text and "," in text:
        text = text.replace(".", "")
    return float(text.replace(",", "."))


def einheit_von(wort: str | None) -> str | None:
    wort = re.sub(r"\([a-z]+\)$|/[a-z]+$", "", (wort or "").casefold())
    return _KURZ.get(wort)


def _werte(m: re.Match) -> tuple[float, float | None] | None:
    von, bis = zahl(m["von"]), zahl(m["bis"]) if m["bis"] else None
    if not von:
        return None
    mal = int(m["mal"]) if m["mal"] else 1
    if bis is not None and bis <= von:
        bis = None
    return (von * mal, bis * mal if bis else None) if mal else None


def mengen(text: str) -> list[tuple[int, float, float | None, str]]:
    """Alle Mengen in einem glatten Text: Stelle, Menge, Obergrenze, Einheit (sonst „Stück“)."""
    out = []
    for m in _MENGE.finditer(text):
        if w := _werte(m):
            out.append((m.start(), *w, einheit_von(m["einheit"]) or "Stück"))
    return out


def lesen(zeile: str) -> Zutat:
    roh = glatt(zeile)
    if roh.endswith(":"):
        return Zutat(roh[:-1].strip(), titel=True)
    text = _VORSATZ.sub("", roh) or roh
    if (m := _EIN.match(text)) and einheit_von(text[m.end() :].split()[0].rstrip(".")):
        text = f"1 {text[m.end() :]}"
    m = _MENGE.match(text)
    if m is None:
        erstes, _, rest = text.partition(" ")
        if rest and einheit_von(erstes) in ("Prise", "Msp.", "Spritzer", "Schuss", "Handvoll"):
            return Zutat(rest, 1.0, None, einheit_von(erstes))
        # „Mehl 200 g“ und „Mehl: 200 g“
        for m in _MENGE.finditer(text):
            if m.end() == len(text) and einheit_von(m["einheit"]) and (w := _werte(m)):
                name = text[: m.start()].rstrip(" ,:-")
                return Zutat(name, *w, einheit_von(m["einheit"])) if name else Zutat(text)
        return Zutat(text)
    if (w := _werte(m)) is None:
        return Zutat(text)
    einheit = einheit_von(m["einheit"])
    rest = text[m.end() if einheit else (m.start("einheit") if m["einheit"] else m.end()) :]
    rest = rest.lstrip(" .,:")
    if not rest:  # „2 Becher“: Die Einheit ist selbst der Artikel
        if not m["einheit"]:
            return Zutat(text)
        return Zutat(m["einheit"], *w, "Stück")
    if (k := _KLAMMER.match(rest)) and rest[k.end() :].strip():  # „2 Dosen (à 400 g) Tomaten“
        rest = f"{rest[k.end() :].strip()} {k.group()}"
    return Zutat(rest, *w, einheit or "Stück")


def liste(text: str) -> list[Zutat]:
    return [lesen(z) for z in text.splitlines() if z.strip()]


# --- Anzeigen ----------------------------------------------------------------------------------

_BRUECHE = ((1 / 4, "¼"), (1 / 3, "⅓"), (1 / 2, "½"), (2 / 3, "⅔"), (3 / 4, "¾"))


def zahl_text(x: float, einheit: str) -> str:
    if einheit in ("g", "ml", "cl", "cm") and x >= 20:
        return str(round(x))
    if einheit in ("kg", "l", "dl"):
        stellen = 2
    elif einheit in ("g", "ml", "cl", "cm"):
        stellen = 1
    else:
        ganz, rest = int(x + 0.02), x - int(x + 0.02)
        for wert, zeichen in _BRUECHE:
            if abs(rest - wert) < 0.02 and ganz < 20:
                return f"{ganz or ''}{zeichen}"
        stellen = 1
    # Sehr wenig ist nie nichts
    x = max(x, 10.0**-stellen)
    return f"{x:.{stellen}f}".rstrip("0").rstrip(".").replace(".", ",")


def menge_text(menge: float | None, einheit: str, bis: float | None = None) -> str:
    if menge is None:
        return ""
    zahlen = zahl_text(menge, einheit)
    if bis and (oben := zahl_text(bis, einheit)) != zahlen:
        zahlen = f"{zahlen}–{oben}"
    viele = (bis or menge) > 1.01
    return f"{zahlen} {EINHEITEN[einheit][0] if viele else einheit}"


# --- Zeiten in der Anleitung ----------------------------------------------------------------------

_DAUER = re.compile(
    rf"(?<![\w.,/])({ZAHL})(?:\s*(?:-|bis)\s*{ZAHL})?\s*(min(?:uten?)?|st(?:unden?|d)|h)\b",
    re.IGNORECASE,
)


def dauern(schritt: str) -> list[int]:
    """Minuten für den Wecker. Bei „10 bis 15 Minuten“ klingelt er nach zehn."""
    out = []
    for z, einheit in _DAUER.findall(glatt(schritt)):
        minuten = round((zahl(z) or 0) * (1 if einheit.lower().startswith("m") else 60))
        if 1 <= minuten <= 1440 and minuten not in out:
            out.append(minuten)
    return out


# --- Einkaufen ---------------------------------------------------------------------------------

_BEI = (
    "ein eine einen etwas wenig groß große großer großes großen klein kleine kleiner kleines "
    "kleinen mittelgroß mittelgroße mittelgroßer frisch frische frischer frisches frischen reif "
    "reife reifer reifes bio gewürfelt gewürfelte gehackt fein grob optional evtl"
)
_BEIWERK = frozenset(_BEI.casefold().split())
_BESONDERS = {"eier": "ei", "eiern": "ei", "äpfel": "apfel", "äpfeln": "apfel"}


def stamm(wort: str) -> str:
    """Ein- und Mehrzahl fallen zusammen: Tomate und Tomaten, Zwiebel und Zwiebeln."""
    wort = wort.casefold()
    if wort in _BESONDERS:
        return _BESONDERS[wort]
    if len(wort) > 4 and wort.endswith("en"):
        return wort[:-2]
    if len(wort) > 4 and wort.endswith(("eln", "ern")):
        return wort[:-1]
    return wort[:-1] if len(wort) > 3 and wort.endswith("e") else wort


def artikel(name: str) -> str:
    """Der Name für die Einkaufsliste, ohne „gehackt“ und Klammern."""
    kurz = _KLAMMER.sub(" ", re.sub(r"(?<=\w)\([a-zäöü]{1,3}\)", "", name))
    kurz = re.split(r",| (?:zum|zur|für|nach) ", kurz)[0]
    return " ".join(kurz.split()) or name


def stichwort(name: str) -> str:
    worte = re.findall(r"[\w-]+", artikel(name).casefold())
    return " ".join(stamm(w) for w in worte if w not in _BEIWERK) or name.casefold()


def grund(menge: float, einheit: str) -> tuple[float, str]:
    ziel, faktor = GRUND.get(einheit, (einheit, 1))
    return menge * faktor, ziel


def ganz(menge: float, einheit: str) -> float:
    """Stücke werden aufgerundet, aus 2,5 Zwiebeln werden drei."""
    return float(math.ceil(menge - 1e-6)) if einheit in GANZE else menge


def kauf_text(menge: float, einheit: str) -> str:
    if einheit == OHNE:
        return ""
    menge = ganz(menge, einheit)
    if einheit in GROSS and round(menge) >= 1000:
        menge, einheit = menge / 1000, GROSS[einheit]
    return menge_text(menge, einheit)


GEMUESE, KUEHL, TROCKEN, SONST, VORRAT = "gemuese", "kuehl", "trocken", "sonst", "vorrat"
ABTEILUNGEN = {
    GEMUESE: "Gemüse und Obst",
    KUEHL: "Kühlregal",
    TROCKEN: "Trockenes",
    SONST: "Sonstiges",
    VORRAT: "Meist im Haus",
}
_WOERTER = {
    GEMUESE: "Zwiebel Knoblauch Kartoffel Tomate Paprika Paprikaschote Zucchini Aubergine Möhre "
    "Karotte Lauch Porree Sellerie Spinat Salat Gurke Brokkoli Blumenkohl Kohl Kohlrabi Rosenkohl "
    "Wirsing Kürbis Champignon Pilz Pfifferling Spargel Fenchel Rettich Radieschen Mangold Rucola "
    "Schalotte Ingwer Chili Chilischote Peperoni Avocado Zitrone Limette Orange Apfel Birne Banane "
    "Beere Erdbeere Himbeere Heidelbeere Kirsche Traube Mango Ananas Pfirsich Pflaume Petersilie "
    "Schnittlauch Basilikum Koriandergrün Dill Minze Rosmarin Thymian Salbei Kresse Süßkartoffel "
    "Beete Knollensellerie Zuckerschote Sprosse Kräuter Lauchzwiebel Frühlingszwiebel "
    "Staudensellerie",
    KUEHL: "Milch Sahne Schlagsahne Schmand Butter Margarine Käse Parmesan Feta Hirtenkäse "
    "Mozzarella Gouda Emmentaler Quark Joghurt Frischkäse Ricotta Mascarpone Halloumi Ei Eigelb "
    "Eiweiß Fleisch Hack Hackfleisch Gehacktes Speck Schinken Wurst Würstchen Salami Hähnchen "
    "Hähnchenbrust Hähnchenschenkel Hähnchenbrustfilet Pute Putenbrust Filet Schnitzel Steak "
    "Gulasch Lachs Fisch Kabeljau Garnele Tofu Räuchertofu Blätterteig Pizzateig Hefe Gnocchi "
    "Tortellini Spätzle Fraîche Fraiche Cheese",
    TROCKEN: "Nudel Spaghetti Penne Pasta Rigatoni Fusilli Tagliatelle Makkaroni Lasagneplatte "
    "Reis Linse Bohne Kichererbse Erbse Mais Couscous Bulgur Quinoa Grieß Haferflocken Hirse "
    "Polenta Kokosmilch Tomatenmark Passata Kokosraspel Rosine Nuss Walnuss Haselnuss Mandel "
    "Cashewkern Pinienkern Kern Sesam Schokolade Kakao Honig Marmelade Erdnussbutter Mandelmus "
    "Brot Brötchen Toast Toastbrot Tortilla Wrap Semmelbrösel Paniermehl Knäckebrot Wein Rotwein "
    "Weißwein Olive Kaper Apfelmus Sauerkraut Thunfisch Pesto Ketchup Currypaste Ahornsirup",
    VORRAT: "Öl Olivenöl Salz Pfeffer Zucker Mehl Essig Senf Wasser Brühe Brühwürfel Pulver Stärke "
    "Natron Zimt Muskat Muskatnuss Kreuzkümmel Kümmel Kurkuma Oregano Majoran Lorbeerblatt "
    "Paprikapulver Currypulver Curry Gewürz Sojasauce Sojasoße Vanillezucker Nelke Koriander "
    "Chiliflocken",
}
NACH_WORT = {stamm(w): a for a, worte in _WOERTER.items() for w in worte.split()}
# Bei Mehrdeutigem entscheidet ein Wort davor: gehackte Tomaten stehen in der Dose
_VERARBEITET = ("gehackt", "passiert", "stückig", "geschält", "getrocknet")


def abteilung(name: str) -> str:
    """Das Ende des Worts zählt: Kokosmilch ist keine Kuhmilch, Kartoffelmehl kein Gemüse."""
    worte = [stamm(w) for w in re.findall(r"[^\W\d_]+", artikel(name))]
    for wort in reversed(worte):
        # Kurzes wie „Ei“ nur als ganzes Wort, sonst wäre auch Brei eins
        treffer = [
            k for k in NACH_WORT if wort == k or (wort.endswith(k) and (len(k) > 2 or k == "öl"))
        ]
        if treffer:
            a = NACH_WORT[max(treffer, key=len)]
            if a == GEMUESE and any(w.startswith(_VERARBEITET) for w in worte):
                return VORRAT if "getrocknet" in " ".join(worte) else TROCKEN
            return a
    return SONST


@dataclass
class Posten:
    """Eine Zutat, über alle Gerichte zusammengezählt, in Grundeinheit."""

    schluessel: str
    name: str
    einheit: str
    menge: float
    tage: list


def zusammenzaehlen(gerichte) -> dict[str, Posten]:
    """`gerichte`: (Tag, Zutaten für die geplanten Portionen)."""
    out: dict[str, Posten] = {}
    for tag, zutaten in gerichte:
        for z in zutaten:
            if z.titel:
                continue
            menge, einheit = (1.0, OHNE)
            if z.menge is not None:
                menge, einheit = grund(z.bis or z.menge, z.einheit)
            k = f"{stichwort(z.name)}|{einheit}"
            p = out.setdefault(k, Posten(k, artikel(z.name), einheit, 0.0, []))
            p.menge = 1.0 if einheit == OHNE else p.menge + menge
            if tag not in p.tage:
                p.tage.append(tag)
    return out
