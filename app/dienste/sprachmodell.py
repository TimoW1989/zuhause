"""Sprachmodell über eine OpenAI-kompatible Schnittstelle, zum Beispiel OpenRouter oder Ollama.

Suchen und Seiten lesen kann nur OpenRouter: Dort laufen Werkzeuge auf dem Server des Anbieters,
Feld `tools`, siehe https://openrouter.ai/docs/guides/features/server-tools/web-search.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from urllib.parse import urlsplit

from app.dienste.abruf import Abruf, DienstFehler
from app.einstellungen import EingabeFehler, Verbindung

NAME = "Das Sprachmodell"
WARTEZEIT_S = 90.0
ANTWORT_MAX_TOKEN = 6000
FEHLER = {
    400: "Der Anbieter lehnt die Anfrage ab. Stimmt der Modellname?",
    402: "Das Guthaben beim Anbieter reicht nicht aus.",
    403: "Der Anbieter verweigert diese Anfrage.",
    404: "Unter dieser Adresse gibt es dieses Modell nicht.",
    429: "Der Anbieter nimmt gerade keine weiteren Anfragen an. Bitte später noch einmal.",
}
KEIN_ANBIETER = (
    "Der Anbieter lehnt ab: Unter dieser Adresse gibt es dieses Modell nicht, oder niemand bietet"
    " es ohne Speichern der Daten an."
)
WERKZEUGE_MAX = 30  # mehr erlaubt OpenRouter nicht
MODELLE_MAX = 3000  # so viele Einträge einer Modellliste werden gelesen
OPENROUTER = "https://openrouter.ai/api/v1"


@dataclass(frozen=True)
class Fundort:
    url: str
    titel: str


@dataclass(frozen=True)
class Antwort:
    text: str
    fundorte: tuple[Fundort, ...] = ()
    kosten: float | None = None  # Dollar, vom Anbieter genannt
    token: tuple[int, int] | None = None  # hinein, heraus
    suchen: int = 0
    abgeschnitten: bool = False


@dataclass(frozen=True)
class Preis:
    """Dollar je Token und je Suche."""

    ein: float
    aus: float
    suche: float | None
    stufen: tuple[tuple[int, float, float], ...] = ()  # ab so vielen Token hinein: ein, aus

    def satz(self, token: int) -> tuple[float, float]:
        """Lange Anfragen kosten bei manchen Modellen ein Mehrfaches, ab dem ersten Token."""
        erreicht = [s for s in self.stufen if token >= s[0]]
        return max(erreicht)[1:] if erreicht else (self.ein, self.aus)


@dataclass(frozen=True)
class Modell:
    """Ein Eintrag der Modellliste. `None` heißt: Der Anbieter sagt dazu nichts."""

    kennung: str
    name: str
    preis: Preis | None = None
    bilder: bool | None = None
    werkzeuge: bool | None = None
    ablauf: date | None = None
    erschienen: float = 0
    ziel: str = ""  # nur bei „immer das neueste“: worauf es gerade zeigt


def ist_openrouter(v: Verbindung) -> bool:
    name = (urlsplit(v.adresse).hostname or "").lower()
    return name == "openrouter.ai" or name.endswith(".openrouter.ai")


def modell_pruefen(roh: str) -> str:
    modell = roh.strip()
    if not modell:
        raise EingabeFehler("Bitte den Namen des Modells eingeben.")
    if len(modell) > 120 or not modell.isprintable() or " " in modell:
        raise EingabeFehler("Dieser Modellname kann nicht stimmen.")
    return modell


def suchwerkzeuge(suchen: int, seiten: int) -> dict:
    """Eine feste Suchmaschine statt `auto`: Nur so gelten die Grenzen bei jedem Modell."""
    return {
        "tools": [
            {
                "type": "openrouter:web_search",
                "parameters": {
                    "engine": "exa",
                    "max_uses": suchen,
                    "max_results": 5,
                    "max_characters": 1500,
                },
            },
            {
                "type": "openrouter:web_fetch",
                "parameters": {
                    "engine": "openrouter",
                    "max_uses": seiten,
                    "max_content_tokens": 5000,
                },
            },
        ],
        "max_tool_calls": min(suchen + seiten, WERKZEUGE_MAX),
    }


def _zahl(wert) -> float | None:
    """Preise stehen in der Modellliste als Text, Kosten als Zahl. Negatives heißt „je nachdem“."""
    if isinstance(wert, bool) or not isinstance(wert, (int, float, str)):
        return None
    try:
        z = float(wert)
    except ValueError:
        return None
    return z if math.isfinite(z) and z >= 0 else None


def _stufen(liste) -> tuple[tuple[int, float, float], ...]:
    out = []
    for s in liste[:10] if isinstance(liste, list) else ():
        if isinstance(s, dict):
            ab, ein, aus = (_zahl(s.get(k)) for k in ("min_prompt_tokens", "prompt", "completion"))
            if ab and ein is not None and aus is not None:
                out.append((int(ab), ein, aus))
    return tuple(out)


def _lesen(daten) -> Antwort:
    wahl = daten["choices"][0]
    nachricht = wahl["message"]
    text = nachricht["content"]
    fundorte = []
    anmerkungen = nachricht.get("annotations")
    for a in anmerkungen[:500] if isinstance(anmerkungen, list) else ():
        z = a.get("url_citation") if isinstance(a, dict) else None
        if isinstance(z, dict) and isinstance(z.get("url"), str):
            titel = z.get("title")
            fundorte.append(Fundort(z["url"], titel if isinstance(titel, str) else ""))
    u = daten.get("usage")
    u = u if isinstance(u, dict) else {}
    ein, aus = _zahl(u.get("prompt_tokens")), _zahl(u.get("completion_tokens"))
    werkzeuge = u.get("server_tool_use_details")
    suchen = _zahl(werkzeuge.get("web_search_requests")) if isinstance(werkzeuge, dict) else None
    return Antwort(
        text=text if isinstance(text, str) else "",
        fundorte=tuple(fundorte),
        kosten=_zahl(u.get("cost")),
        token=(int(ein), int(aus)) if ein is not None and aus is not None else None,
        suchen=int(suchen or 0),
        abgeschnitten=wahl.get("finish_reason") == "length",
    )


def anfragen(
    v: Verbindung,
    modell: str,
    nachrichten: list[dict],
    transport=None,
    zeit: float = WARTEZEIT_S,
    max_token: int = ANTWORT_MAX_TOKEN,
    als_json: bool = True,
    werkzeuge: dict | None = None,
) -> Antwort:
    """Eine Anfrage. Wiederholt wird nur, was der Anbieter ablehnt, ohne zu rechnen."""
    kopf = {"Authorization": f"Bearer {v.schluessel}"}
    grund = {"model": modell, "messages": nachrichten, **(werkzeuge or {})}
    zusatz: dict = {"max_tokens": max_token}
    if als_json:
        zusatz["response_format"] = {"type": "json_object"}
    # Am liebsten nur Anbieter, die nichts aufheben. Gibt es für das Modell keinen, dann
    # wenigstens keinen, der Daten sammelt. Darunter geht es nicht.
    sperren: list[dict] = [{}]
    if ist_openrouter(v):
        sperren = [{"zdr": True, "data_collection": "deny"}, {"data_collection": "deny"}]
    with Abruf(NAME, v, kopf, transport, zeit) as a:

        def senden(koerper: dict):
            for i, sperre in enumerate(sperren):
                try:
                    mit = {"provider": sperre} if sperre else {}
                    return a.antwort("POST", "/chat/completions", json=koerper | mit)
                except DienstFehler as e:
                    if e.status != 404 or i + 1 == len(sperren):
                        raise
            raise AssertionError

        try:
            try:
                r = senden(grund | zusatz)
            except DienstFehler as e:
                if e.status != 400 or werkzeuge:
                    raise
                # Manche Modelle kennen die Zusätze nicht und lehnen dann ab, ohne zu rechnen
                r = senden(grund)
        except DienstFehler as e:
            if type(e) is not DienstFehler:
                raise  # keine Antwort: Der Anbieter hat vielleicht trotzdem gerechnet
            text = KEIN_ANBIETER if e.status == 404 and len(sperren) > 1 else str(e)
            text = text if text == KEIN_ANBIETER else FEHLER.get(e.status, text)
            raise DienstFehler(text, e.status) from None
    try:
        return _lesen(r.json())
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
        raise DienstFehler("Unter dieser Adresse antwortet kein Sprachmodell.", 200) from None


def fragen(
    v: Verbindung, modell: str, nachrichten: list[dict], transport=None, zeit: float = WARTEZEIT_S
) -> str:
    return anfragen(v, modell, nachrichten, transport, zeit).text


def _kennung(wert) -> str:
    """Kennungen und Namen sind fremder Text. Was `modell_pruefen` ablehnt, fällt weg."""
    try:
        return modell_pruefen(wert) if isinstance(wert, str) else ""
    except EingabeFehler:
        return ""


def _name(wert, ersatz: str) -> str:
    """„Anthropic: Claude Haiku 5.5“ ohne den Anbieter, ohne Steuerzeichen, begrenzt."""
    if not isinstance(wert, str):
        return ersatz
    text = " ".join("".join(z if z.isprintable() else " " for z in wert[:300]).split())
    return text.rpartition(": ")[2][:60].strip() or ersatz


def _tag(wert) -> date | None:
    try:
        return date.fromisoformat(wert[:10]) if isinstance(wert, str) else None
    except ValueError:
        return None


def _kann(liste, was: str) -> bool | None:
    return was in liste if isinstance(liste, list) else None


def _modell(m: dict) -> Modell | None:
    kennung = _kennung(m.get("id"))
    if not kennung:
        return None
    p, bau, ziel = (
        x if isinstance(x, dict) else {}
        for x in (m.get("pricing"), m.get("architecture"), m.get("alias_target"))
    )
    ein, aus = _zahl(p.get("prompt")), _zahl(p.get("completion"))
    bekannt = ein is not None and aus is not None
    return Modell(
        kennung,
        _name(m.get("name"), kennung),
        Preis(ein, aus, _zahl(p.get("web_search")), _stufen(p.get("overrides")))
        if bekannt
        else None,
        bilder=_kann(bau.get("input_modalities"), "image"),
        werkzeuge=_kann(m.get("supported_parameters"), "tools"),
        ablauf=_tag(m.get("expiration_date")),
        erschienen=_zahl(m.get("created")) or 0,
        ziel=_kennung(ziel.get("slug")),
    )


def modelle(v: Verbindung, transport=None, zeit: float = 6.0) -> dict[str, Modell]:
    """Die Modelle des Anbieters, soweit er etwas über sie sagt. Kostet nichts.

    Ohne Schlüssel geht es bei OpenRouter auch: Die Liste ist dort öffentlich.
    """
    kopf = {"Authorization": f"Bearer {v.schluessel}"} if v.schluessel else {}
    try:
        with Abruf(NAME, v, kopf, transport, zeit) as a:
            daten = a.json("GET", "/models", dict)
    except RecursionError:
        raise DienstFehler("Unter dieser Adresse antwortet kein Sprachmodell.", 200) from None
    liste = daten.get("data")
    gelesen = (
        _modell(m)
        for m in (liste[:MODELLE_MAX] if isinstance(liste, list) else ())
        if isinstance(m, dict)
    )
    return {m.kennung: m for m in gelesen if m}


def pruefen(v: Verbindung, modell: str, transport=None) -> Antwort:
    """Eine Mini-Anfrage. Die Modellliste allein sagt nichts über Schlüssel und Guthaben."""
    frage = [{"role": "user", "content": 'Antworte nur mit {"ok": true}'}]
    return anfragen(v, modell, frage, transport, 30)
