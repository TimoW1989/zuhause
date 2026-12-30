"""Text im Lernbereich: Eingaben prüfen und sicher als HTML anzeigen."""

from __future__ import annotations

import re

from markupsafe import Markup, escape

from app.einstellungen import EingabeFehler

_LISTE = re.compile(r"\s*(?:[-*•]|(\d+)[.)])\s+(.*)")
_FETT = re.compile(r"\*\*(\S(?:.*?\S)?)\*\*")


def _zeile(text: str) -> Markup:
    """Erst alles entschärfen, dann nur `code` und **fett** erlauben."""
    teile = re.split(r"`([^`]+)`", text)
    return Markup("").join(
        Markup("<code>{}</code>").format(t)
        if i % 2
        else Markup(_FETT.sub(r"<strong>\1</strong>", str(escape(t))))  # noqa: S704
        for i, t in enumerate(teile)
    )


def formatiert(text: str) -> Markup:
    """Absätze, Listen, Code und fett. Alles andere bleibt sichtbarer Text, auch HTML."""
    aus: list[Markup] = []
    absatz: list[str] = []
    liste: list[str] = []
    art = ""
    code: list[str] | None = None

    def abschliessen() -> None:
        if absatz:
            aus.append(Markup("<p>{}</p>").format(_zeile(" ".join(absatz))))
        if liste:
            punkte = Markup("").join(Markup("<li>{}</li>").format(_zeile(p)) for p in liste)
            huelle = Markup("<ol>{}</ol>") if art == "ol" else Markup("<ul>{}</ul>")
            aus.append(huelle.format(punkte))
        absatz.clear()
        liste.clear()

    def code_abschliessen() -> None:
        aus.append(Markup('<pre tabindex="0"><code>{}</code></pre>').format("\n".join(code)))

    for z in text.splitlines():
        if z.strip().startswith("```"):
            if code is None:
                abschliessen()
                code = []
            else:
                code_abschliessen()
                code = None
        elif code is not None:
            code.append(z)
        elif not z.strip():
            abschliessen()
        elif z.startswith("#") and (titel := z.lstrip("#").strip()):
            abschliessen()
            aus.append(Markup("<p><strong>{}</strong></p>").format(titel))
        elif m := _LISTE.fullmatch(z):
            neu = "ol" if m[1] else "ul"
            if absatz or neu != art:
                abschliessen()
            art = neu
            liste.append(m[2])
        elif liste:
            liste[-1] += " " + z.strip()
        else:
            absatz.append(z.strip())
    if code is not None:
        code_abschliessen()
    abschliessen()
    return Markup("\n").join(aus)


def eingabe(text: str, was: str, hoechstens: int, pflicht: bool = True, zeilen=False) -> str:
    text = text.replace("\r\n", "\n").strip() if zeilen else " ".join(text.split())
    text = text.replace("\x00", "")
    if pflicht and not text:
        raise EingabeFehler(f"{was}: Bitte ausfüllen.")
    if len(text) > hoechstens:
        raise EingabeFehler(f"{was}: Bitte höchstens {hoechstens} Zeichen.")
    return text
