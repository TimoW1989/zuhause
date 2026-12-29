"""Jede Seite muss auf Handy, iPad und PC passen, hell und dunkel."""

import os
import socket
import subprocess
import sys
import time
import urllib.request

import pytest
from playwright.sync_api import sync_playwright

GROESSEN = {
    "handy": (390, 844),
    "ipad-hoch": (820, 1180),
    "ipad-quer": (1180, 820),
    "pc": (1360, 900),
}
SEITEN = ["/"]


@pytest.fixture(scope="session")
def adresse():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory", "--port", str(port)],
        env={**os.environ, "SECRET_KEY": "nur-fuer-tests-" + "x" * 32},
    )
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"{url}/health", timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("Die App ist nicht gestartet")
        yield url
    finally:
        server.terminate()
        server.wait(10)


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.mark.parametrize("schema", ["light", "dark"])
@pytest.mark.parametrize("groesse", GROESSEN)
@pytest.mark.parametrize("pfad", SEITEN)
def test_passt_auf_den_bildschirm(browser, adresse, pfad, groesse, schema):
    breite, hoehe = GROESSEN[groesse]
    seite = browser.new_page(viewport={"width": breite, "height": hoehe}, color_scheme=schema)
    fehler = []
    seite.on("pageerror", lambda e: fehler.append(str(e)))
    seite.on("console", lambda m: fehler.append(m.text) if m.type == "error" else None)
    try:
        assert seite.goto(adresse + pfad).status == 200
        assert seite.locator("h1").count() == 1
        assert seite.evaluate("document.documentElement.scrollWidth") <= breite
        dunkel = seite.evaluate("getComputedStyle(document.body).backgroundColor")
        assert (dunkel == "rgb(15, 23, 34)") == (schema == "dark")
        assert not fehler
    finally:
        seite.close()
