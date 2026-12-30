"""Zwei Personen bearbeiten dasselbe: Beim Speichern zählt nur, was in diesem Formular neu ist.

Das Formular trägt versteckt mit, was beim Öffnen darin stand. Unverändertes bekommt den Wert, der
jetzt gespeichert ist. Haben beide dasselbe Feld geändert, wird nichts gespeichert: Die Meldung
nennt den anderen Wert, die Eingaben bleiben stehen, und noch einmal Speichern übernimmt sie.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Collection, Mapping

from app.einstellungen import EingabeFehler
from app.geld import cent, euro

FELD = "ausgangswerte"
Feld = str | tuple[str, Callable[[str], str]]  # Name im Formular, dazu wie der Wert zu lesen ist


def geld(wert: str) -> str:
    return euro(zahl) if (zahl := cent(wert)) is not None else wert


def aus(wahl) -> Callable[[str], str]:
    """Für Auswahlfelder: der Text statt der Kennung."""
    texte = {str(k): t for k, t in dict(wahl).items()}
    return lambda wert: texte.get(wert, wert)


def ja_nein(wert: str) -> str:
    return "ja" if wert else "nein"


def _text(wert) -> str:
    if isinstance(wert, bool):
        return "1" if wert else ""
    return "" if wert is None else str(wert).replace("\r\n", "\n").strip()


def _marke(text: str) -> str:
    """Zum Vergleichen reicht von langen Texten ein Kürzel, Formularfelder sind begrenzt."""
    if len(text) <= 20:
        return text
    return "#" + hashlib.sha256(text.encode()).hexdigest()[:16]


def mitgeben(werte: Mapping, felder: Collection[str]) -> dict:
    """`werte` für ein frisch geöffnetes Formular, mit dem Ausgangsstand dieser Felder."""
    stand = {k: _marke(_text(werte[k])) for k in felder if k in werte}
    return {**werte, FELD: json.dumps(stand, ensure_ascii=False)}


def _ausgang(roh: str) -> dict[str, str]:
    try:
        werte = json.loads(roh or "{}")
    except ValueError:
        return {}
    if not isinstance(werte, dict):
        return {}
    return {k: w for k, w in werte.items() if isinstance(w, str)}


def _lesbar(wert: str) -> str:
    if m := re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", wert):
        return f"{m[3]}.{m[2]}.{m[1]}"
    return wert


def abgleichen(
    w: dict[str, str], jetzt: Mapping, felder: Mapping[str, Feld], haken: Collection[str] = ()
) -> None:
    """Ändert `w`. `jetzt` ist, was das Formular zeigen würde, wenn man es jetzt öffnete. Gehört
    in dieselbe Transaktion wie das Speichern.

    `haken`: Felder, die der Browser weglässt, wenn sie nicht angekreuzt sind. Andere Felder, die
    fehlen, hat das Formular nicht gezeigt.
    """
    vorher, beide = _ausgang(w.get(FELD, "")), []
    for k, feld in felder.items():
        if k not in vorher or k not in jetzt or (k not in w and k not in haken):
            continue
        da = _text(jetzt[k])
        if _marke(_text(w.get(k))) == vorher[k]:
            w[k] = da
        elif _marke(da) != vorher[k] and da != _text(w.get(k)):
            name, lesen = (feld, _lesbar) if isinstance(feld, str) else feld
            beide.append(f"{name}: jetzt „{lesen(da)}“" if da else f"{name}: jetzt leer")
    if vorher:  # wer die Meldung gesehen hat, darf überschreiben
        w[FELD] = mitgeben(jetzt, vorher)[FELD]
    if beide:
        raise EingabeFehler(
            f"Das hat inzwischen jemand anders geändert. {'; '.join(beide)}. Deine Eingaben stehen"
            " noch hier und sind nicht gespeichert. Noch einmal speichern übernimmt sie."
        )
