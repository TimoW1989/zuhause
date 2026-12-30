"""Liniensymbole als SVG.."""

from __future__ import annotations

from markupsafe import Markup

_PFADE = {
    "haus": "M4 11l8-7 8 7v9h-5v-6H9v6H4z",
    "tabelle": "M4 5h16v14H4zM4 10h16M10 10v9",
    "regler": "M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4",
    "euro": "M18 6.5A7 7 0 1 0 18 17.5M4 10.5h9M4 13.5h9",
    "dokument": "M7 3h7l4 4v14H7zM14 3v4h4M10 12h5M10 16h5",
    "stern": "M12 3l2.6 5.8 6.4.7-4.8 4.2 1.4 6.3L12 16.8 6.4 20l1.4-6.3L3 9.5l6.4-.7z",
    "auto": "M4 16v-4l2-5h12l2 5v4zM4 12h16M7 16v2M17 16v2",
    "korb": "M4 8h16l-2 11H6zM9 8l3-5 3 5",
    "tonne": "M6 7h12l-1 13H7zM4 7h16M10 4h4",
    "kalender": "M4 6h16v14H4zM4 10h16M8 3v4M16 3v4",
    "foto": "M4 6h16v13H4zM4 16l5-5 4 4 3-3 4 4",
    "netz": "M3 9a13 13 0 0 1 18 0M6.5 13a8 8 0 0 1 11 0M12 18h.01",
    "puls": "M3 12h4l3-7 4 14 3-7h4",
    "plus": "M12 5v14M5 12h14",
    "mehr": "M5 12h.01M12 12h.01M19 12h.01",
    "lupe": "M11 4a7 7 0 1 0 0 14a7 7 0 0 0 0-14M16 16l5 5",
    "buch": "M12 6c-2-1.5-5-2-8-1.5v13c3-.5 6 0 8 1.5c2-1.5 5-2 8-1.5v-13c-3-.5-6 0-8 1.5zM12 6v13",
    "besen": "M14 3l-3 9M7 12h9l2 8H4zM9 16v4M13 16v4",
    "werkzeug": "M4 20l8-8M14 4a5 5 0 0 0-2.5 7.5l1 1A5 5 0 0 0 20 10l-3 1-3-3 1-3.5z",
    "glocke": "M6 16V11a6 6 0 0 1 12 0v5l2 2H4zM10 21h4",
    "schirm": "M12 3v2M3 13a9 9 0 0 1 18 0zM12 13v6a2 2 0 0 0 4 0",
    "haken": "M5 12l5 5 9-10",
    "topf": "M5 10h14v6a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3zM3 10h18M9 6h6",
    "tropfen": "M12 3c4 5 6 8 6 11a6 6 0 0 1-12 0c0-3 2-6 6-11z",
    "bett": "M3 7v12M3 15h18v4M11 15v-4h7a3 3 0 0 1 3 3v1M7 12h.01",
    "sofa": "M5 11V8a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v3M3 11h3v4h12v-4h3v7H3zM6 18v2M18 18v2",
    "tuer": "M6 21V4h12v17M4 21h16M14 12v1",
    "hemd": "M8 4L3 8l2 3 2-1v10h10V10l2 1 2-3-5-4a4 4 0 0 1-8 0z",
    "kiste": "M4 8l8-4 8 4v8l-8 4-8-4zM4 8l8 4 8-4M12 12v8",
    "blatt": "M5 19c0-9 5-14 14-14c0 9-5 14-14 14zM5 19l8-8",
    "sonne": "M12 8a4 4 0 1 0 0 8a4 4 0 0 0 0-8M12 2v2M12 20v2M2 12h2M20 12h2"
    "M5 5l1.5 1.5M17.5 17.5L19 19M5 19l1.5-1.5M17.5 6.5L19 5",
    "pfote": "M12 13c-2.5 0-4.5 2-4.5 4c0 1.5 1.5 2 2.5 2c.8 0 1.2-.4 2-.4s1.2.4 2 .4"
    "c1 0 2.5-.5 2.5-2c0-2-2-4-4.5-4zM7 9v1.5M10.5 6v1.5M13.5 6v1.5M17 9v1.5",
}


def symbol(name: str) -> Markup:
    return Markup(
        '<svg class="symbol" aria-hidden="true" viewBox="0 0 24 24"><path d="{}"/></svg>'
    ).format(_PFADE.get(name, _PFADE["stern"]))
