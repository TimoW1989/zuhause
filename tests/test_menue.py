"""Menü: Auf kleinen Bildschirmen passen nur fünf Punkte, der Rest steht unter „Mehr“."""

from types import SimpleNamespace

from app.web import MENUE_KLEIN, menue


def _bausteine(n):
    return [
        SimpleNamespace(kennung=f"b{i}", name=f"B{i}", basis=f"/b{i}", symbol="haus")
        for i in range(n)
    ]


def _menue(n):
    return menue([f"b{i}" for i in range(n)], _bausteine(n))


def test_wenige_punkte_stehen_alle_im_menue():
    m = _menue(3)
    assert len(m) == MENUE_KLEIN and not any(p["klasse"] for p in m)


def test_viele_punkte_brauchen_mehr():
    m = _menue(6)
    klein = [p["name"] for p in m if p["klasse"] != "nur-gross"]
    gross = [p["name"] for p in m if p["klasse"] != "nur-klein"]
    assert klein == ["Start", "B0", "B1", "B2", "Mehr"]
    assert gross == ["Start", *(f"B{i}" for i in range(6)), "Einstellungen"]


def test_seite_mehr(c):
    c.post("/einstellungen/bereiche", data={"bereich": ["astro"]})
    seite = c.get("/mehr").text
    assert 'href="/astro"' in seite and 'href="/einstellungen"' in seite
