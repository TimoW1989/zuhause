"""Eine fremde Adresse abrufen, ohne das Heimnetz als Sprungbrett anzubieten.

Der Server steht zu Hause und erreicht dort Geräte, die nie im Internet stehen. Deshalb: nur http
und https auf den üblichen Ports, nur öffentliche Adressen, und verbunden wird genau mit der
geprüften Adresse, sonst könnte der Name bei der zweiten Auflösung woandershin zeigen. Das gilt für
jede Weiterleitung neu. Es geht nichts mit, was uns verrät: keine Cookies, keine Zugangsdaten.
"""

from __future__ import annotations

import ipaddress
import queue
import re
import socket
import threading
import time
import zlib
from dataclasses import dataclass

import httpx

from app.dienste.abruf import DienstFehler

MB = 1024 * 1024
WEITERLEITUNGEN = 5
SEITE_MAX = 5 * MB
BILD_MAX = 1 * MB
FRIST_S = 20.0  # für alles zusammen, mit Namensauflösung und Weiterleitungen
SCHRITT_S = 6.0  # für eine einzelne Antwort vom anderen Ende
PORTS = {"http": 80, "https": 443}
KOPF = {
    "User-Agent": "Mozilla/5.0 (compatible; Seitenabruf)",
    "Accept-Language": "de,en;q=0.5",
    "Accept-Encoding": "gzip",
}
NICHT_ERLAUBT = "Diese Adresse ist nicht erlaubt. Es gehen nur öffentliche Seiten im Internet."
LANGSAM = "Die Seite antwortet nicht rechtzeitig."
ZU_GROSS = "Die Seite ist zu groß."
KAPUTT = "Die Seite ist nicht lesbar."
_gleichzeitig = threading.BoundedSemaphore(4)


@dataclass(frozen=True)
class Antwort:
    adresse: str  # nach allen Weiterleitungen
    art: str
    inhalt: bytes


def aufloesen(name: str) -> list[str]:
    """Alle Adressen zu einem Namen. Eigene Funktion, damit Tests sie ersetzen können."""
    return [str(x[4][0]) for x in socket.getaddrinfo(name, None, type=socket.SOCK_STREAM)]


def oeffentlich(adresse: str) -> bool:
    """Nicht privat, lokal, link-lokal, reserviert oder an viele gerichtet."""
    try:
        ip = ipaddress.ip_address(adresse.split("%")[0])
    except ValueError:
        return False
    # Von IPv6 nur der öffentliche Bereich 2000::/3. In 6to4 und Teredo steckt eine IPv4-Adresse,
    # die sonst ungeprüft bliebe; eingepackte wie ::ffff:… liegen ohnehin außerhalb.
    if ip.version == 6 and (int(ip) >> 125 != 1 or ip.sixtofour or ip.teredo):
        return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def ziel(name: str) -> str:
    """Die geprüfte Adresse. Ist auch nur eine nicht öffentlich, gilt der Name als verdächtig.

    Verbunden wird nur über IPv4: Geräte zu Hause haben oft auch öffentliche IPv6-Adressen, die
    sich von fremden nicht unterscheiden lassen.
    """
    try:
        alle = aufloesen(name)
    except (OSError, UnicodeError):
        raise DienstFehler("Diese Seite gibt es nicht. Stimmt die Adresse?") from None
    if not alle or not all(oeffentlich(a) for a in alle):
        raise DienstFehler(NICHT_ERLAUBT)
    if not (v4 := [a for a in alle if ":" not in a]):
        raise DienstFehler("Diese Seite ist nur über IPv6 erreichbar, das geht hier nicht.")
    return v4[0]


def _pruefen(adresse: str | httpx.URL) -> httpx.URL:
    try:
        u = httpx.URL(adresse)
        name = u.raw_host.decode("ascii")
    except (httpx.InvalidURL, UnicodeError, TypeError, ValueError):
        raise DienstFehler("Bitte einen Link wie https://seite.example/rezept eingeben.") from None
    if u.scheme not in PORTS or not name:
        raise DienstFehler("Bitte einen Link eingeben, der mit https:// oder http:// beginnt.")
    # Eine IPv6-Nummer in Klammern fällt hier mit heraus, verbunden wird nur über IPv4
    gueltig = re.fullmatch(r"[A-Za-z0-9._-]{1,253}", name)
    if not gueltig or u.port not in (None, PORTS[u.scheme]) or u.userinfo:
        raise DienstFehler(NICHT_ERLAUBT)
    return u


def _auspacken(r: httpx.Response, hoechstens: int, ende: float) -> bytes:
    """Liest höchstens so viel, auch ausgepackt: Aus wenig Gepacktem kann sehr viel werden."""
    art = r.headers.get("content-encoding", "identity").strip().lower()
    if art not in ("", "identity", "gzip", "x-gzip"):
        raise DienstFehler(KAPUTT)
    packer = zlib.decompressobj(wbits=31) if "gzip" in art else None
    out = bytearray()
    for stueck in r.iter_raw():
        if time.monotonic() > ende:
            raise DienstFehler(LANGSAM)
        platz = hoechstens - len(out) + 1
        out += packer.decompress(stueck, platz) if packer else stueck[:platz]
        if len(out) > hoechstens:
            raise DienstFehler(ZU_GROSS)
    return bytes(out)


def _abrufen(adresse: str, hoechstens: int, annehmen: str, transport, ende: float) -> Antwort:
    u = _pruefen(adresse)
    for _ in range(WEITERLEITUNGEN + 1):
        name = u.raw_host.decode("ascii")
        ip = ziel(name)
        if time.monotonic() > ende:
            raise DienstFehler(LANGSAM)
        # Je Schritt ein neuer Client: kein Cookie wandert mit
        with (
            httpx.Client(transport=transport, trust_env=False, timeout=SCHRITT_S) as http,
            http.stream(
                "GET",
                u.copy_with(host=ip, fragment=None),
                headers={**KOPF, "Host": name, "Accept": annehmen},
                extensions={"sni_hostname": name},  # auch das Zertifikat muss zum Namen passen
                follow_redirects=False,
            ) as r,
        ):
            if r.status_code in (301, 302, 303, 307, 308) and "location" in r.headers:
                try:
                    weiter = u.join(r.headers["location"])
                except (httpx.InvalidURL, ValueError):
                    raise DienstFehler(KAPUTT) from None
                u = _pruefen(weiter)
                continue
            if r.status_code in (404, 410):
                raise DienstFehler("Diese Seite gibt es dort nicht (mehr).", r.status_code)
            if r.status_code != 200:
                raise DienstFehler(
                    f"Die Seite lehnt den Abruf ab (HTTP {r.status_code}).", r.status_code
                )
            art = r.headers.get("content-type", "").lower()
            return Antwort(str(u), art, _auspacken(r, hoechstens, ende))
    raise DienstFehler("Die Seite leitet zu oft weiter.")


def holen(
    adresse: str,
    transport=None,
    hoechstens: int = SEITE_MAX,
    annehmen: str = "text/html,application/xhtml+xml",
    frist: float = FRIST_S,
) -> Antwort:
    """Wartet nie länger als die Frist, auch wenn das andere Ende tröpfelt."""
    fertig: queue.Queue = queue.Queue(1)
    if not _gleichzeitig.acquire(timeout=frist):
        raise DienstFehler("Es laufen gerade zu viele Abrufe. Bitte gleich noch einmal.")

    def arbeiten() -> None:
        try:
            ende = time.monotonic() + frist
            fertig.put(_abrufen(adresse, hoechstens, annehmen, transport, ende))
        except DienstFehler as e:
            fertig.put(e)
        except httpx.TimeoutException:
            fertig.put(DienstFehler(LANGSAM))
        except (httpx.HTTPError, httpx.InvalidURL):
            fertig.put(DienstFehler("Die Seite ist gerade nicht erreichbar."))
        except Exception:  # was auch immer dort ankam, es ist kein Fehler von uns
            fertig.put(DienstFehler(KAPUTT))
        finally:
            _gleichzeitig.release()

    threading.Thread(target=arbeiten, name="fremdseite", daemon=True).start()
    try:
        ergebnis = fertig.get(timeout=frist + 1)
    except queue.Empty:
        raise DienstFehler(LANGSAM) from None
    if isinstance(ergebnis, DienstFehler):
        raise ergebnis
    return ergebnis
