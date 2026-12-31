"""Foto des Tages aus Immich: eine Erinnerung an diesen Tag, sonst ein zufälliges Bild.

Dazu die Bilder eines Albums für Astro. Der API-Schlüssel braucht nur die Rechte memory.read,
asset.read und asset.view, für das Album zusätzlich album.read.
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


@dataclass(frozen=True)
class AlbumBild:
    kennung: str
    datei: str
    aufgenommen: datetime  # Ortszeit der Kamera, ohne Zeitzone


def alben(v: Verbindung, transport=None) -> list[tuple[str, str]]:
    """Kennung und Name, nach Namen."""
    with _abruf(v, transport) as a:
        liste = a.json("GET", "/api/albums", list, "album.read")
    try:
        gut = [(x["id"], str(x["albumName"])) for x in liste if _KENNUNG.fullmatch(x["id"])]
    except (TypeError, KeyError):
        raise DienstFehler(f"{NAME} antwortet anders als erwartet.") from None
    return sorted(gut, key=lambda x: x[1].casefold())


def albumbilder(v: Verbindung, album: str, transport=None) -> list[AlbumBild]:
    """Das neueste zuerst, höchstens tausend."""
    frage = {"albumIds": [album], "size": 1000}
    with _abruf(v, transport) as a:
        daten = a.json("POST", "/api/search/metadata", dict, "asset.read", json=frage)
    try:
        bilder = [
            AlbumBild(
                b["id"],
                str(b["originalFileName"]),
                datetime.fromisoformat(b["localDateTime"].replace("Z", "+00:00")).replace(
                    tzinfo=None
                ),
            )
            for b in daten["assets"]["items"]
            if _brauchbar(b)
        ]
    except (TypeError, KeyError, ValueError, AttributeError):
        raise DienstFehler(f"{NAME} antwortet anders als erwartet.") from None
    return sorted(bilder, key=lambda b: b.aufgenommen, reverse=True)


def bild(
    v: Verbindung, kennung: str, transport=None, groesse: str = "preview"
) -> tuple[bytes, str]:
    with _abruf(v, transport) as a:
        r = a.antwort(
            "GET", f"/api/assets/{kennung}/thumbnail", "asset.view", params={"size": groesse}
        )
    art = r.headers.get("content-type", "").split(";")[0].strip().lower()
    if art not in ("image/jpeg", "image/webp", "image/png", "image/avif"):
        raise DienstFehler("Immich liefert kein Bild.")
    return r.content, art
