"""Energie auf einen Blick: aus Messwerten ein Satz und vier Zahlen."""

from __future__ import annotations

RUHE = 0.05  # kW, darunter gilt etwas als aus


def _an(m: dict[str, float | None], name: str) -> bool:
    return (m.get(name) or 0) >= RUHE


def satz(m: dict[str, float | None]) -> str:
    sonne, bezug, laden, entladen = (_an(m, n) for n in ("sonne", "bezug", "laden", "entladen"))
    if sonne and not bezug:
        if entladen:
            return "Sonne und Akku versorgen das Haus."
        if laden:
            return "Die Sonne versorgt das Haus und lädt den Akku."
        if _an(m, "einspeisung"):
            return "Die Sonne versorgt das Haus, der Rest geht ins Netz."
        return "Die Sonne versorgt das Haus."
    if entladen:
        if sonne:
            return "Sonne, Akku und Netz versorgen das Haus."
        return "Akku und Netz versorgen das Haus." if bezug else "Der Akku versorgt das Haus."
    if sonne:
        return "Die Sonne hilft mit, der Rest kommt aus dem Netz."
    if bezug:
        akku = m.get("akku")
        leer = akku is not None and akku <= 5
        return ("Der Akku ist leer, der" if leer else "Der") + " Strom kommt aus dem Netz."
    return "Gerade fließt kaum Strom."


def zahl(kw: float | None) -> str:
    if kw is None:
        return "–"
    return f"{0.0 if abs(kw) < RUHE else kw:.1f}".replace(".", ",") + "\u00a0kW"


def kacheln(m: dict[str, float | None]) -> list[tuple[str, str]]:
    """Name und Wert. Akku und Netz haben zwei Richtungen, es zählt die stärkere."""
    out = [("Sonne", zahl(m["sonne"]))] if "sonne" in m else []
    if "haus" in m:
        out.append(("Haus", zahl(m["haus"])))
    for namen, ruhe in (
        ((("laden", "Akku lädt"), ("entladen", "Akku entlädt")), "Akku"),
        ((("bezug", "Aus dem Netz"), ("einspeisung", "Ins Netz")), "Netz"),
    ):
        da = [(k, t) for k, t in namen if k in m]
        if da:
            k, t = max(da, key=lambda x: m[x[0]] or 0)
            out.append((t if _an(m, k) else ruhe, zahl(m[k])))
    return out
