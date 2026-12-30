"""Fotos vom Handy verkleinern und fürs PDF zuschneiden.

`bilder.sauber` prüft vorher den Aufbau der Datei und nimmt Aufnahmeort und Gerät heraus. Hier wird
das Bild wirklich gelesen und neu geschrieben, dabei bleibt nichts als die Bildpunkte.
"""

from __future__ import annotations

import io
import threading

from PIL import Image, ImageCms, ImageOps

from app import bilder

KANTE = 1600  # reicht für den Bildschirm und für den Druck
DATEI_MAX = 25 * 1024 * 1024
UNGEPACKT_MAX = 25_000_000  # Bildpunkte bei Formaten, die sich nur ganz lesen lassen
_ARTEN = ("JPEG", "PNG", "WEBP")
_HEIC = (b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1", b"avif")
_gleichzeitig = threading.BoundedSemaphore(2)  # ein großes Foto braucht viel Speicher


class KeinFoto(ValueError):
    """Mit einem Satz für die Oberfläche."""


def _oeffnen(daten: bytes, kante: int) -> Image.Image:
    """Aufrecht, in RGB und sRGB, höchstens etwa doppelt so groß wie nötig."""
    im = Image.open(io.BytesIO(daten), formats=_ARTEN)
    if im.format == "JPEG":
        im.draft("RGB", (kante, kante))  # liest große Fotos gleich kleiner ein
    elif im.width * im.height > UNGEPACKT_MAX:
        raise bilder.KeinBild
    profil = im.info.get("icc_profile")
    im.thumbnail((kante, kante))
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
        im = im.convert("RGBA")
        weiss = Image.new("RGB", im.size, "white")
        weiss.paste(im, mask=im.getchannel("A"))
        return weiss
    if profil and im.mode == "RGB":  # iPhones speichern in Display P3
        try:
            quelle = ImageCms.ImageCmsProfile(io.BytesIO(profil))
            im = ImageCms.profileToProfile(im, quelle, ImageCms.createProfile("sRGB")) or im
        except (ImageCms.PyCMSError, OSError, ValueError):
            pass
    return im.convert("RGB")


def _jpeg(im: Image.Image, guete: int) -> bytes:
    sauber = Image.new("RGB", im.size)  # ein neues Bild trägt keine Angaben des alten mit
    sauber.paste(im)
    out = io.BytesIO()
    sauber.save(out, "JPEG", quality=guete, optimize=True)
    return out.getvalue()


def vom_handy(daten: bytes) -> tuple[str, bytes]:
    """Art und verkleinertes Bild, oder `KeinFoto` mit Rat."""
    if not daten:
        raise KeinFoto("Bitte ein Foto auswählen.")
    if len(daten) > DATEI_MAX:
        raise KeinFoto("Das Foto ist zu groß, höchstens 25 MB.")
    if daten[4:8] == b"ftyp" and daten[8:12] in _HEIC:
        raise KeinFoto(
            "Das Foto ist im Format HEIC, das hier nicht geht. Wähle es am iPhone über die "
            "Fotomediathek aus, dann wandelt das Handy es um, oder nimm es direkt neu auf."
        )
    try:
        _, geprueft = bilder.sauber(daten)
        with _gleichzeitig:
            return "image/jpeg", _jpeg(_oeffnen(geprueft, KANTE), 84)
    except (bilder.KeinBild, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise KeinFoto(
            "Das ist kein lesbares Foto. Es gehen JPEG, PNG und WebP bis 60 Megapixel."
        ) from None


def zuschneiden(daten: bytes, verhaeltnis: tuple[float, float], breite: int) -> bytes | None:
    """Fürs PDF: mittiger Ausschnitt, Seitenverhältnis (Breite zu Höhe) zwischen den Grenzen,
    höchstens `breite` Punkte breit. Nichts, wenn sich das Bild nicht lesen lässt."""
    von, bis = verhaeltnis
    try:
        with _gleichzeitig:
            im = _oeffnen(daten, max(breite, round(breite / von)))
            ist = im.width / im.height
            soll = min(max(ist, von), bis)
            if soll != ist:
                w, h = (im.height * soll, im.height) if ist > soll else (im.width, im.width / soll)
                im = ImageOps.fit(im, (max(1, round(w)), max(1, round(h))))
            if im.width > breite:
                im = im.resize((breite, max(1, round(im.height * breite / im.width))))
            return _jpeg(im, 85)
    except (bilder.KeinBild, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


def hochkant(daten: bytes) -> bool:
    """Ohne die Bildpunkte zu lesen. Unlesbares gilt als quer."""
    try:
        im = Image.open(io.BytesIO(daten), formats=_ARTEN)
        gedreht = im.getexif().get(0x0112, 1) in (5, 6, 7, 8)
        breite, hoehe = im.size
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False
    return (hoehe if gedreht else breite) < 1.15 * (breite if gedreht else hoehe)
