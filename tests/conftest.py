from __future__ import annotations

import sys
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import personen
from app.config import Settings
from app.dienste import fremdseite
from app.main import create_app
from tests.attrappen import HA, IMMICH, OPENROUTER, TOKEN, Attrappen, quellen_bereitstellen
from tests.lernhilfe import MONTAG, modell_verbinden

sys.path.append(str(Path(__file__).parent))  # für den Baustein „beispiel“

SCHLUESSEL = "nur-fuer-tests-" + "x" * 32
PASSWORT = "drei zufällige wörter"


@pytest.fixture(autouse=True)
def namen(monkeypatch) -> dict[str, list[str]]:
    """Kein Test fragt das echte Namensverzeichnis. Unbekanntes hat eine öffentliche Adresse."""
    bekannt: dict[str, list[str]] = {}
    monkeypatch.setattr(fremdseite, "aufloesen", lambda n: bekannt.get(n, ["93.184.215.14"]))
    return bekannt


@pytest.fixture
def attrappen() -> Attrappen:
    return Attrappen()


@pytest.fixture
def app(tmp_path, attrappen):
    return create_app(
        Settings(secret_key=SCHLUESSEL, data_dir=tmp_path, bausteine=("beispiel",)), attrappen
    )


@pytest.fixture
def leer(app):
    """Frisch gestartet, noch niemand angelegt."""
    with TestClient(app, follow_redirects=False) as c:
        yield c


def anlegen(c: TestClient, name: str, verwalter: bool = False) -> None:
    with c.app.state.db.schreiben() as con:
        personen.anlegen(con, name, PASSWORT, PASSWORT, verwalter)


def anmelden(c: TestClient, name: str) -> TestClient:
    r = c.post("/login", data={"name": name, "passwort": PASSWORT})
    assert r.status_code == 303
    return c


@pytest.fixture
def c(leer):
    """Angemeldet als Verwalter „Alex“; „Kim“ gibt es auch."""
    anlegen(leer, "Alex", verwalter=True)
    anlegen(leer, "Kim")
    return anmelden(leer, "Alex")


def verbinden(c: TestClient) -> None:
    alle = {"bereich": ["beispiel", "termine", "foto"]}
    assert c.post("/einstellungen/bereiche", data=alle).status_code == 303
    for dienst, adresse, schluessel in (
        ("homeassistant", HA, TOKEN),
        ("immich", IMMICH, TOKEN),
    ):
        r = c.post(
            f"/einstellungen/verbindungen/{dienst}",
            data={"adresse": adresse, "schluessel": schluessel},
        )
        assert r.status_code == 303, r.text
    r = c.post(
        "/einstellungen/verbindungen/kalender",
        data={"muell": "calendar.muell", "kalender": ["calendar.familie", "calendar.fremd"]},
    )
    assert r.status_code == 303


@pytest.fixture
def verbunden(c):
    verbinden(c)
    return c


# --- Lernen ------------------------------------------------------------------------------------


@pytest.fixture
def uhr(monkeypatch):
    zeit = {"jetzt": MONTAG}

    def jetzt():
        zeit["jetzt"] += timedelta(seconds=1)
        return zeit["jetzt"]

    monkeypatch.setattr("app.routes.lernen._jetzt", jetzt)
    return zeit


@pytest.fixture
def an(c, uhr):
    c.post("/einstellungen/bereiche", data={"bereich": ["lernen"]})
    return c


@pytest.fixture
def modell(an, attrappen):
    assert modell_verbinden(an).status_code == 303
    attrappen.aufrufe.clear()
    return an


@pytest.fixture
def router(an, attrappen):
    """Mit OpenRouter verbunden, die Quellen aus SAMMLUNG sind erreichbar."""
    assert modell_verbinden(an, OPENROUTER).status_code == 303
    quellen_bereitstellen(attrappen)
    attrappen.aufrufe.clear()
    return an
