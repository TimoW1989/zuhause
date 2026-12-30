"""Ein Rezept aus einer Webseite lesen: erst JSON-LD, dann Mikrodaten (schema.org/Recipe).

Dazu die Seite als reiner Text, falls ein Sprachmodell sie lesen soll. Alles hier ist fremder Text:
Es kommt nichts als HTML heraus, und jede Länge ist begrenzt.
"""

from __future__ import annotations

import html
import json
import re
from collections import deque
from dataclasses import asdict, dataclass, field
from urllib.parse import urljoin

NAME_MAX = 120
ZEILE_MAX = 200
ZUTATEN_MAX = 100
SCHRITT_MAX = 2000
SCHRITTE_MAX = 60
PORTIONEN_MAX = 99
MINUTEN_MAX = 2880
TEXT_MAX = 16000  # so viel Text bekommt das Sprachmodell höchstens
BILDER_MAX = 3


@dataclass(frozen=True)
class Fund:
    """Ein gelesenes, noch nicht geprüftes Rezept."""

    name: str
    zutaten: tuple[str, ...] = ()
    schritte: tuple[str, ...] = ()
    portionen: int | None = None
    portionen_text: str = ""  # was dort steht, wenn es keine Portionen sind („1 Blech“)
    minuten: int | None = None
    vegetarisch: bool = False
    bilder: tuple[str, ...] = field(default=())
    gattung: tuple[str, ...] = ()  # recipeCategory oder was das Sprachmodell gewählt hat
    stichworte: tuple[str, ...] = ()

    def als_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def aus_json(cls, text: str) -> Fund:
        d = json.loads(text)
        listen = ("zutaten", "schritte", "bilder", "gattung", "stichworte")
        return cls(**{k: tuple(w) if k in listen else w for k, w in d.items()})


# --- Die Seite zerlegen ------------------------------------------------------------------------

_STUMM = frozenset(["script", "style", "noscript", "template", "svg", "iframe", "select", "button"])
_RAND = frozenset(["nav", "header", "footer", "aside", "form"])
_LEER = frozenset(
    ["area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"]
)
_VON_SELBST = frozenset(["li", "p", "td", "th", "tr", "dt", "dd"])  # enden auch ohne </li>
_BLOECKE = (
    "p div li tr br h1 h2 h3 h4 h5 h6 section article main ul ol table tbody thead dt dd figure hr "
    "title"
)
_BLOCK = frozenset(_BLOECKE.split())
_WERT = {"meta": "content", "time": "datetime", "img": "src", "a": "href", "link": "href"}


_ROH = frozenset(["script", "style", "textarea", "title", "noscript"])
_NAME = re.compile(r"/?[a-zA-Z][^\s/>]*")
_MERKMAL = re.compile(r"""([^\s=/>"']+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?""")
_HALT = re.compile(r"""=\s*(["'])|>""")
_MARKE_MAX = 10_000


class _Seite:
    """Zerlegt HTML nachsichtig und in einem Durchgang.

    `html.parser` aus Python braucht für absichtlich kaputte Seiten Stunden, und hier kommt an, was
    immer hinter einem Link liegt.
    """

    def __init__(self) -> None:
        self.json: list[str] = []
        self.bild = ""
        self.mikro: dict[str, list[str]] = {}
        self._text: list[str] = []
        self._offen: list[str] = []
        self._still = 0  # Tiefe in Stummem
        self._rand = 0
        self._ld: list[str] | None = None
        self._rezept = 0  # Tiefe des Elements mit itemtype Recipe, -1: schon vorbei
        self._fremd = 0  # Tiefe eines Elements darin, das selbst etwas beschreibt
        self._felder: list[tuple[int, str, list[str]]] = []

    def lesen(self, q: str) -> None:
        stelle, ohne_ende = 0, set()
        while (auf := q.find("<", stelle)) >= 0:
            self.handle_data(html.unescape(q[stelle:auf]))
            if q.startswith("<!--", auf):
                if (zu := q.find("-->", auf + 4)) < 0:
                    return
                stelle = zu + 3
                continue
            m = _NAME.match(q, auf + 1)
            if m is None:
                if q.startswith(("<!", "<?"), auf):
                    if (zu := q.find(">", auf)) < 0:
                        return
                    stelle = zu + 1
                else:  # „< 200 Grad“
                    self.handle_data("<")
                    stelle = auf + 1
                continue
            zu = m.end()
            while (halt := _HALT.search(q, zu)) and halt[1]:  # > in Anführungszeichen zählt nicht
                ende = -1 if halt[1] in ohne_ende else q.find(halt[1], halt.end())
                if ende < 0:
                    ohne_ende.add(halt[1])
                zu = halt.end() if ende < 0 else ende + 1
            if halt is None:
                return
            stelle, tag = halt.end(), m[0].lower()
            if tag.startswith("/"):
                self.handle_endtag(tag[1:])
                continue
            innen = q[m.end() : min(halt.start(), m.end() + _MARKE_MAX)]
            merkmale = [
                (x[1].lower(), html.unescape(x[2] or x[3] or x[4] or ""))
                for x in _MERKMAL.finditer(innen)
            ]
            self.handle_starttag(tag, merkmale)
            if tag in _ROH:
                ende = re.compile(rf"</{tag}\b[^<>]*>", re.IGNORECASE).search(q, stelle)
                roh = q[stelle : ende.start() if ende else len(q)]
                self.handle_data(roh if tag == "script" else html.unescape(roh))
                self.handle_endtag(tag)
                if ende is None:
                    return
                stelle = ende.end()
        self.handle_data(html.unescape(q[stelle:]))

    def handle_starttag(self, tag: str, attrs) -> None:
        w = dict(reversed(attrs))  # doppelt genannt: das erste gilt
        if tag == "script" and "ld+json" in w.get("type", "").lower():
            self._ld = []
        if tag == "meta" and w.get("property") == "og:image" and not self.bild:
            self.bild = w.get("content", "")
        if tag in _VON_SELBST and self._offen and self._offen[-1] == tag:
            self.handle_endtag(tag)
        if tag in _BLOCK:
            self._zeile()
        if tag not in _LEER:
            self._offen.append(tag)
            self._still += tag in _STUMM
            self._rand += tag in _RAND
        self._mikrodaten(tag, w)

    def _mikrodaten(self, tag: str, w: dict[str, str]) -> None:
        if not self._rezept:
            if "schema.org/Recipe" in w.get("itemtype", "") and tag not in _LEER:
                self._rezept = len(self._offen)
            return
        if self._rezept < 0 or self._fremd:
            return
        # Autor, Bewertung und Nährwerte haben auch einen Namen, ihre Felder zählen nicht
        if "itemscope" in w and tag not in _LEER:
            self._fremd = len(self._offen)
        for name in w.get("itemprop", "").split():
            wert = w.get("content") or w.get(_WERT.get(tag, ""), "")
            if wert or tag in _LEER:
                self.mikro.setdefault(name, []).append(wert)
            elif len(self._felder) < 10:
                self._felder.append((len(self._offen), name, []))

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._ld is not None:
            self.json.append("".join(self._ld))
            self._ld = None
        if tag in _BLOCK:
            self._zeile()
        # Nicht geschlossene Elemente dazwischen gelten als geschlossen
        if tag not in self._offen[-50:]:
            return
        while self._offen:
            tiefe, letztes = len(self._offen), self._offen.pop()
            self._still -= letztes in _STUMM
            self._rand -= letztes in _RAND
            while self._felder and self._felder[-1][0] >= tiefe:
                _, name, teile = self._felder.pop()
                self.mikro.setdefault(name, []).append("".join(teile))
            if tiefe <= self._fremd:
                self._fremd = 0
            if tiefe <= self._rezept:
                self._rezept = -1  # nur das erste Rezept
            if letztes == tag:
                break

    def _zeile(self) -> None:
        self._text.append("\n")
        for _, _, teile in self._felder:
            teile.append("\n")

    def handle_data(self, data: str) -> None:
        if self._ld is not None:
            self._ld.append(data)
        if self._still:
            return
        if not self._rand:
            self._text.append(data)
        for _, _, teile in self._felder:
            teile.append(data)

    @property
    def text(self) -> str:
        return zeilen("".join(self._text))


def zeilen(text: str) -> str:
    """Leere Zeilen und doppelte Leerzeichen weg, unsichtbare Zeichen auch."""
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f\xad\u200b-\u200f\u2028-\u202e\ufeff]", " ", text)
    return "\n".join(z for z in (" ".join(z.split()) for z in text.splitlines()) if z)


def als_html(inhalt: bytes, art: str) -> str:
    """Zeichensatz aus der Kopfzeile, sonst aus der Seite, sonst UTF-8."""
    m = re.search(r"charset=[\"']?([\w-]+)", art) or re.search(
        r"charset=[\"']?([\w-]+)", inhalt[:2048].decode("ascii", "replace")
    )
    try:
        return inhalt.decode(m[1] if m else "utf-8", "replace")
    except (LookupError, ValueError):
        return inhalt.decode("utf-8", "replace")


def zerlegen(quelle: str) -> _Seite:
    s = _Seite()
    s.lesen(quelle)
    return s


# --- Felder lesen ------------------------------------------------------------------------------


def klartext(wert) -> str:
    """Text aus einem Feld, das trotzdem HTML enthalten darf. Zeilen bleiben erhalten."""
    if isinstance(wert, (int, float)) and not isinstance(wert, bool):
        return str(wert)
    if not isinstance(wert, str):
        return ""
    text = wert[:50_000]
    for _ in range(2):  # manche Seiten maskieren doppelt
        text = html.unescape(text)
    if "<" in text:
        text = re.sub(r"<(?:br|/p|/li|/div|/h\d)\b[^<>]*>", "\n", text, flags=re.IGNORECASE)
        text = re.sub(r"</?[a-zA-Z!][^<>]*>", "", text)
    return zeilen(text)


def eine_zeile(wert, hoechstens: int) -> str:
    return " ".join(klartext(wert).split())[:hoechstens].strip()


def _als_liste(wert) -> list:
    if isinstance(wert, (list, tuple)):
        return list(wert)
    return [] if wert is None else [wert]


_DAUER = re.compile(
    r"P(?:(?P<w>[\d.,]+)W)?(?:(?P<d>[\d.,]+)D)?"
    r"(?:T(?:(?P<h>[\d.,]+)H)?(?:(?P<m>[\d.,]+)M)?(?:(?P<s>[\d.,]+)S)?)?",
    re.IGNORECASE,
)
_JE = {"w": 10080, "d": 1440, "h": 60, "m": 1, "s": 1 / 60}


def minuten(wert) -> int | None:
    """ISO-Dauer wie PT1H30M, notfalls „1 Std. 30 Min.“ oder eine Zahl."""
    text = eine_zeile(wert, 60)
    summe = 0.0
    try:
        if text.isdigit():
            summe = float(text)
        elif text.upper().startswith("P") and (m := _DAUER.fullmatch(text)):
            summe = sum(float(w.replace(",", ".")) * _JE[k] for k, w in m.groupdict().items() if w)
        else:
            for z, einheit in re.findall(r"(\d+(?:[.,]\d+)?)\s*(st|h|m)", text.lower()):
                summe += float(z.replace(",", ".")) * (1 if einheit == "m" else 60)
    except ValueError:  # „PT1.2.3H“
        return None
    return round(summe) if 1 <= round(summe) <= MINUTEN_MAX else None


_BENANNT = re.compile(r"\d+\s+(?!bis\b)[^\W\d]")
_PERSONEN = re.compile(r"(?:portion|person|serving|people|esser|leute|teller)", re.IGNORECASE)


def portionen(wert) -> tuple[int | None, str]:
    """„4“, „4 Portionen“, „für 4–6 Personen“, ["4", "4 Portionen"]. „1 Blech“ sind keine."""
    texte = [t for x in _als_liste(wert)[:5] if (t := eine_zeile(x, 60))]
    # „12 Stücke“ sagt mehr als eine Zahl daneben
    benannt = next((t for t in texte if _BENANNT.search(t)), "")
    if benannt and not any(_PERSONEN.search(t) for t in texte):
        return None, benannt
    for t in sorted(texte, key=lambda t: not _PERSONEN.search(t)):
        zahl = re.search(r"\d+", t)
        nur_zahl = re.fullmatch(r"(?:für\s+)?\d+(?:[.,]0+)?(?:\s*(?:-|–|bis)\s*\d+)?", t)
        if zahl and (_PERSONEN.search(t) or nur_zahl) and 1 <= int(zahl[0]) <= PORTIONEN_MAX:
            return int(zahl[0]), ""
    return None, texte[0] if texte else ""


_NUMMER = re.compile(
    r"^(?:(?:schritt|step)\s*\d+\s*[:.)-]?|\d{1,2}\s*[.)](?!\d))\s*", re.IGNORECASE
)


def schritte(wert) -> list[str]:
    """Text, Liste, HowToStep, HowToSection mit eigener Überschrift, auch ineinander."""
    out: list[str] = []

    def sammeln(x, tiefe: int) -> None:
        if len(out) >= SCHRITTE_MAX or tiefe > 6:
            return
        if isinstance(x, (list, tuple)):
            for y in x:
                sammeln(y, tiefe + 1)
        elif isinstance(x, dict):
            innen = x.get("itemListElement") or x.get("steps")
            text = klartext(x.get("text")) or klartext(x.get("description"))
            name = eine_zeile(x.get("name"), ZEILE_MAX)
            if innen:
                if name:
                    out.append(f"{name.rstrip(':')}:")
                sammeln(innen, tiefe + 1)
            elif text or name:
                out.append(" ".join((text or name).split()))
        else:
            out.extend(klartext(x).splitlines())

    sammeln(wert, 0)
    sauber = (_NUMMER.sub("", s)[:SCHRITT_MAX].strip() for s in out)
    return [s for s in sauber if s][:SCHRITTE_MAX]


def zutatenzeilen(wert) -> list[str]:
    out = []
    for x in _als_liste(wert)[: ZUTATEN_MAX * 2]:
        if isinstance(x, dict):
            x = x.get("name") or x.get("text")
        teile = klartext(x).splitlines()
        # Ein einzelner Eintrag, ein Text: Zeilenumbrüche darin sind nur Gestaltung
        out += teile if isinstance(wert, str) else [" ".join(teile)]
    out = [re.sub(r"^(\d+) ,(\d)", r"\1,\2", z) for z in out]  # „2 ,5 Liter“ kommt vor
    return [z for z in (z[:ZEILE_MAX].strip() for z in out) if z][:ZUTATEN_MAX]


def bilder_aus(wert, adresse: str) -> tuple[str, ...]:
    out = []
    for x in _als_liste(wert)[:20]:
        if isinstance(x, dict):
            x = x.get("url") or x.get("contentUrl")
        x = x[0] if isinstance(x, list) and x else x
        if isinstance(x, str) and x.strip() and len(x) < 2000:
            try:
                ziel = urljoin(adresse, html.unescape(x.strip()))
            except ValueError:
                continue
            if ziel.startswith(("http://", "https://")) and ziel not in out:
                out.append(ziel)
    return tuple(out[:BILDER_MAX])


def _vegetarisch(d: dict) -> bool:
    diaet = " ".join(str(x) for x in _als_liste(d.get("suitableForDiet"))[:10])
    if re.search(r"Vegetarian|Vegan", diaet):
        return True
    worte = " ".join(
        klartext(x) for k in ("keywords", "recipeCategory") for x in _als_liste(d.get(k))[:50]
    )
    return bool(re.search(r"\b(?:vegetarische?s?|vegane?s?)\b", worte, re.IGNORECASE))


def _worte_aus(wert) -> tuple[str, ...]:
    """Liste oder Text mit Kommas."""
    teile = [t for x in _als_liste(wert)[:20] for t in eine_zeile(x, 500).split(",")]
    return tuple(t for t in (t.strip()[:60] for t in teile) if t)[:30]


def _fund(d: dict, adresse: str, ersatzbild: str) -> Fund | None:
    zutaten = zutatenzeilen(d.get("recipeIngredient") or d.get("ingredients"))
    name = eine_zeile(d.get("name") or d.get("headline"), NAME_MAX)
    if not zutaten or not name:
        return None
    anzahl, text = portionen(d.get("recipeYield") or d.get("yield"))
    einzeln = [minuten(d.get(k)) or 0 for k in ("prepTime", "cookTime")]
    zeit = minuten(d.get("totalTime")) or sum(einzeln) or None
    return Fund(
        name=name,
        zutaten=tuple(zutaten),
        schritte=tuple(schritte(d.get("recipeInstructions"))),
        portionen=anzahl,
        portionen_text=text,
        minuten=zeit if zeit and zeit <= MINUTEN_MAX else None,
        vegetarisch=_vegetarisch(d),
        bilder=bilder_aus(d.get("image"), adresse) or bilder_aus(ersatzbild, adresse),
        gattung=_worte_aus(d.get("recipeCategory")),
        stichworte=_worte_aus(d.get("keywords")),
    )


# --- JSON-LD und Mikrodaten --------------------------------------------------------------------


def _json(text: str):
    text = text.strip().removeprefix("<!--").removesuffix("-->").strip()
    text = text.removeprefix("//<![CDATA[").removesuffix("//]]>").strip().rstrip(";")
    try:
        return json.loads(text, strict=False)  # Zeilenumbrüche in Texten sind häufig
    except (ValueError, RecursionError):
        return None


def _rezepte(daten) -> list[dict]:
    """Alle Knoten vom Typ Recipe, egal wie tief, zum Beispiel in @graph oder mainEntity."""
    out, offen, gesehen = [], deque([daten]), 0
    while offen and gesehen < 20_000:
        x = offen.popleft()
        gesehen += 1
        if isinstance(x, list):
            offen += x
        elif isinstance(x, dict):
            arten = [str(a).rsplit("/", 1)[-1] for a in _als_liste(x.get("@type"))]
            if "Recipe" in arten:
                out.append(x)
            offen += [w for w in x.values() if isinstance(w, (dict, list))]
    return out


def lesen(quelle: str, adresse: str) -> tuple[Fund | None, _Seite]:
    s = zerlegen(quelle)
    funde = [
        f for text in s.json[:50] for d in _rezepte(_json(text)) if (f := _fund(d, adresse, s.bild))
    ]
    if s.mikro and not any(f.schritte for f in funde):
        eins = ("name", "totalTime", "prepTime", "cookTime")
        d = {k: (w[0] if k in eins else w) for k, w in s.mikro.items()}
        funde += [f] if (f := _fund(d, adresse, s.bild)) else []
    # Das vollständigste gewinnt, bei Gleichstand das erste
    funde.sort(key=lambda f: (not f.schritte, -len(f.zutaten)))
    return (funde[0] if funde else None), s


_ZUTATEN = re.compile(r"^.{0,30}\b(?:zutaten|ingredients)\b", re.IGNORECASE | re.MULTILINE)


def nur_rezept(text: str) -> str:
    """Grenzt langen Seitentext auf die Stelle um „Zutaten“ ein und kürzt ihn."""
    if len(text) > TEXT_MAX and (stellen := [m.start() for m in _ZUTATEN.finditer(text)]):
        # Oft steht das Wort schon im Vorspann. Gemeint ist die Stelle, auf die Mengen folgen
        def ziffern(i: int) -> int:
            return sum(z.isdigit() for z in text[i : i + 1200])

        text = text[max(0, max(stellen[:20], key=ziffern) - 1500) :]
    return text[:TEXT_MAX]
