"""Beträge und Fristen im Text eines Dokuments, nach festen Mustern.

Alles hier sind Vorschläge mit der Textstelle, an der sie stehen. Was gilt, bestätigt ein Mensch.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta

TEXT_MAX = 200_000
HOECHSTENS = 3
UMFELD = 45

_ZAHL = r"(?<![\d.,])(?:\d{1,3}(?:\.\d{3}){1,2}|\d{1,7}),(?:\d{2}(?![\d%])|-{1,2})(?!\s?%)"
_BETRAG = re.compile(_ZAHL)
# Je weiter vorn, desto eher ist es der Betrag, um den es geht
_BETRAGSWORTE = tuple(
    re.compile(muster, re.IGNORECASE)
    for muster in (
        r"\b(?:rechnungsbetrag|zahlbetrag|zahlungsbetrag|zu zahlen(?:der betrag)?)\b",
        r"\b(?:gesamtbetrag|endbetrag|gesamtsumme|rechnungssumme|bruttobetrag|gesamtpreis)\b",
        r"\b(?:jahresbeitrag|gesamtbeitrag|spendenbetrag|zuwendung|betrag|summe|beitrag|brutto)\b",
    )
)
_MIT_EURO = re.compile(rf"(?:(?:€|\bEUR)\s?({_ZAHL}))|(?:({_ZAHL})\s?(?:€|EUR\b|Euro\b))")

_MONATE = {
    name: nr
    for nr, namen in enumerate(
        (
            ("januar", "jan"),
            ("februar", "feb"),
            ("märz", "mär", "mrz"),
            ("april", "apr"),
            ("mai",),
            ("juni", "jun"),
            ("juli", "jul"),
            ("august", "aug"),
            ("september", "sept", "sep"),
            ("oktober", "okt"),
            ("november", "nov"),
            ("dezember", "dez"),
        ),
        1,
    )
    for name in namen
}
_DATUM = (
    r"(?:\d{1,2}\.\s?\d{1,2}\.\s?(?:20\d{2}|\d{2})(?!\d)"
    rf"|\d{{1,2}}\.\s?(?:{'|'.join(_MONATE)})\b\.?\s?20\d{{2}}|20\d{{2}}-\d{{2}}-\d{{2}})"
)
_BIS = (
    r"(?:bis|zum|am|spätestens|:)\s?(?:spätestens\s)?(?:zum\s|am\s)?"
    rf"(?:[a-zäöü]{{2,10}},?\s)?(?:den\s)?(?P<datum>{_DATUM})"
)
ARTEN = {
    "widerspruch": "Widerspruch",
    "kuendigen": "Kündigen",
    "zahlen": "Zahlen",
    "antworten": "Antworten",
    "frist": "Frist",
}
_WORTE = {
    "widerspruch": r"\b(?:widerspruch|widersprechen|einspruch)\b",
    "kuendigen": r"\b(?:kündbar|kündigen|kündigung|gekündigt)\b",
    "zahlen": r"\b(?:zahlbar|zahlungsziel|zu zahlen|zahlen sie|zahlung|fällig|überweisen"
    r"|überweisung|begleichen|zu entrichten)\b",
    "antworten": r"\b(?:antworten|antwort|rückmeldung|zurücksenden|einreichen|einzureichen"
    r"|mitzuteilen|melden sie sich)\b",
    "frist": r"\b(?:frist|spätestens)\b",
}
_ZAHLWORTE = {
    "einem": 1,
    "eines": 1,
    "einer": 1,
    "zwei": 2,
    "drei": 3,
    "vier": 4,
    "sechs": 6,
    "acht": 8,
}
_DAUER = (
    rf"(?P<zahl>\d{{1,2}}|{'|'.join(_ZAHLWORTE)})\s(?P<einheit>tag|woche|monat)(?:en|es|e|s|n)?\b"
)
_INNERHALB = rf"\b(?:innerhalb|binnen)\s(?:von\s|der nächsten\s)?{_DAUER}"


def _muster(art: str, wort: str) -> tuple[re.Pattern, ...]:
    liste = [rf"{wort}.{{0,60}}?\b{_BIS}", rf"\b{_BIS}.{{0,50}}?{wort}"]
    # „Kündigungsfrist drei Monate“ sagt nicht, bis wann
    if art in ("widerspruch", "zahlen", "antworten"):
        liste += [rf"{wort}.{{0,60}}?{_INNERHALB}", rf"{_INNERHALB}.{{0,60}}?{wort}"]
    if art == "zahlen":
        liste.append(rf"\b(?:zahlbar|zahlungsziel)\b.{{0,15}}?{_DAUER}")
    return tuple(re.compile(m, re.IGNORECASE) for m in liste)


_FRISTEN = {art: _muster(art, wort) for art, wort in _WORTE.items()}


@dataclass(frozen=True)
class Stelle:
    vor: str
    treffer: str
    nach: str


@dataclass(frozen=True)
class Betrag:
    cent: int
    stelle: Stelle


@dataclass(frozen=True)
class Frist:
    tag: date
    art: str
    stelle: Stelle
    gerechnet: bool = False  # aus „innerhalb von …“ ab dem Datum des Dokuments

    @property
    def wert(self) -> str:
        return f"{self.tag.isoformat()}|{self.art}"


def _glatt(text: str) -> str:
    return " ".join(text[:TEXT_MAX].split())


def _stelle(text: str, von: int, bis: int) -> Stelle:
    a, e = max(0, von - UMFELD), min(len(text), bis + UMFELD)
    vor, nach = text[a:von], text[bis:e]
    if a and " " in vor:
        vor = "… " + vor.split(" ", 1)[1]
    if e < len(text) and " " in nach:
        nach = nach.rsplit(" ", 1)[0] + " …"
    return Stelle(vor, text[von:bis], nach)


def _cent(roh: str) -> int:
    ganze, _, rest = roh.replace(".", "").partition(",")
    return int(ganze) * 100 + (int(rest) if rest.isdecimal() else 0)


def betraege(text: str) -> list[Betrag]:
    text = _glatt(text)
    funde: dict[int, Betrag] = {}

    def merken(von: int, bis: int) -> None:
        if wert := _cent(text[von:bis]):
            funde.setdefault(wert, Betrag(wert, _stelle(text, von, bis)))

    for wort in _BETRAGSWORTE:
        for w in wort.finditer(text):
            if m := _BETRAG.search(text, w.end(), w.end() + 70):
                merken(*m.span())
    if not funde:  # kein Stichwort: die größten Beträge mit Eurozeichen
        alle = [m.span(1) if m[1] else m.span(2) for m in _MIT_EURO.finditer(text)]
        for von, bis in sorted(alle, key=lambda s: -_cent(text[s[0] : s[1]]))[:HOECHSTENS]:
            merken(von, bis)
    return list(funde.values())[:HOECHSTENS]


# „Im Betrag sind 700,00 € Arbeitskosten“ oder „Lohnanteil: 700,00 €“
_LOHNWORT = (
    r"(?:arbeitskosten|lohnkosten|lohnanteil|arbeitslohn|lohn- und fahrtkosten"
    r"|arbeits- und fahrtkosten)"
)
_LOHN = (
    re.compile(rf"({_ZAHL})\s?(?:€|EUR\b|Euro\b)\s(?:an\s|für\s)?{_LOHNWORT}\b", re.IGNORECASE),
    re.compile(
        rf"\b{_LOHNWORT}\b(?:[^\d€;.]|\b(?:inkl|incl|MwSt|USt)\.){{0,50}}?({_ZAHL})", re.IGNORECASE
    ),
)


def lohn(text: str) -> Betrag | None:
    """Der Lohnanteil für die Steuer, nur wenn genau einer dasteht und er nicht netto ist."""
    text = _glatt(text)
    for muster in _LOHN:
        funde = {_cent(m[1]): _stelle(text, *m.span()) for m in muster.finditer(text)}
        if funde:
            (cent, stelle), *weitere = funde.items()
            if weitere or not cent or re.search(r"\bnetto\b", "".join(vars(stelle).values()), re.I):
                return None
            return Betrag(cent, stelle)
    return None


_RHYTHMEN = {
    "jahr": r"\b(?:jahres(?:beitrag|prämie|gebühr|rechnung)|jährlich\w*|pro jahr|im jahr)\b",
    "halbjahr": r"\b(?:halbjahres(?:beitrag|prämie)|halbjährlich\w*)\b",
    "quartal": r"\b(?:quartals(?:beitrag|prämie)|vierteljährlich\w*|pro quartal)\b",
    "monatlich": r"\b(?:monats(?:beitrag|prämie|gebühr|rate)|monatlich\w*|pro monat|im monat)\b",
}


def rhythmus(text: str) -> str:
    """Wie oft gezahlt wird, wenn der Text nur eines davon nennt."""
    text = _glatt(text)
    funde = [k for k, m in _RHYTHMEN.items() if re.search(m, text, re.IGNORECASE)]
    return funde[0] if len(funde) == 1 else ""


def datum(roh: str) -> date | None:
    roh = roh.lower()
    try:
        if "-" in roh:
            return date.fromisoformat(roh)
        tag, monat, *jahr = re.findall(r"\d+|[a-zäöü]+", roh)
        nr = int(monat) if monat.isdecimal() else _MONATE[monat]
        j = int(jahr[0])
        return date(j + 2000 if j < 100 else j, nr, int(tag))
    except (ValueError, KeyError, IndexError):
        return None


def spaeter(ab: date, zahl: int, einheit: str) -> date:
    if einheit != "monat":
        return ab + timedelta(days=zahl * (7 if einheit == "woche" else 1))
    jahr, monat = divmod(ab.year * 12 + ab.month - 1 + zahl, 12)
    return date(jahr, monat + 1, min(ab.day, calendar.monthrange(jahr, monat + 1)[1]))


def fristen(text: str, vom: date) -> list[Frist]:
    """`vom` ist das Datum des Dokuments: Was davor liegt, ist keine Frist."""
    text = _glatt(text)
    funde: dict[date, Frist] = {}
    for art, muster in _FRISTEN.items():
        for m in (t for p in muster for t in p.finditer(text)):
            g = m.groupdict()
            if g.get("datum"):
                tag, von, bis = datum(g["datum"]), *m.span("datum")
            else:
                zahl = g["zahl"].lower()
                anzahl = _ZAHLWORTE.get(zahl) or int(zahl)
                tag, von, bis = spaeter(vom, anzahl, g["einheit"].lower()), *m.span()
            # Weiter als zehn Jahre voraus ist verlesen
            if tag and vom < tag < spaeter(vom, 120, "monat"):
                funde.setdefault(tag, Frist(tag, art, _stelle(text, von, bis), not g.get("datum")))
    return sorted(funde.values(), key=lambda f: f.tag)[:HOECHSTENS]
