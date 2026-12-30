"""Dokumente aus Paperless-ngx: Listen, Vorschaubilder, Dateien, Suche und Hochladen.

Paperless bleibt der Ablageort. Es wird nur gelesen, Ausnahmen sind `hochladen` und das Schlagwort
eines Projekts, wenn es dafür eingeschaltet ist (app/unterlagen.py).
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from app.dienste.abruf import Abruf, DienstFehler
from app.einstellungen import Verbindung

NAME = "Paperless"
VERSION = 9  # `created` ist ab hier ein Datum; Paperless-ngx ab 2.16
BILDER = ("image/webp", "image/png", "image/jpeg")
LANGE_S = 6.0  # wo Paperless den ganzen Bestand durchsucht, sonst die Hälfte
# So lange bleibt ein Fehler stehen: genug für die Abfragen einer Seite, aber „Noch einmal
# versuchen“ soll wirklich fragen und nicht die alte Meldung zeigen
FEHLER_S = 3.0
_FELDER = "id,title,correspondent,created"


@dataclass(frozen=True)
class Dok:
    id: int
    titel: str
    absender: str
    datum: date
    text: str = ""


@dataclass(frozen=True)
class Seite:
    treffer: list[tuple[Dok, str]]  # mit Textstelle
    gesamt: int


def _abruf(v: Verbindung, transport=None, zeit: float = LANGE_S / 2) -> Abruf:
    kopf = {
        "Authorization": f"Token {v.schluessel}",
        "Accept": f"application/json; version={VERSION}",
    }
    return Abruf(NAME, v, kopf, transport, zeit)


def _liste(a: Abruf, **suche) -> dict:
    try:
        d = a.json("GET", "/api/documents/", dict, "Dokumente ansehen", params=suche)
    except DienstFehler as f:
        if f.status == 406:
            raise DienstFehler("Diese Version von Paperless passt nicht, nötig ist ab 2.16.") from f
        raise
    if not isinstance(d.get("results"), list) or not isinstance(d.get("count"), int):
        raise DienstFehler(f"Unter dieser Adresse antwortet nicht {NAME}.")
    return d


def pruefen(v: Verbindung, transport=None, zeit: float = 4.0) -> None:
    with _abruf(v, transport, zeit) as a:
        _liste(a, page_size=1, fields="id")


def kennungen(v: Verbindung, transport=None, **filter_) -> list[int]:
    """Alle passenden Dokumente, das zuletzt eingegangene zuerst."""
    suche = {**filter_, "ordering": "-added", "fields": "id"}
    with _abruf(v, transport, LANGE_S) as a:
        d = _liste(a, page_size=1, **suche)
        ids = d.get("all")
        if not isinstance(ids, list):  # steht nur in Version 9 dabei
            ids = [z.get("id") for z in _liste(a, page_size=100000, **suche)["results"]]
    return [i for i in ids if isinstance(i, int)]


def absender(v: Verbindung, transport=None) -> dict[int, str]:
    with _abruf(v, transport) as a:
        d = a.json(
            "GET",
            "/api/correspondents/",
            dict,
            "Korrespondenten ansehen",
            params={"page_size": 100000},
        )
    try:
        return {int(z["id"]): str(z["name"]) for z in d["results"]}
    except (TypeError, KeyError, ValueError):
        raise DienstFehler(f"{NAME} antwortet anders als erwartet.") from None


def _dok(z: dict, namen: dict[int, str]) -> Dok:
    try:
        return Dok(
            int(z["id"]),
            " ".join(str(z["title"]).split())[:300] or "Ohne Titel",
            namen.get(z.get("correspondent"), "")[:200],
            date.fromisoformat(str(z["created"])[:10]),
            str(z.get("content") or ""),
        )
    except (TypeError, KeyError, ValueError):
        raise DienstFehler(f"{NAME} antwortet anders als erwartet.") from None


def dokumente(
    v: Verbindung,
    ids: list[int],
    namen: dict[int, str] | Callable[[], dict[int, str]],
    transport=None,
    text=True,
    **filter_,
) -> list[Dok]:
    """In der Reihenfolge von `ids`; was es nicht mehr gibt, fehlt. `namen` darf noch unterwegs
    sein und wird erst nach der Antwort gebraucht."""
    if not ids:
        return []
    with _abruf(v, transport) as a:
        d = _liste(
            a,
            id__in=",".join(map(str, ids)),
            page_size=len(ids),
            fields=_FELDER + (",content" if text else ""),
            **filter_,
        )
    if callable(namen):
        namen = namen()
    da = {k.id: k for k in (_dok(z, namen) for z in d["results"])}
    return [da[i] for i in ids if i in da]


def _stelle(z: dict) -> str:
    treffer = z.get("__search_hit__")
    roh = treffer.get("highlights") if isinstance(treffer, dict) else ""
    text = html.unescape(re.sub(r"<[^>]{0,200}>", "", roh if isinstance(roh, str) else ""))
    return " ".join(text.split())[:240]


def suchen(v: Verbindung, text: str, seite: int, namen: dict[int, str], transport=None) -> Seite:
    with _abruf(v, transport, LANGE_S) as a:
        try:
            d = _liste(
                a, query=text, page=seite, page_size=20, truncate_content="true", fields=_FELDER
            )
        except DienstFehler as f:
            if f.status == 400:
                raise DienstFehler("Diese Suche versteht Paperless nicht.") from f
            if f.status == 404:  # Seite hinter dem Ende
                return Seite([], 0)
            raise
    return Seite([(_dok(z, namen), _stelle(z)) for z in d["results"]], d["count"])


def bild(v: Verbindung, nr: int, transport=None) -> tuple[bytes, str]:
    with _abruf(v, transport) as a:
        r = a.antwort("GET", f"/api/documents/{nr}/thumb/", "Dokumente ansehen")
    art = r.headers.get("content-type", "").split(";")[0].strip().lower()
    if art not in BILDER:
        raise DienstFehler(f"{NAME} liefert kein Bild.")
    return r.content, art


class KeineDatei(DienstFehler):
    """Paperless hat geantwortet, aber nicht mit einer Datei."""


def datei(v: Verbindung, nr: int, transport=None) -> tuple[bytes, str]:
    """Die archivierte Fassung, meist ein PDF, sonst das Original. Eine Webseite oder Daten statt
    der Datei, etwa von einem Vorschalter, sind keine."""
    with _abruf(v, transport, 30.0) as a:
        r = a.antwort("GET", f"/api/documents/{nr}/download/", "Dokumente ansehen")
    art = r.headers.get("content-type", "").split(";")[0].strip().lower()
    anfang = r.content[:1024].lstrip().lower()
    if not anfang or art in ("text/html", "application/xhtml+xml", "application/json"):
        raise KeineDatei(f"{NAME} liefert keine Datei.")
    if art == "application/pdf" and b"%pdf" not in anfang:
        raise KeineDatei(f"{NAME} liefert kein lesbares PDF.")
    return r.content, art


def hochladen(
    v: Verbindung, name: str, art: str, inhalt: bytes, titel: str = "", transport=None
) -> str:
    """Gibt die Kennung des Auftrags zurück, mit dem Paperless die Datei einliest."""
    with _abruf(v, transport, 60.0) as a:
        return a.json(
            "POST",
            "/api/documents/post_document/",
            str,
            "Dokumente hinzufügen",
            files={"document": (name, inhalt, art)},
            data={"title": titel} if titel else {},
        )


def auftrag(v: Verbindung, kennung: str, transport=None) -> tuple[str, int | None]:
    """Stand („laeuft“, „fertig“, „doppelt“ oder „fehler“) und Nummer des Dokuments."""
    with _abruf(v, transport) as a:
        d = a.antwort("GET", "/api/tasks/", "Aufgaben ansehen", params={"task_id": kennung}).json()
    liste = d.get("results") if isinstance(d, dict) else d
    if not isinstance(liste, list) or not liste or not isinstance(liste[0], dict):
        return "laeuft", None
    z = liste[0]
    stand, text = str(z.get("status", "")).upper(), str(z.get("result") or "")
    nr = str(z.get("related_document") or "")
    nummer = int(nr) if nr.isdecimal() else None
    if m := re.search(r"duplicate of .{0,300}?#(\d+)", text, re.DOTALL):
        return "doppelt", int(m[1])
    if stand == "SUCCESS":
        return "fertig", nummer
    return ("fehler" if stand in ("FAILURE", "REVOKED") else "laeuft"), nummer


# --- Schlagwort eines Projekts -----------------------------------------------------------------


def schlagwort(v: Verbindung, name: str, transport=None, anlegen: bool = True) -> int | None:
    """Nummer des Schlagworts. Fehlt es, entsteht es, und zwar ohne automatische Zuordnung:
    Sonst hinge Paperless es von selbst an fremde Dokumente."""
    pfad, was = "/api/tags/", "Schlagwörter ansehen und hinzufügen"
    with _abruf(v, transport) as a:
        d = a.json("GET", pfad, dict, was, params={"name__iexact": name, "page_size": 100})
        try:
            for z in d["results"]:
                if str(z["name"]).casefold() == name.casefold():
                    return int(z["id"])
            if not anlegen:
                return None
            neu = {"name": name, "matching_algorithm": 0}
            return int(a.json("POST", pfad, dict, was, json=neu)["id"])
        except (TypeError, KeyError, ValueError):
            raise DienstFehler(f"{NAME} antwortet anders als erwartet.") from None


def schlagworte(v: Verbindung, ids: list[int], transport=None) -> dict[int, set[int]]:
    """Was an den Dokumenten schon dransteht."""
    with _abruf(v, transport) as a:
        d = _liste(a, id__in=",".join(map(str, ids)), page_size=len(ids), fields="id,tags")
    try:
        return {int(z["id"]): {int(t) for t in z["tags"]} for z in d["results"]}
    except (TypeError, KeyError, ValueError):
        raise DienstFehler(f"{NAME} antwortet anders als erwartet.") from None


def schlagwort_setzen(
    v: Verbindung, ids: list[int], tag: int, weg: bool = False, transport=None
) -> None:
    """Ein einzelnes dazu oder weg, alles andere am Dokument bleibt, wie es ist."""
    auftrag_ = {"documents": ids, "method": "remove_tag" if weg else "add_tag"}
    auftrag_["parameters"] = {"tag": tag}
    with _abruf(v, transport, LANGE_S) as a:
        a.antwort("POST", "/api/documents/bulk_edit/", "Dokumente ändern", json=auftrag_)
