"""Rezepte als PDF auf A4: ein einzelnes Blatt oder ein Heft mit Inhaltsverzeichnis.

Zum Weitergeben: Hinein kommt nur, was in `Blatt` steht, nichts über den Haushalt und keine Adresse
des Dashboards. Rezepttexte sind fremder Text und werden Zeichen für Zeichen gesetzt, nie als
Auszeichnung oder Befehl gelesen. Beim Erzeugen geht nichts ins Netz.

Erst entsteht der Satz als Liste von Seiten, danach wird gezeichnet. So stehen Seitenzahlen fest,
bevor das Verzeichnis entsteht.
"""

from __future__ import annotations

import io
import ipaddress
import re
import threading
import time
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from fpdf import FPDF
from PIL import Image

from app import foto
from app.einstellungen import EingabeFehler
from app.zutaten import Zutat

SCHRIFT = Path(__file__).parent / "static" / "schrift"
SEITEN_JE_REZEPT = 60
REZEPTE_MAX = 100
SEITEN_MAX = 300
FRIST_S = 45.0
ZU_LANG = "Das wird zu lang für ein PDF. Bitte weniger Rezepte auswählen."

# Alles in Millimetern, Schriftgrößen in Punkt
BREIT, HOCH, RAND, OBEN, UNTEN = 210.0, 297.0, 18.0, 18.0, 278.0
VOLL = BREIT - 2 * RAND
LINKS, LUECKE = 62.0, 10.0
RECHTS_X = RAND + LINKS + LUECKE
RECHTS = VOLL - LINKS - LUECKE
PUNKT = 0.3528
ZEILE = 1.42  # Zeilenabstand als Vielfaches der Schriftgröße
QUER, HOCHKANT = (174 / 78, 174 / 78), (0.8, 1.15)

TEXT, LEISE, AKZENT, LINIE = (29, 45, 62), (85, 107, 130), (0, 87, 189), (221, 226, 232)


@dataclass(frozen=True)
class Blatt:
    """Ein Rezept, so wie es hinausgehen darf."""

    name: str
    menge: str
    zutaten: list[Zutat]
    schritte: list[str]
    minuten: int | None = None
    vegetarisch: bool = False
    link: str = ""
    bild: bytes | None = None
    gruppe: str = ""  # Überschrift im Verzeichnis des Hefts


@dataclass
class _Seite:
    stuecke: list[tuple] = field(default_factory=list)
    links_voll: bool = False


# --- Text --------------------------------------------------------------------------------------

_ERSATZ = {
    "‐": "-", "‑": "-", "‒": "–", "―": "—", "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ẞ": "SS",
    "→": "->", "≈": "ca. ", "≤": "höchstens ", "≥": "mindestens ", "▢": "", "☐": "",
}  # fmt: skip


def lesbar(text: str, zeichen) -> str:
    """Nur, was die Schrift kennt: ⅓ wird 1/3, ş wird s, Emojis fallen weg, sonst steht „?“."""
    out: list[str] = []
    for z in unicodedata.normalize("NFC", text):
        art = unicodedata.category(z)
        if art.startswith("Z"):
            out.append(" ")
        elif art.startswith("C"):  # auch unsichtbare Trenn- und Richtungszeichen
            continue
        elif ord(z) in zeichen:
            out.append(z)
        elif z in _ERSATZ:
            out.append(_ERSATZ[z])
        else:
            zerlegt = unicodedata.normalize("NFKD", z).replace("\u2044", "/")
            zerlegt = "".join(x for x in zerlegt if not unicodedata.combining(x))
            if zerlegt and all(ord(x) in zeichen for x in zerlegt):
                bruch = "/" in zerlegt and out and out[-1][-1:].isdigit()
                out.append(f" {zerlegt}" if bruch else zerlegt)
            elif art[0] in "LN":
                out.append("?")
    return " ".join("".join(out).split())


def minuten_text(m: int) -> str:
    if m < 60:
        return f"{m} {'Minute' if m == 1 else 'Minuten'}"
    return f"{m // 60} Std." + (f" {m % 60} Min." if m % 60 else "")


def quelle(link: str, eigener: str = "") -> str:
    """Der Link zum Weitergeben, leer bei Adressen aus dem eigenen Netz oder Dashboard."""
    try:
        teile = urlsplit(link)
        name = (teile.hostname or "").rstrip(".").casefold()
        if teile.scheme not in ("http", "https") or teile.username is not None:
            return ""
    except ValueError:
        return ""
    try:
        return link if ipaddress.ip_address(name).is_global else ""
    except ValueError:
        pass
    intern = r"(?:local|localhost|lan|home|internal|intern|box|arpa|test)"
    if "." not in name or re.search(rf"\.{intern}$", name) or name == eigener.casefold():
        return ""
    return link


_ZUSAMMEN = re.compile(
    r"(?<=\d) (?=(?:k?g|m?l|cl|cm|EL|TL|°C?|Grad|Min(?:uten?|\.)|Std\.|Stunden?|Sekunden)(?!\w))"
)


# --- Satz --------------------------------------------------------------------------------------


class _Satz:
    def __init__(self) -> None:
        self.pdf = FPDF(format="A4")
        self.pdf.set_auto_page_break(False)
        self.pdf.set_margin(0)
        self.pdf.add_font("Figtree", "", SCHRIFT / "figtree-400.ttf")
        self.pdf.add_font("Figtree", "B", SCHRIFT / "figtree-600.ttf")
        self.pdf.set_font("Figtree", size=10)
        self.zeichen = frozenset(self.pdf.current_font.cmap)
        self.ziele: list[tuple[int, float, int]] = []
        self.ende = time.monotonic() + FRIST_S
        self._breite = lru_cache(20_000)(self._messen)

    def _messen(self, text: str, fett: bool) -> float:
        self.pdf.set_font("Figtree", "B" if fett else "", 100)
        return self.pdf.get_string_width(text) / 100

    def breite(self, text: str, gr: float, fett: bool = False) -> float:
        return self._breite(text, fett) * gr

    def text(self, roh: str) -> str:
        return lesbar(roh, self.zeichen)

    def worte(self, roh: str) -> deque[str]:
        """„30 Minuten“ und „180 °C“ bleiben in einer Zeile."""
        return deque(_ZUSAMMEN.sub("\u00a0", self.text(roh)).split(" ")) if roh.strip() else deque()

    def frist(self) -> None:
        if time.monotonic() > self.ende:
            raise EingabeFehler(ZU_LANG)

    def zeile(self, worte: deque[str], breite: float, gr: float, fett: bool = False) -> str:
        """Nimmt so viele Wörter weg, wie passen. Zu lange Wörter werden getrennt."""
        out, belegt, leer = [], 0.0, self.breite(" ", gr, fett)
        while worte:
            w = self.breite(worte[0], gr, fett)
            if out and belegt + leer + w > breite:
                break
            if w > breite:
                wort = worte.popleft()
                n = 1
                while n < len(wort) - 1 and self.breite(f"{wort[: n + 1]}-", gr, fett) <= breite:
                    n += 1
                worte.appendleft(wort[n:])
                trennen = wort[n - 1].isalpha() and wort[n].isalpha() and "/" not in wort
                strich = "-" if trennen else ""
                return f"{wort[:n]}{strich}"
            belegt += w + (leer if out else 0.0)
            out.append(worte.popleft())
        return " ".join(out)

    def umbruch(self, text: str, breite: float, gr: float, fett: bool = False) -> list[str]:
        worte, out = self.worte(text), []
        while worte:
            out.append(self.zeile(worte, breite, gr, fett))
        return out

    # --- Ein Rezept --------------------------------------------------------------------------

    def rezept(self, b: Blatt) -> list[_Seite]:
        self.frist()
        seiten = [_Seite()]
        y = OBEN
        for z in self.umbruch(b.name, VOLL, 25, True):
            y += 25 * PUNKT
            seiten[0].stuecke.append(("text", RAND, y, z, 25, True, TEXT, ""))
            y += 2.2
        angaben = [b.menge, minuten_text(b.minuten) if b.minuten else ""]
        angaben.append("vegetarisch" if b.vegetarisch else "")
        for z in self.umbruch("  ·  ".join(a for a in angaben if a), VOLL, 11.5):
            y += 11.5 * PUNKT * 1.35
            seiten[0].stuecke.append(("text", RAND, y, z, 11.5, False, LEISE, ""))
        y += 7
        links = y
        if b.bild:
            if foto.hochkant(b.bild):
                if bild := foto.zuschneiden(b.bild, HOCHKANT, 620):
                    h = self._bild(seiten[0], bild, RAND, y, LINKS)
                    links = y + h + 7
            elif bild := foto.zuschneiden(b.bild, QUER, 1400):
                y += self._bild(seiten[0], bild, RAND, y, VOLL) + 8
                links = y
        self._zutaten(seiten, b.zutaten, links, LINKS if b.schritte else VOLL)
        nr, y = self._schritte(seiten, b.schritte, y) if b.schritte else (len(seiten) - 1, UNTEN)
        if b.link:
            self._quelle(seiten, b.link, nr, y)
        return seiten

    def _bild(self, seite: _Seite, bild: bytes, x: float, y: float, breite: float) -> float:
        w, h = Image.open(io.BytesIO(bild), formats=("JPEG", "PNG", "WEBP")).size
        hoehe = breite * h / w
        seite.stuecke.append(("bild", x, y, breite, hoehe, bild))
        return hoehe

    def _platz(self, seiten: list[_Seite], nr: int, y: float, noetig: float) -> tuple[int, float]:
        """Dieselbe Stelle oder der Anfang der nächsten Seite."""
        if y + noetig <= UNTEN:
            return nr, y
        if nr + 1 >= SEITEN_JE_REZEPT:
            raise EingabeFehler(ZU_LANG)
        self.frist()
        if nr + 1 == len(seiten):
            seiten.append(_Seite())
        return nr + 1, OBEN

    def _kopf(self, seite: _Seite, text: str, x: float, y: float) -> float:
        seite.stuecke.append(("text", x, y + 4.6, text, 13.5, True, AKZENT, ""))
        return y + 8.6

    def _zutaten(self, seiten: list[_Seite], zutaten: list[Zutat], y: float, breite: float):
        gr, hoch = 10.5, 10.5 * PUNKT * ZEILE
        mengen = [self.breite(self.text(z.text), gr, True) for z in zutaten if not z.titel]
        spalte = min(max([*mengen, 10.0]), 25.0)
        nr, y = self._platz(seiten, 0, y, 30)
        y, erste = self._kopf(seiten[nr], "Zutaten", RAND, y), True
        for z in zutaten:
            seiten[nr].links_voll = True
            if z.titel:
                zeilen = self.umbruch(z.name, breite, gr, True)
                nr, y = self._platz(seiten, nr, y, len(zeilen) * hoch + 12)
                seiten[nr].links_voll = True
                y += 0 if erste or y == OBEN else 2.5
                for t in zeilen:
                    seiten[nr].stuecke.append(("text", RAND, y + 4, t, gr, True, TEXT, ""))
                    y += hoch
                y, erste = y + 1.2, True
                continue
            menge = self.umbruch(z.text, spalte, gr, True)
            name = self.umbruch(z.name, breite - spalte - 3.5, gr)
            hoehe = max(len(menge), len(name)) * hoch
            nr, y = self._platz(seiten, nr, y, hoehe + 2.4)
            seite = seiten[nr]
            seite.links_voll = True
            if not erste and y != OBEN:
                seite.stuecke.append(("linie", RAND, y, RAND + breite))
            for i, t in enumerate(menge):
                x = RAND + spalte - self.breite(t, gr, True)
                seite.stuecke.append(("text", x, y + 4.9 + i * hoch, t, gr, True, TEXT, ""))
            for i, t in enumerate(name):
                stelle = (RAND + spalte + 3.5, y + 4.9 + i * hoch)
                seite.stuecke.append(("text", *stelle, t, gr, False, TEXT, ""))
            y, erste = y + hoehe + 2.4, False

    def _schritte(self, seiten: list[_Seite], schritte: list[str], y: float) -> tuple[int, float]:
        gr, hoch, einzug = 10.5, 10.5 * PUNKT * 1.5, 8.0

        def spalte(nr: int) -> tuple[float, float]:
            """Neben den Zutaten schmal, auf Seiten ohne Zutaten über die ganze Breite."""
            if nr == 0 or seiten[nr].links_voll:
                return RECHTS_X, RECHTS
            return RAND, VOLL

        nr, y = self._platz(seiten, 0, y, 24)
        y = self._kopf(seiten[nr], "Zubereitung", spalte(nr)[0], y)
        zahl, erster = 0, True
        for s in schritte:
            titel = s.endswith(":") and len(s) < 80
            worte = self.worte(s[:-1] if titel else s)
            if not any(worte):
                continue
            nr, y = self._platz(seiten, nr, y, (4 if titel else 2) * hoch)
            if titel:
                y += 0 if erster or y == OBEN else 2.5
                while worte:
                    x, breite = spalte(nr)
                    t = self.zeile(worte, breite, 11, True)
                    seiten[nr].stuecke.append(("text", x, y + 4, t, 11, True, TEXT, ""))
                    y += hoch
                y, erster = y + 0.8, True
                continue
            zahl, erster, anfang = zahl + 1, False, True
            while worte:
                nr, y = self._platz(seiten, nr, y, hoch)
                x, breite = spalte(nr)
                if anfang:
                    seiten[nr].stuecke.append(("text", x, y + 4, str(zahl), gr, True, AKZENT, ""))
                    anfang = False
                t = self.zeile(worte, breite - einzug, gr)
                seiten[nr].stuecke.append(("text", x + einzug, y + 4, t, gr, False, TEXT, ""))
                y += hoch
            y += 2.2
        return nr, y

    def _quelle(self, seiten: list[_Seite], link: str, nr: int, y: float) -> None:
        gezeigt = re.sub(r"^https?://(?:www\.)?", "", link).rstrip("/")
        while not seiten[nr].stuecke or nr + 1 < len(seiten):  # unter das, was am weitesten reicht
            nr, y = nr + 1, UNTEN
        nr, y = self._platz(seiten, nr, y + 2, 14)
        neben = nr == 0 or seiten[nr].links_voll
        x, breite = (RECHTS_X, RECHTS) if neben else (RAND, VOLL)
        worte = self.worte(f"Quelle: {gezeigt}")
        while worte:
            t = self.zeile(worte, breite, 9)
            seiten[nr].stuecke.append(("text", x, y + 3.6, t, 9, False, LEISE, link))
            y += 4.6
            nr, y = self._platz(seiten, nr, y, 5) if worte else (nr, y)

    # --- Verzeichnis -------------------------------------------------------------------------

    def verzeichnis(self, titel: str, eintraege: list[tuple[str, str, int]]) -> list[_Seite]:
        """`eintraege`: Gruppe, Name, Seite im Rezeptteil ab 1. Das Ziel trägt `heft` nach."""
        seiten, nr, y = [_Seite()], 0, 34.0
        for z in self.umbruch(titel, VOLL, 32, True):
            y += 32 * PUNKT
            seiten[0].stuecke.append(("text", RAND, y, z, 32, True, TEXT, ""))
            y += 2.5
        anzahl = len(eintraege)
        text = "Ein Rezept" if anzahl == 1 else f"{anzahl} Rezepte"
        seiten[0].stuecke.append(("text", RAND, y + 6, text, 12, False, LEISE, ""))
        y += 18
        vorher = None
        mit_gruppen = len({g for g, _, _ in eintraege}) > 1
        for gruppe, name, seite in eintraege:
            if mit_gruppen and gruppe != vorher:
                nr, y = self._platz(seiten, nr, y + (0 if vorher is None else 4), 18)
                t = self.text(gruppe)
                seiten[nr].stuecke.append(("text", RAND, y + 4.6, t, 12, True, AKZENT, ""))
                y += 8.4
            vorher = gruppe
            zeilen = self.umbruch(name, VOLL - 18, 11) or ["Rezept"]
            nr, y = self._platz(seiten, nr, y, len(zeilen) * 5.4 + 2)
            for t in zeilen[:-1]:
                seiten[nr].stuecke.append(("text", RAND, y + 4.2, t, 11, False, TEXT, ""))
                y += 5.4
            seiten[nr].stuecke.append(("eintrag", RAND, y + 4.2, zeilen[-1], seite))
            y += 7.4
        return seiten

    # --- Zeichnen ----------------------------------------------------------------------------

    def zeichnen(self, seiten: list[_Seite], fuss: list[tuple[str, str]], versatz: int = 0) -> None:
        """`fuss`: je Seite Text links und rechts. `versatz`: Seiten vor dem Rezeptteil."""
        pdf = self.pdf
        for seite, (links, rechts) in zip(seiten, fuss, strict=True):
            self.frist()
            pdf.add_page()
            for art, *rest in seite.stuecke:
                if art == "text":
                    self._schreiben(*rest)
                elif art == "linie":
                    x, y, bis = rest
                    pdf.set_draw_color(*LINIE)
                    pdf.set_line_width(0.2)
                    pdf.line(x, y, bis, y)
                elif art == "bild":
                    x, y, w, h, bild = rest
                    pdf.image(io.BytesIO(bild), x=x, y=y, w=w, h=h)
                else:
                    x, y, name, ziel = rest
                    self.ziele.append((pdf.page, y, ziel + versatz))
                    self._schreiben(x, y, name, 11, False, TEXT, "")
                    nr = str(ziel + versatz)
                    ab = x + self.breite(name, 11) + 2
                    bis = BREIT - RAND - self.breite(nr, 11) - 2
                    punkt = self.breite(" .", 11)
                    punkte = " ." * max(0, int((bis - ab) / punkt))
                    self._schreiben(bis - len(punkte) / 2 * punkt, y, punkte, 11, False, LEISE, "")
                    self._schreiben(bis + 2, y, nr, 11, False, TEXT, "")
            if links:
                self._schreiben(RAND, 287, links, 8.5, False, LEISE, "")
            if rechts:
                x = BREIT - RAND - self.breite(rechts, 8.5)
                self._schreiben(x, 287, rechts, 8.5, False, LEISE, "")

    def _schreiben(self, x, y, text, gr, fett, farbe, link) -> None:
        self.pdf.set_font("Figtree", "B" if fett else "", gr)
        self.pdf.set_text_color(*farbe)
        self.pdf.text(x, y, text)
        if link:
            hoch = gr * PUNKT
            self.pdf.link(x, y - hoch, self.breite(text, gr, fett), hoch * 1.3, link)

    def fertig(self, titel: str) -> bytes:
        for seite, y, ziel in self.ziele:
            self.pdf.page = seite
            self.pdf.link(RAND, y - 4.6, VOLL, 6.6, self.pdf.add_link(page=ziel))
        self.pdf.page = len(self.pdf.pages)
        self.pdf.set_title(self.text(titel))
        self.pdf.set_lang("de-DE")
        self.pdf.set_producer("")
        return bytes(self.pdf.output())


# Ein Heft mit vielen Fotos rechnet ein paar Sekunden, mehr als zwei zugleich braucht niemand
_gleichzeitig = threading.BoundedSemaphore(2)


def _in_reihe(bauen):
    if not _gleichzeitig.acquire(timeout=FRIST_S):
        raise EingabeFehler("Gerade entstehen schon andere PDFs. Bitte gleich noch einmal.")
    try:
        return bauen()
    finally:
        _gleichzeitig.release()


def _kurz(satz: _Satz, text: str, breite: float, gr: float) -> str:
    text = satz.text(text)
    if satz.breite(text, gr) <= breite:
        return text
    while text and satz.breite(f"{text}…", gr) > breite:
        text = text[:-1]
    return f"{text.rstrip()}…"


def einzeln(b: Blatt) -> bytes:
    def bauen() -> bytes:
        satz = _Satz()
        seiten = satz.rezept(b)
        n, name = len(seiten), _kurz(satz, b.name, 130, 8.5)
        fuss = [(name, f"Seite {i} von {n}") if n > 1 else ("", "") for i in range(1, n + 1)]
        satz.zeichnen(seiten, fuss)
        return satz.fertig(b.name)

    return _in_reihe(bauen)


def heft(titel: str, blaetter: list[Blatt]) -> bytes:
    if not blaetter:
        raise EingabeFehler("Bitte mindestens ein Rezept auswählen.")
    if len(blaetter) > REZEPTE_MAX:
        raise EingabeFehler(f"Bitte höchstens {REZEPTE_MAX} Rezepte auf einmal auswählen.")

    def bauen() -> bytes:
        satz, eintraege, alle, fuss = _Satz(), [], [], []
        for b in blaetter:
            eintraege.append((b.gruppe, b.name, len(alle) + 1))
            seiten = satz.rezept(b)
            alle += seiten
            fuss += [_kurz(satz, b.name, 130, 8.5)] * len(seiten)
            if len(alle) > SEITEN_MAX:
                raise EingabeFehler(ZU_LANG)
        vorn = satz.verzeichnis(titel, eintraege)
        satz.zeichnen(vorn, [("", "")] * len(vorn), len(vorn))
        satz.zeichnen(alle, [(t, str(i)) for i, t in enumerate(fuss, len(vorn) + 1)])
        return satz.fertig(titel)

    return _in_reihe(bauen)


def dateiname(name: str) -> str:
    """„Apfel-/Birnenkuchen: Omas“ → „Apfel- Birnenkuchen Omas.pdf“."""
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', " ", unicodedata.normalize("NFC", name))
    text = "".join(z for z in text if z.isprintable())
    return f"{' '.join(text.split())[:80].strip(' .') or 'Rezept'}.pdf"
