import pytest

from tools.privat import funde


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
