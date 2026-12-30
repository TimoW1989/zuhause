"""Foto des Tages aus Immich: eine Erinnerung an diesen Tag, sonst ein zufälliges Bild.

Der API-Schlüssel braucht nur die Rechte memory.read, asset.read und asset.view.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from datetime import date, datetime

from app.dienste.abruf import Abruf, DienstFehler
from app.einstellungen import Verbindung

NAME = "Immich"
_KENNUNG = re.compile(r"[0-9a-fA-F-]{36}")


@dataclass(frozen=True)
class Foto:
    tag: str
    kennung: str
    text: str


def _abruf(v: Verbindung, transport=None, zeit: float = 8.0) -> Abruf:
    return Abruf(NAME, v, {"x-api-key": v.schluessel}, transport, zeit)


def _brauchbar(bild: dict) -> bool:
    return (
        bild.get("type") == "IMAGE"
        and bild.get("visibility", "timeline") == "timeline"
        and not bild.get("isTrashed")
        and _KENNUNG.fullmatch(bild["id"]) is not None
    )


def _text(bild: dict, heute: date) -> str:
    aufnahme = datetime.fromisoformat(bild["localDateTime"].replace("Z", "+00:00")).date()
    jahre = heute.year - aufnahme.year
    if jahre > 0 and (aufnahme.month, aufnahme.day) == (heute.month, heute.day):
        return "Heute vor einem Jahr" if jahre == 1 else f"Heute vor {jahre} Jahren"
    return f"Aufgenommen am {aufnahme:%d.%m.%Y}"


def antwortet(v: Verbindung, heute: date, transport=None, zeit: float = 8.0) -> None:
    with _abruf(v, transport, zeit) as a:
        a.json("GET", "/api/memories", list, params={"for": heute.isoformat()})


def foto_des_tages(v: Verbindung, heute: date, transport=None) -> Foto:
    with _abruf(v, transport) as a:
        erinnerungen = a.json(
            "GET",
            "/api/memories",
            list,
            "memory.read",
            params={"for": heute.isoformat(), "type": "on_this_day"},
        )
        try:
            bilder = [b for e in erinnerungen for b in e["assets"] if _brauchbar(b)]
            if not bilder:
                zufall = {"size": 20, "type": "IMAGE", "visibility": "timeline"}
                gefunden = a.json("POST", "/api/search/random", list, "asset.read", json=zufall)
                bilder = [b for b in gefunden if _brauchbar(b)]
            if not bilder:
                raise DienstFehler("In Immich gibt es noch keine Fotos.")
            # Am selben Tag immer dasselbe Bild, egal in welcher Reihenfolge Immich antwortet
            bilder.sort(key=lambda b: b["id"])
            bild = random.Random(heute.toordinal()).choice(bilder)  # noqa: S311
            return Foto(heute.isoformat(), bild["id"], _text(bild, heute))
        except (TypeError, KeyError, ValueError, AttributeError):
            raise DienstFehler(f"{NAME} antwortet anders als erwartet.") from None


def bild(v: Verbindung, kennung: str, transport=None) -> tuple[bytes, str]:
    with _abruf(v, transport) as a:
        r = a.antwort(
            "GET", f"/api/assets/{kennung}/thumbnail", "asset.view", params={"size": "preview"}
        )
    art = r.headers.get("content-type", "").split(";")[0].strip().lower()
    if art not in ("image/jpeg", "image/webp", "image/png", "image/avif"):
        raise DienstFehler("Immich liefert kein Bild.")
    return r.content, art
