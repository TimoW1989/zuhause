import pytest
from fastapi.testclient import TestClient

from app.config import KonfigurationsFehler, Settings, laden
from app.main import create_app

SCHLUESSEL = "nur-fuer-tests-" + "x" * 32


@pytest.fixture
def client():
    with TestClient(create_app(Settings(secret_key=SCHLUESSEL))) as c:
        yield c


def test_health(client):
    antwort = client.get("/health")
    assert antwort.status_code == 200
    assert antwort.json() == {"status": "ok"}


def test_startseite_mit_schutz_kopfzeilen(client):
    antwort = client.get("/")
    assert antwort.status_code == 200
    assert "<h1>Zuhause</h1>" in antwort.text
    assert "frame-ancestors 'none'" in antwort.headers["content-security-policy"]
    assert antwort.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("pfad", ["/docs", "/redoc", "/openapi.json"])
def test_keine_schnittstellen_beschreibung_nach_aussen(client, pfad):
    assert client.get(pfad).status_code == 404


@pytest.mark.parametrize("wert", ["", "   ", "zu-kurz"])
def test_ohne_brauchbaren_schluessel_kein_start(wert):
    with pytest.raises(KonfigurationsFehler):
        laden({"SECRET_KEY": wert})


def test_schluessel_steht_nicht_in_der_ausgabe():
    assert SCHLUESSEL not in repr(laden({"SECRET_KEY": SCHLUESSEL}))
