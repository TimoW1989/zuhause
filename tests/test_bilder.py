"""Bilder prüfen und Aufnahmedaten entfernen. Alle Dateien sind von Hand gebaut."""

import struct
import zlib

import pytest

from app.bilder import KANTE_MAX, KeinBild, sauber
from tests.attrappen import PNG

ORT = b"GEHEIMER-ORT"


def _teil(art: int, inhalt: bytes) -> bytes:
    return bytes((0xFF, art)) + struct.pack(">H", len(inhalt) + 2) + inhalt


def _exif(ausrichtung: int, ordnung: str = ">") -> bytes:
    tiff = (b"MM\0*" if ordnung == ">" else b"II*\0") + struct.pack(f"{ordnung}IH", 8, 2)
    tiff += struct.pack(f"{ordnung}HHIHH", 0x0112, 3, 1, ausrichtung, 0)
    tiff += struct.pack(f"{ordnung}HHII", 0x8825, 4, 1, 40)
    return b"Exif\0\0" + tiff + ORT


def jpeg(ausrichtung=6, breite=40, hoehe=30, ordnung=">", ende=b"\xff\xd9") -> bytes:
    rahmen = struct.pack(">BHHB", 8, hoehe, breite, 1) + b"\x01\x11\x00"
    return (
        b"\xff\xd8"
        + _teil(0xE0, b"JFIF\0" + b"\1\1\0\0\1\0\1\0\0")
        + _teil(0xE1, _exif(ausrichtung, ordnung))
        + _teil(0xE1, b"http://ns.adobe.com/xap/1.0/\0" + ORT)
        + _teil(0xE2, b"MPF\0" + ORT)
        + _teil(0xE2, b"ICC_PROFILE\0Farben")
        + _teil(0xED, b"Photoshop 3.0\0" + ORT)
        + _teil(0xFE, ORT)
        + _teil(0xDB, b"\0" + b"\1" * 64)
        + _teil(0xC2, rahmen)
        + _teil(0xDA, b"\1\1\0\0\0\0")
        + b"abc\xff\x00def\xff\xd0ghi"
        + _teil(0xDA, b"\1\1\0\0\0\0")
        + b"zweiter"
        + ende
        + ORT
    )


@pytest.mark.parametrize("ordnung", ["<", ">"])
def test_jpeg_ohne_ort_aber_richtig_herum(ordnung):
    art, neu = sauber(jpeg(6, ordnung=ordnung))
    assert art == "image/jpeg" and ORT not in neu and neu.endswith(b"zweiter\xff\xd9")
    assert b"Farben" in neu and b"abc\xff\x00def\xff\xd0ghi" in neu
    assert neu.count(b"Exif") == 1 and b"\x01\x12\x00\x03\x00\x00\x00\x01\x00\x06" in neu
    assert sauber(neu) == (art, neu), "noch einmal ändert nichts"
    assert b"Exif" not in sauber(jpeg(1))[1]


def _png(*teile, breite=1, hoehe=1) -> bytes:
    kopf = struct.pack(">IIBBBBB", breite, hoehe, 8, 0, 0, 0, 0)
    out = b"\x89PNG\r\n\x1a\n"
    for art, inhalt in ((b"IHDR", kopf), *teile, (b"IDAT", b"x"), (b"IEND", b"")):
        out += struct.pack(">I", len(inhalt)) + art + inhalt
        out += struct.pack(">I", zlib.crc32(art + inhalt))
    return out + ORT


def test_png():
    art, neu = sauber(_png((b"tEXt", ORT), (b"eXIf", ORT), (b"iTXt", ORT), (b"tRNS", b"\0\0")))
    assert art == "image/png" and ORT not in neu and b"tRNS" in neu
    assert sauber(PNG) == ("image/png", PNG)


def _webp(*teile) -> bytes:
    out = b"WEBP"
    for art, inhalt in teile:
        out += art + struct.pack("<I", len(inhalt)) + inhalt + b"\0" * (len(inhalt) % 2)
    return b"RIFF" + struct.pack("<I", len(out)) + out


VP8L = (b"VP8L", b"\x2f\x00\x00\x00\x00xyz")


def test_webp():
    kopf = (b"VP8X", bytes((0x0C | 0x10,)) + b"\0\0\0" + b"\x09\0\0" + b"\x09\0\0")
    art, neu = sauber(_webp(kopf, VP8L, (b"EXIF", ORT), (b"XMP ", ORT)))
    assert art == "image/webp" and ORT not in neu and neu[20] == 0x10
    assert sauber(neu) == (art, neu)
    vp8 = (b"VP8 ", b"\0\0\0\x9d\x01\x2a" + struct.pack("<HH", 20, 10) + b"bild")
    assert sauber(_webp(vp8))[0] == "image/webp"


@pytest.mark.parametrize(
    "daten",
    [
        b"",
        b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
        b"<html>",
        b"GIF89a" + b"\0" * 50,
        b"\xff\xd8\xff",
        b"\xff\xd8\xff\xd9",
        jpeg()[:-60],
        jpeg(breite=KANTE_MAX + 1),
        jpeg(breite=15000, hoehe=15000),
        jpeg(breite=0),
        b"\xff\xd8\xff<script>alert(1)</script>",
        b"\x89PNG\r\n\x1a\n" + b"<html>" * 9,
        _png(breite=99999),
        _png()[:40],
        _webp(),
        _webp((b"EXIF", ORT)),
        _webp((b"VP8L", b"\x2f\xff\xff\xff\xff"))[:-3],
        b"RIFF\xff\xff\xff\xffWEBPVP8 ",
    ],
)
def test_kein_bild(daten):
    with pytest.raises(KeinBild):
        sauber(daten)
