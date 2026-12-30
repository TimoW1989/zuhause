"""Form eines Stufenplans. Was von einem Sprachmodell kommt, wird hier geprüft und begrenzt.

Bei Texten ist die Prüfung nachsichtig und kürzt: Die Antwort ist schon bezahlt. Fehlt der Kern
(Stufen mit Lektionen), ist sie unbrauchbar.
"""

from __future__ import annotations

import json
from pathlib import Path

STUFEN_MAX, LEKTIONEN_MAX, TEST_MAX = 6, 8, 8
NAME, SATZ, ABSATZ = 120, 400, 1200
VORWISSEN = {"neu": "Ich fange neu an", "grundlagen": "Grundlagen", "fortgeschritten": "Geübt"}
STUNDEN = (1, 2, 4, 6)
ARTEN = {"web": "Webseite", "video": "Video", "buch": "Buch"}
SPRACHEN = {"de": "Deutsch", "en": "Englisch"}


class Unbrauchbar(ValueError):
    pass


def antwort_json(text: str) -> dict:
    # Viele Modelle packen JSON trotzdem in einen Codeblock oder schreiben einen Satz davor
    try:
        daten = json.loads(text[text.find("{") : text.rfind("}") + 1])
    except (ValueError, RecursionError):
        raise Unbrauchbar from None
    if not isinstance(daten, dict):
        raise Unbrauchbar
    return daten


def kurz(wert, hoechstens: int, zeilen: bool = False) -> str:
    """Bereinigter Text, bei einer falschen Art leer. Zu langes endet am letzten ganzen Wort."""
    if not isinstance(wert, str):
        return ""
    wert = wert.replace("\x00", "").replace("\r\n", "\n")
    text = wert.strip() if zeilen else " ".join(wert.split())
    if len(text) <= hoechstens:
        return text
    return text[: hoechstens - 1].rsplit(None, 1)[0].rstrip(" ,;") + "…"


def ganz(wert, von: int, bis: int, sonst: int) -> int:
    if isinstance(wert, bool) or not isinstance(wert, (int, float)) or wert != wert:
        return sonst
    return int(min(max(wert, von), bis))


def liste(wert, hoechstens: int) -> list:
    return wert[:hoechstens] if isinstance(wert, list) else []


def _dicts(wert, hoechstens: int) -> list[dict]:
    return [x for x in liste(wert, hoechstens) if isinstance(x, dict)]


def _projekt(p) -> dict | None:
    if not isinstance(p, dict):
        return None
    punkte = [t for x in liste(p.get("fertig_wenn"), 8) if (t := kurz(x, SATZ))]
    neu = {"titel": kurz(p.get("titel"), NAME), "auftrag": kurz(p.get("auftrag"), ABSATZ)}
    return neu | {"fertig_wenn": punkte} if neu["titel"] and neu["auftrag"] else None


def _frage(f: dict) -> dict | None:
    antworten = [kurz(a, SATZ) for a in liste(f.get("antworten"), 5)]
    richtig = f.get("richtig")
    if isinstance(richtig, bool) or not isinstance(richtig, int):
        return None
    if len(antworten) < 2 or not all(antworten) or not 0 <= richtig < len(antworten):
        return None
    neu = {"frage": kurz(f.get("frage"), SATZ), "antworten": antworten, "richtig": richtig}
    neu |= {"warum": kurz(f.get("warum"), ABSATZ), "stufe": ganz(f.get("stufe"), 1, STUFEN_MAX, 1)}
    return neu if neu["frage"] else None


def lesen(daten: dict, quellen: set[str]) -> dict:
    """`quellen` sind die Kennungen, auf die sich der Plan berufen darf."""
    stufen = []
    for s in _dicts(daten.get("stufen"), STUFEN_MAX):
        lektionen = [
            {
                "titel": titel,
                "min": ganz(x.get("min"), 5, 90, 15),
                "kern": kurz(x.get("kern"), ABSATZ),
                "quellen": [
                    q
                    for q in dict.fromkeys(q for q in liste(x.get("quellen"), 6) if type(q) is str)
                    if q in quellen
                ],
            }
            for x in _dicts(s.get("lektionen"), LEKTIONEN_MAX)
            if (titel := kurz(x.get("titel"), NAME))
        ]
        if not lektionen:
            continue
        pruefung = [
            {"frage": frage, "antwort": antwort}
            for p in _dicts(s.get("pruefung"), 5)
            if (frage := kurz(p.get("frage"), SATZ)) and (antwort := kurz(p.get("antwort"), ABSATZ))
        ]
        stufen.append(
            {
                "nr": len(stufen) + 1,
                "name": kurz(s.get("name"), NAME) or f"Stufe {len(stufen) + 1}",
                "koennen": kurz(s.get("koennen"), SATZ),
                "wochen": ganz(s.get("wochen"), 0, 52, 0),
                "lektionen": lektionen,
                "projekt": _projekt(s.get("projekt")),
                "pruefung": pruefung,
            }
        )
    if not stufen:
        raise Unbrauchbar
    test = [n for f in _dicts(daten.get("test"), TEST_MAX) if (n := _frage(f))]
    for f in test:
        f["stufe"] = min(f["stufe"], len(stufen))
    return {"stufen": stufen, "test": sorted(test, key=lambda f: f["stufe"])}


def _plaene() -> dict[str, dict]:
    ordner = Path(__file__).parent / "lernplaene"
    plaene = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in ordner.glob("*.json")}
    return dict(sorted(plaene.items(), key=lambda x: x[1]["name"], reverse=True))


PLAENE = _plaene()
