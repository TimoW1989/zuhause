"""Fremde Bilder prüfen und von allem befreien, was nicht zum Bild gehört.

Aufnahmeort, Gerät und Vorschaubilder stecken in eigenen Abschnitten der Datei. Übrig bleibt nur,
was zum Anzeigen nötig ist. Was sich nicht vollständig als Bild lesen lässt, gibt es nicht.
"""

from __future__ import annotations

import struct

KANTE_MAX = 16000
PIXEL_MAX = 60_000_000


class KeinBild(ValueError):
    pass


def _groesse(breite: int, hoehe: int) -> None:
    if not (0 < breite <= KANTE_MAX and 0 < hoehe <= KANTE_MAX and breite * hoehe <= PIXEL_MAX):
        raise KeinBild


def _ausrichtung(exif: bytes) -> int:
    """Hochkant oder quer, das Einzige, was aus den Aufnahmedaten bleiben muss."""
    tiff = exif[6:]
    ordnung = {b"II": "<", b"MM": ">"}.get(tiff[:2])
    if not exif.startswith(b"Exif\0\0") or ordnung is None:
        return 1
    try:
        (stelle,) = struct.unpack_from(f"{ordnung}I", tiff, 4)
        (anzahl,) = struct.unpack_from(f"{ordnung}H", tiff, stelle)
        for i in range(min(anzahl, 200)):
            feld, _, _, wert = struct.unpack_from(f"{ordnung}HHIH", tiff, stelle + 2 + 12 * i)
            if feld == 0x0112:
                return wert if 1 <= wert <= 8 else 1
    except struct.error:
        pass
    return 1


def _exif(ausrichtung: int) -> bytes:
    tiff = b"MM\0*" + struct.pack(">IHHHIHHI", 8, 1, 0x0112, 3, 1, ausrichtung, 0, 0)
    inhalt = b"Exif\0\0" + tiff
    return b"\xff\xe1" + struct.pack(">H", len(inhalt) + 2) + inhalt


def _jpeg(d: bytes) -> bytes:
    out, stelle, ausrichtung, rahmen, bilddaten = [], 2, 1, False, False
    while True:
        if d[stelle : stelle + 1] != b"\xff":
            raise KeinBild
        while d[stelle : stelle + 1] == b"\xff":
            stelle += 1
        if stelle >= len(d):
            raise KeinBild
        art = d[stelle]
        stelle += 1
        if art == 0xD9:  # Ende. Dahinter hängen Handys gern Weiteres an, das bleibt weg
            break
        if art in (0x00, 0x01, 0xD8) or 0xD0 <= art <= 0xD7 or stelle + 2 > len(d):
            raise KeinBild
        (laenge,) = struct.unpack_from(">H", d, stelle)
        teil = d[stelle : stelle + laenge]
        if laenge < 2 or len(teil) < laenge:
            raise KeinBild
        stelle += laenge
        if 0xC0 <= art <= 0xCF and art not in (0xC4, 0xC8, 0xCC):
            if laenge < 8:
                raise KeinBild
            hoehe, breite = struct.unpack_from(">HH", teil, 3)
            _groesse(breite, hoehe)
            rahmen = True
        if art == 0xE1 and ausrichtung == 1:
            ausrichtung = _ausrichtung(teil[2:])
        # Bleiben dürfen JFIF, Farbprofil und die Farbangabe von Adobe
        erlaubt = {0xE0: b"JFIF\0", 0xE2: b"ICC_PROFILE\0", 0xEE: b"Adobe"}.get(art)
        beiwerk = 0xE0 <= art <= 0xEF or art == 0xFE
        if not beiwerk or (erlaubt and teil[2:].startswith(erlaubt)):
            out.append(bytes((0xFF, art)) + teil)
        if art == 0xDA:  # Bilddaten bis zur nächsten echten Marke
            anfang = stelle
            while True:
                stelle = d.find(b"\xff", stelle)
                if stelle < 0 or stelle + 1 >= len(d):
                    raise KeinBild
                if d[stelle + 1] == 0 or 0xD0 <= d[stelle + 1] <= 0xD7:
                    stelle += 2
                    continue
                break
            out.append(d[anfang:stelle])
            bilddaten = True
    if not (rahmen and bilddaten):
        raise KeinBild
    vorn = _exif(ausrichtung) if ausrichtung != 1 else b""
    return b"\xff\xd8" + vorn + b"".join(out) + b"\xff\xd9"


def _png(d: bytes) -> bytes:
    out, stelle, erstes = [d[:8]], 8, True
    while True:
        kopf = d[stelle : stelle + 8]
        if len(kopf) < 8:
            raise KeinBild
        laenge, art = struct.unpack(">I4s", kopf)
        teil = d[stelle : stelle + 12 + laenge]
        if len(teil) < 12 + laenge or erstes != (art == b"IHDR"):
            raise KeinBild
        if erstes:
            if laenge != 13:
                raise KeinBild
            _groesse(*struct.unpack_from(">II", teil, 8))
        if art in (b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP"):
            out.append(teil)
        stelle, erstes = stelle + 12 + laenge, False
        if art == b"IEND":
            return b"".join(out)


def _webp(d: bytes) -> bytes:
    ende = 8 + struct.unpack_from("<I", d, 4)[0]
    if ende > len(d) + 1:
        raise KeinBild
    out, stelle, bild = [], 12, False
    while stelle + 8 <= min(ende, len(d)):
        art, laenge = struct.unpack_from("<4sI", d, stelle)
        inhalt = d[stelle + 8 : stelle + 8 + laenge]
        if len(inhalt) < laenge:
            raise KeinBild
        stelle += 8 + laenge + laenge % 2
        if art == b"VP8X" and laenge >= 10:
            _groesse(
                1 + int.from_bytes(inhalt[4:7], "little"),
                1 + int.from_bytes(inhalt[7:10], "little"),
            )
            inhalt = bytes((inhalt[0] & ~0x0C,)) + inhalt[1:]  # Exif und XMP gibt es nicht mehr
        elif art == b"VP8 " and laenge >= 10 and inhalt[3:6] == b"\x9d\x01\x2a":
            breite, hoehe = struct.unpack_from("<HH", inhalt, 6)
            _groesse(breite & 0x3FFF, hoehe & 0x3FFF)
            bild = True
        elif art == b"VP8L" and laenge >= 5 and inhalt[0] == 0x2F:
            zahl = int.from_bytes(inhalt[1:5], "little")
            _groesse(1 + (zahl & 0x3FFF), 1 + (zahl >> 14 & 0x3FFF))
            bild = True
        elif art not in (b"ALPH", b"ICCP"):  # auch keine Animation
            continue
        out.append(struct.pack("<4sI", art, len(inhalt)) + inhalt + b"\0" * (len(inhalt) % 2))
    if not bild:
        raise KeinBild
    koerper = b"WEBP" + b"".join(out)
    return b"RIFF" + struct.pack("<I", len(koerper)) + koerper


def sauber(daten: bytes) -> tuple[str, bytes]:
    """Art und bereinigter Inhalt, oder `KeinBild`."""
    try:
        if daten.startswith(b"\xff\xd8\xff"):
            return "image/jpeg", _jpeg(daten)
        if daten.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png", _png(daten)
        if daten[:4] == b"RIFF" and daten[8:12] == b"WEBP":
            return "image/webp", _webp(daten)
    except (struct.error, IndexError):
        raise KeinBild from None
    raise KeinBild
