"""Kennzahlen und offene Punkte aus der Nebenkosten-App."""

from __future__ import annotations

from dataclasses import dataclass

from app import verbund
from app.dienste.abruf import Abruf, DienstFehler
from app.einstellungen import Verbindung

NAME = "Nebenkosten"


@dataclass(frozen=True)
class Punkt:
    titel: str
    text: str
    ziel: str


@dataclass(frozen=True)
class Stand:
    wert: str
    text: str
    punkte: tuple[Punkt, ...]


def _abruf(v: Verbindung, zweck: str, inhalt: dict | None = None, transport=None) -> Abruf:
    try:
        ausweis = verbund.ausstellen(v.schluessel, zweck, inhalt)
    except ValueError:
        raise DienstFehler("Der gemeinsame Schlüssel ist zu kurz.") from None
    return Abruf(NAME, v, {"Authorization": f"Bearer {ausweis}"}, transport)


def sperren(v: Verbindung, name: str, entfernen: bool, transport=None) -> None:
    """Meldet eine Person drüben überall ab, auf Wunsch endet auch ihr Zugang."""
    with _abruf(v, "sperren", {"name": name, "entfernen": entfernen}, transport) as a:
        a.antwort("POST", "/verbund/sperren")


def stand(v: Verbindung, transport=None) -> Stand:
    with _abruf(v, "stand", transport=transport) as a:
        d = a.json("GET", "/verbund/stand", dict)
    try:
        punkte = tuple(Punkt(p["titel"], p["text"], p["ziel"]) for p in d["punkte"])
        return Stand(str(d["wert"]), str(d["text"]), punkte)
    except (TypeError, KeyError):
        raise DienstFehler("Die Nebenkosten-App antwortet anders als erwartet.") from None
