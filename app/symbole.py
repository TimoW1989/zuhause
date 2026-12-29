"""Liniensymbole als SVG. Dieselbe Datei liegt in der Nebenkosten-App."""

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
    "haken": "M5 12l5 5 9-10",
}


def symbol(name: str) -> Markup:
    return Markup(
        '<svg class="symbol" aria-hidden="true" viewBox="0 0 24 24"><path d="{}"/></svg>'
    ).format(_PFADE.get(name, _PFADE["stern"]))
