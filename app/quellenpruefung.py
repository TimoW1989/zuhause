"""Jede vorgeschlagene Quelle selbst nachsehen, bevor sie jemand zu Gesicht bekommt.

Webseite: über `fremdseite` erreichbar, und der Titel passt. YouTube: Titel und Kanal kommen von
der offiziellen Auskunft oEmbed, den Inhalt sieht hier niemand an. Buch: im Katalog der Deutschen
Nationalbibliothek (DNB), über die ISBN oder über Titel und Autor. Was sich nicht bestätigen lässt,
fliegt raus.
"""

from __future__ import annotations

import html
import json
import re
from collections import Counter
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urlsplit, urlunsplit
from xml.etree import ElementTree

from app import rezeptseite
from app.dienste import fremdseite
from app.dienste.abruf import DienstFehler
from app.lernplan import ARTEN, SPRACHEN, kurz

JE_URHEBER = 3
GLEICHZEITIG = 3  # einer von vier Plätzen in `fremdseite` bleibt für alles andere frei
SEITE = "Seite erreichbar"
VIDEO = "Titel und Kanal bei YouTube bestätigt, Inhalt nicht angesehen"
FREMDES_VIDEO = "Seite erreichbar, Inhalt nicht angesehen"
BUCH_ISBN = "Bei der Deutschen Nationalbibliothek über die ISBN gefunden"
BUCH_TITEL = "Bei der Deutschen Nationalbibliothek über Titel und Autor gefunden"
_VIDEO = re.compile(r"[\w-]{11}", re.ASCII)
_FEHLT = re.compile(
    r"\b(404|not found|nicht gefunden|existiert nicht|nicht verfügbar|page unavailable)\b", re.I
)
_FUELLWOERTER = re.compile(
    r"der|die|das|den|dem|eine?[rsnm]?|und|oder|für|mit|vo[nm]|zu[mr]|auf|aus|bei|ist|wie|was"
    r"|the|and|for|with|from|how"
)


def adresse(roh) -> str:
    """Nur https, ohne Zugangsdaten und ohne Anhängsel der Werbung. Sonst leer."""
    if not isinstance(roh, str) or len(roh) > 500 or re.search(r"[\s\"'<>\\]", roh.strip()):
        return ""
    try:
        t = urlsplit(roh.strip())
        port = t.port
    except ValueError:
        return ""
    if t.scheme not in ("http", "https") or not t.hostname or "." not in t.hostname:
        return ""
    if t.username is not None or port not in (None, 80, 443):
        return ""
    frage = [(k, w) for k, w in parse_qsl(t.query, True) if not k.lower().startswith("utm_")]
    mit_werbung = "utm_" in t.query.lower()
    return urlunsplit(
        ("https", t.hostname, t.path or "/", urlencode(frage) if mit_werbung else t.query, "")
    )


def video_id(url: str) -> str:
    t = urlsplit(url)
    name = (t.hostname or "").removeprefix("www.").removeprefix("m.")
    pfad = [x for x in t.path.split("/") if x]
    if name == "youtu.be" and pfad:
        kennung = pfad[0]
    elif name in ("youtube.com", "youtube-nocookie.com") and pfad == ["watch"]:
        kennung = parse_qs(t.query).get("v", [""])[0]
    elif name in ("youtube.com", "youtube-nocookie.com") and len(pfad) > 1:
        kennung = pfad[1] if pfad[0] in ("shorts", "live", "embed", "v") else ""
    else:
        return ""
    return kennung if _VIDEO.fullmatch(kennung) else ""


def isbn(roh) -> str:
    """Als 13 Ziffern, leer bei falscher Prüfziffer."""
    if not isinstance(roh, str):
        return ""
    z = re.sub(r"[\s-]", "", roh).upper()
    if re.fullmatch(r"\d{9}[\dX]", z, re.ASCII):
        if sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(z)) % 11:
            return ""
        z = "978" + z[:9]
        z += str(-sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(z)) % 10)
    if not re.fullmatch(r"97[89]\d{10}", z, re.ASCII):
        return ""
    return "" if sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(z)) % 10 else z


_BILDCHEN = re.compile("[\U0001f000-\U0001faff\u2600-\u27bf\ufe0f\u200d]")


def _titel(roh, hoechstens: int = 160) -> str:
    """Titel aus fremder Hand, ohne Emojis."""
    return kurz(_BILDCHEN.sub("", roh), hoechstens) if isinstance(roh, str) else ""


def _woerter(text: str) -> set[str]:
    return {w for w in re.findall(r"\w{3,}", text.casefold()) if not _FUELLWOERTER.fullmatch(w)}


def _passt(gesagt: str, gefunden: str) -> bool:
    """Mindestens ein Drittel der Wörter kommt vor. Ohne Wörter lässt sich nichts vergleichen."""
    w = _woerter(gesagt)
    return not w or len(w & _woerter(gefunden)) * 3 >= len(w)


def _seitentitel(quelle: str) -> str:
    kopf = quelle[:300_000]
    m = re.search(r"<title\b[^>]{0,200}>([^<]{1,500})", kopf, re.I)
    return " ".join(html.unescape(m[1]).split()) if m else ""


# --- Je Art ------------------------------------------------------------------------------------


def _webseite(k: dict, transport) -> dict | None:
    url = adresse(k["url"])
    if not url:
        return None
    try:
        a = fremdseite.holen(url, transport, annehmen="text/html,application/xhtml+xml,*/*;q=0.5")
    except DienstFehler as e:
        if str(e) != fremdseite.ZU_GROSS:
            return None
        a = None  # da ist sie, nur eben groß
    ziel = adresse(a.adresse) if a else url
    if not ziel or (a and not a.adresse.startswith("https:")):
        return None
    # Vieles, was es nicht mehr gibt, landet ohne Fehler auf der Startseite
    if urlsplit(ziel).path in ("", "/") and urlsplit(url).path not in ("", "/"):
        return None
    titel = ""
    if a and "html" in a.art:
        quelle = rezeptseite.als_html(a.inhalt, a.art)
        titel = _seitentitel(quelle)
        if _FEHLT.search(titel):
            return None
        if not _passt(k["titel"], f"{titel} {rezeptseite.zerlegen(quelle).text[:20_000]}"):
            return None
    video = k["art"] == "video"
    return {
        "art": "video" if video else "web",
        "titel": _titel(titel) or k["titel"],
        "von": k["von"] or urlsplit(ziel).hostname.removeprefix("www."),
        "url": ziel,
        "befund": FREMDES_VIDEO if video else SEITE,
    }


def _video(kennung: str, transport) -> dict | None:
    url = f"https://www.youtube.com/watch?v={kennung}"
    frage = f"https://www.youtube.com/oembed?format=json&url={quote(url, safe='')}"
    try:
        a = fremdseite.holen(frage, transport, 100_000, "application/json")
        daten = json.loads(a.inhalt)
    except (DienstFehler, ValueError, RecursionError):
        return None
    if not isinstance(daten, dict):
        return None
    titel, kanal = _titel(daten.get("title")), _titel(daten.get("author_name"), 80)
    if not titel or not kanal:
        return None
    return {"art": "video", "titel": titel, "von": kanal, "url": url, "befund": VIDEO}


_DC = "{http://purl.org/dc/elements/1.1/}"


def _katalog(frage: str, transport) -> list[dict]:
    """Die ersten Treffer im Katalog der DNB."""
    url = (
        "https://services.dnb.de/sru/dnb?version=1.1&operation=searchRetrieve"
        f"&recordSchema=oai_dc&maximumRecords=5&query={quote(frage, safe='')}"
    )
    try:
        text = fremdseite.holen(url, transport, 500_000, "application/xml,text/xml").inhalt.decode()
        if "<!DOCTYPE" in text or "<!ENTITY" in text:
            return []
        wurzel = ElementTree.fromstring(text)  # noqa: S314 - ohne Entitäten, siehe oben
    except (DienstFehler, UnicodeError, ValueError, ElementTree.ParseError):
        return []
    aus = []
    for satz in wurzel.iter("{http://www.loc.gov/zing/srw/}recordData"):

        def werte(name: str, satz=satz) -> list[str]:
            return [" ".join(x.text.split()) for x in satz.iter(_DC + name) if x.text]

        nummern = [n for x in werte("identifier") if (n := isbn(x.split(" ")[0]))]
        jahr = re.search(r"\b(1[89]|20)\d\d\b", " ".join(werte("date")))
        titel = (werte("title") or [""])[0].split(" / ")[0]
        aus.append(
            {
                "titel": re.sub(r"^\[[^]]*\]\s*;\s*", "", titel).replace(" : ", ": "),
                "von": ", ".join(re.sub(r"\s*\[.*", "", x) for x in werte("creator")[:2]),
                "jahr": int(jahr[0]) if jahr else None,
                "isbn": nummern[0] if nummern else "",
                "idn": next(
                    (x for x in werte("identifier") if re.fullmatch(r"\d{8,10}[\dX]", x)), ""
                ),
            }
        )
    return aus


def _buch(k: dict, transport) -> dict | None:
    nummer, treffer, befund = isbn(k["isbn"]), [], BUCH_ISBN
    if nummer:
        treffer = _katalog(f"num={nummer}", transport)
    treffer = [b for b in treffer if _passt(k["titel"], b["titel"])]
    if not treffer and k["titel"] and k["von"]:
        befund = BUCH_TITEL
        titel = " ".join(re.findall(r"\w+", re.split(r"[:.(–]", k["titel"])[0])[:8])
        name = re.findall(r"\w+", re.split(r",|;| und ", k["von"])[0])
        if titel and name:
            nachname = name[0] if "," in k["von"] else name[-1]
            treffer = _katalog(f'tit="{titel}" and per="{nachname}"', transport)
            treffer = [b for b in treffer if _passt(k["titel"], b["titel"])]
    if not treffer:
        return None
    b = max(treffer, key=lambda b: b["jahr"] or 0)  # die neueste Auflage
    return {
        "art": "buch",
        "titel": _titel(b["titel"]) or k["titel"],
        "von": kurz(b["von"], 80) or k["von"],
        "url": f"https://d-nb.info/{b['idn']}" if b["idn"] else "",
        "isbn": b["isbn"] or (nummer if befund == BUCH_ISBN else ""),
        "jahr": b["jahr"],
        "befund": befund,
    }


# --- Alle --------------------------------------------------------------------------------------


def kandidat(**roh) -> dict:
    """Bereinigte Angaben aus fremder Hand."""
    jahr = str(roh.get("jahr") or "")
    niveau = str(roh.get("niveau") or "").strip().capitalize()
    return {
        "art": roh.get("art") if roh.get("art") in ARTEN else "web",
        "titel": _titel(roh.get("titel")),
        "von": kurz(roh.get("von"), 80),
        "url": roh.get("url") if isinstance(roh.get("url"), str) else "",
        "isbn": roh.get("isbn") if isinstance(roh.get("isbn"), str) else "",
        "jahr": int(jahr) if re.fullmatch(r"(19|20)\d\d", jahr, re.ASCII) else None,
        "sprache": roh.get("sprache") if roh.get("sprache") in SPRACHEN else "",
        "kosten": roh.get("kosten") if roh.get("kosten") in ("frei", "kauf") else "",
        "warum": kurz(roh.get("warum"), 300),
        "niveau": niveau if niveau in ("Einstieg", "Mitte", "Profi") else "",
    }


def pruefen(k: dict, transport, tag: date) -> dict | None:
    if (v := video_id(adresse(k["url"]))) and k["art"] != "buch":
        fund = _video(v, transport)
    elif k["art"] == "buch":
        fund = _buch(k, transport)
    else:
        fund = _webseite(k, transport)
    return k | fund | {"geprueft": tag.isoformat()} if fund else None


def _urheber(q: dict) -> set[str]:
    aus = {q["von"].casefold()} - {""}
    if q["art"] == "web":
        aus.add(urlsplit(q["url"]).hostname.removeprefix("www."))
    return aus


def alle(kandidaten: Iterable[dict], transport, tag: date, hoechstens: int = 24) -> list[dict]:
    """Bestätigtes in der Reihenfolge der Vorschläge, mit Kennungen q1, q2 …"""
    kandidaten = list(kandidaten)
    with ThreadPoolExecutor(GLEICHZEITIG) as faeden:
        funde = list(faeden.map(lambda k: pruefen(k, transport, tag), kandidaten))
    aus: list[dict] = []
    gesehen, je = set(), Counter()
    for q in funde:
        if q is None or len(aus) >= hoechstens:
            continue
        schluessel, urheber = q["url"] or q["isbn"] or q["titel"], _urheber(q)
        if schluessel in gesehen or any(je[u] >= JE_URHEBER for u in urheber):
            continue
        gesehen.add(schluessel)
        je.update(urheber)
        aus.append({"id": f"q{len(aus) + 1}"} | q)
    return aus


def auszug(url: str, transport, hoechstens: int = 6000) -> str:
    """Lesbarer Text einer Webseite, damit eine Lektion sich darauf stützen kann, sonst leer."""
    try:
        a = fremdseite.holen(url, transport)
    except DienstFehler:
        return ""
    if "html" not in a.art:
        return ""
    return rezeptseite.zerlegen(rezeptseite.als_html(a.inhalt, a.art)).text[:hoechstens]
