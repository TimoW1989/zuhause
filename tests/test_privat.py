import pytest

from tools.privat import VERBOTEN, funde


@pytest.mark.parametrize(
    "text",
    [
        "Host 192.168." + "7.20",
        "http://10." + "0.0.5:8000",
        "wer@" + "beispielhaushalt.de",
        "sensor bei Familie Mustermann",
    ],
)
def test_findet_privates(text):
    assert funde(text, ["mustermann"])


@pytest.mark.parametrize(
    "text",
    [
        "http://127.0.0.1:8000",
        "Co-Authored-By: Claude <noreply@anthropic.com>",
        "1234+name@users.noreply.github.com",
        "http://paperless.example:8000",
        "actions/checkout@v7",
        "version 10.2.3",
    ],
)
def test_laesst_harmloses_durch(text):
    assert not funde(text, ["mustermann"])


@pytest.mark.parametrize(
    "text",
    [
        "cfut_" + "aB3" * 10,
        "ghp_" + "aB3" * 12,
        "eyJhbGciOiJIUzI1" + ".eyJpc3MiOiJhYmMi" + ".c2lnbmF0dXJlMTIz",
        "-----BEGIN OPENSSH " + "PRIVATE KEY-----",
        "SECRET_KEY=" + "0f" * 32,
        '"schluessel": "' + "xY7" * 14 + '"',
    ],
)
def test_schluessel_fallen_auf(text):
    assert funde(text, []) == ["Schlüssel oder Passwort"]


@pytest.mark.parametrize(
    "text",
    ["SECRET_KEY=", 'SECRET_KEY="$(openssl rand -hex 32)"', "token = nur_ein_langer_name_im_code"],
)
def test_platzhalter_sind_erlaubt(text):
    assert funde(text, []) == []


def test_verbotene_dateien():
    for name in (".env", "https.env", ".env.local", "a/data/x", "x.sqlite3", "PRIVAT.md", "k.pem"):
        assert VERBOTEN.search(name), name
    for name in (
        ".env.example",
        "https.env.example",
        "app/db.py",
        "migrations/env.py",
        "docs/PLAN.md",
    ):
        assert not VERBOTEN.search(name), name
