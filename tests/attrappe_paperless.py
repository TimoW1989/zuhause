"""Nachgebautes Paperless mit erfundener Post."""

from __future__ import annotations

import json
import re
import struct
import zlib
from datetime import date, timedelta

import httpx

PAPERLESS = "http://paperless.example:8000"
AUFTRAG = "99999999-8888-4777-8666-555555555555"
PDF = b"%PDF-1.4\n% nur ein Beispiel\n%%EOF\n"
ABSENDER = {1: "Stadtwerke Beispiel", 2: "Musterschutz Versicherung", 3: "Malerei Farbenfroh"}


def _brief() -> bytes:
    """PNG, das von Weitem wie ein Brief aussieht."""
    breite, hoehe = 90, 126
    zeilen = b""
    for y in range(hoehe):
        text = y > 34 and y % 6 < 2 and y < 104
        ende = 40 if y % 30 > 23 else 78
        zeilen += b"\0" + bytes(
            170 if (text and 12 <= x < ende) or (10 <= y < 16 and 50 <= x < 78) else 252
            for x in range(breite)
        )

    def teil(art: bytes, inhalt: bytes) -> bytes:
        pruefsumme = struct.pack(">I", zlib.crc32(art + inhalt))
        return struct.pack(">I", len(inhalt)) + art + inhalt + pruefsumme

    kopf = struct.pack(">IIBBBBB", breite, hoehe, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + teil(b"IHDR", kopf)
        + teil(b"IDAT", zlib.compress(zeilen))
        + teil(b"IEND", b"")
    )


BRIEF = _brief()


class Paperless:
    def __init__(self, heute: date, token: str):
        self.token = token
        self.mit_all = True  # wie in Version 9 der Schnittstelle
        self.auftrag: dict = {"status": "SUCCESS", "result": "Success", "related_document": "7"}
        self.hochgeladen: list[bytes] = []
        self.tags = {1: "Steuer"}
        self.tag_regeln: list[dict] = []  # wie angelegt
        self.tags_erlaubt = True
        in_tagen = lambda n: f"{heute + timedelta(days=n):%d.%m.%Y}"  # noqa: E731
        self.dokumente = [
            self._dok(1, "Abschlag Strom", 1, heute, f"Rechnungsbetrag: 84,50 EUR, zahlbar bis "
                      f"zum {in_tagen(9)} ohne Abzug."),
            self._dok(2, "Beitragsrechnung Hausrat", 2, heute, "Der Jahresbeitrag von 126,40 € "
                      "wird abgebucht. Vielen Dank für Ihr Vertrauen."),
            self._dok(3, "Rechnung Treppenhaus streichen", 3, heute, "Gesamtbetrag 1.234,56 €. "
                      "Zahlbar innerhalb von 14 Tagen. Im Betrag sind 700,00 € Arbeitskosten."),
            self._dok(4, "Einladung zum Sommerfest", None, heute, "Wir freuen uns auf euch."),
            self._dok(5, "Versicherungsschein Hausrat", 2, heute - timedelta(days=400), ""),
            self._dok(6, "Jahresabrechnung Strom", 1, heute - timedelta(days=380), ""),
        ]  # fmt: skip

    @staticmethod
    def _dok(nr, titel, absender, datum, text) -> dict:
        return {
            "id": nr,
            "title": titel,
            "correspondent": absender,
            "created": datum.isoformat(),
            "added": f"{datum}T06:00:00+01:00",
            "content": text,
            "tags": [1] if nr == 3 else [],
        }

    def antwort(self, r: httpx.Request) -> httpx.Response:
        if r.headers.get("authorization") != f"Token {self.token}":
            return httpx.Response(401)
        if "version=9" not in r.headers.get("accept", ""):
            return httpx.Response(406)
        pfad, p = r.url.path, dict(r.url.params)
        if pfad == "/api/correspondents/":
            zeilen = [{"id": k, "name": n} for k, n in ABSENDER.items()]
            return httpx.Response(200, json={"count": len(zeilen), "results": zeilen})
        if pfad == "/api/tasks/":
            return httpx.Response(200, json=[{"task_id": p["task_id"], **self.auftrag}])
        if pfad == "/api/documents/post_document/":
            self.hochgeladen.append(r.content)
            return httpx.Response(200, json=AUFTRAG)
        if m := re.fullmatch(r"/api/documents/(\d+)/(thumb|download)/", pfad):
            if int(m[1]) not in [d["id"] for d in self.dokumente]:
                return httpx.Response(404)
            inhalt, art = (BRIEF, "image/png") if m[2] == "thumb" else (PDF, "application/pdf")
            return httpx.Response(200, content=inhalt, headers={"content-type": art})
        if pfad == "/api/documents/":
            return self._liste(p)
        if pfad in ("/api/tags/", "/api/documents/bulk_edit/") and not self.tags_erlaubt:
            return httpx.Response(403)
        if pfad == "/api/tags/":
            return self._tags(r, p)
        if pfad == "/api/documents/bulk_edit/":
            d = json.loads(r.content)
            for dok in self.dokumente:
                if dok["id"] in d["documents"]:
                    tag = d["parameters"]["tag"]
                    ohne = [t for t in dok["tags"] if t != tag]
                    dok["tags"] = [*ohne, tag] if d["method"] == "add_tag" else ohne
            return httpx.Response(200, json={"result": "OK"})
        return httpx.Response(404)

    def _tags(self, r: httpx.Request, p: dict) -> httpx.Response:
        if r.method == "POST":
            neu = json.loads(r.content)
            self.tag_regeln.append(neu)
            nr = max(self.tags) + 1
            self.tags[nr] = neu["name"]
            return httpx.Response(201, json={"id": nr, "name": neu["name"]})
        name = p["name__iexact"].lower()
        zeilen = [{"id": k, "name": n} for k, n in self.tags.items() if n.lower() == name]
        return httpx.Response(200, json={"count": len(zeilen), "results": zeilen})

    def _liste(self, p: dict) -> httpx.Response:
        def passt(d: dict) -> bool:
            name = ABSENDER.get(d["correspondent"], "")
            return (
                d["added"][:10] >= p.get("added__date__gte", "")
                and ("id__in" not in p or str(d["id"]) in p["id__in"].split(","))
                and p.get("correspondent__name__icontains", "").lower() in name.lower()
                and p.get("title__icontains", "").lower() in d["title"].lower()
                and p.get("content__icontains", "").lower() in d["content"].lower()
                and p.get("query", "").lower() in f"{d['title']} {d['content']}".lower()
            )

        treffer = sorted(filter(passt, self.dokumente), key=lambda d: d["added"], reverse=True)
        je, seite = int(p.get("page_size", 25)), int(p.get("page", 1))
        felder = p["fields"].split(",")
        teil = [
            {k: w for k, w in d.items() if k in felder}
            | {"__search_hit__": {"highlights": f"<span>{d['title']}</span> &amp; mehr"}}
            for d in treffer[(seite - 1) * je : seite * je]
        ]
        antwort = {"count": len(treffer), "next": None, "previous": None, "results": teil}
        if self.mit_all:
            antwort["all"] = [d["id"] for d in treffer]
        return httpx.Response(200, content=json.dumps(antwort))
