"""Gemeinsames für Abfragen anderer Systeme: kurze Wartezeit, klare Fehler, Zwischenspeicher.

Schlüssel stehen in keiner Fehlermeldung und in keinem Log. Umleitungen werden nicht verfolgt,
damit ein Schlüssel nie bei einem anderen Server landet.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import httpx

from app.einstellungen import Verbindung

NICHT_ERREICHBAR_S = 30.0


class DienstFehler(RuntimeError):
    """Meldung für die Oberfläche, ohne Zugangsdaten."""

    def __init__(self, text: str, status: int = 0, zu_spaet: bool = False):
        super().__init__(text)
        self.status = status
        self.zu_spaet = zu_spaet  # nur die Wartezeit war zu kurz


class KeineAntwort(DienstFehler):
    """Die Anfrage ging hinaus, die Antwort blieb aus. Sie kann trotzdem gewirkt haben."""


class Abruf:
    def __init__(self, name: str, v: Verbindung, kopf: dict[str, str], transport=None, zeit=8.0):
        self.name = name
        self._http = httpx.Client(
            base_url=v.adresse,
            headers=kopf,
            timeout=httpx.Timeout(zeit, connect=min(zeit, 8.0)),
            transport=transport,
            trust_env=False,
        )

    def __enter__(self) -> Abruf:
        return self

    def __exit__(self, *exc) -> None:
        self._http.close()

    def antwort(self, methode: str, pfad: str, recht: str = "", **kw) -> httpx.Response:
        try:
            r = self._http.request(methode, pfad, **kw)
        except httpx.ReadTimeout:
            raise KeineAntwort(f"{self.name} antwortet nicht rechtzeitig.", zu_spaet=True) from None
        except httpx.TimeoutException:
            raise DienstFehler(f"{self.name} antwortet nicht rechtzeitig.", zu_spaet=True) from None
        except (httpx.ReadError, httpx.RemoteProtocolError):
            raise KeineAntwort(f"{self.name} hat die Verbindung abgebrochen.") from None
        except (httpx.HTTPError, httpx.InvalidURL):
            raise DienstFehler(f"{self.name} ist unter dieser Adresse nicht erreichbar.") from None
        if r.status_code == 401:
            raise DienstFehler(f"{self.name} lehnt den Schlüssel ab.", 401)
        if r.status_code == 403:
            zusatz = f" Es fehlt: {recht}." if recht else ""
            raise DienstFehler(f"Der Schlüssel für {self.name} hat zu wenig Rechte.{zusatz}", 403)
        if r.status_code not in (200, 201):  # 201: angelegt
            raise DienstFehler(
                f"{self.name} antwortet unerwartet (HTTP {r.status_code}).", r.status_code
            )
        return r

    def json(self, methode: str, pfad: str, art: type, recht: str = "", **kw):
        try:
            daten = self.antwort(methode, pfad, recht, **kw).json()
        except ValueError:
            daten = None
        if not isinstance(daten, art):
            raise DienstFehler(f"Unter dieser Adresse antwortet nicht {self.name}.")
        return daten


class Speicher:
    """Hält Antworten kurz fest. Auch Fehler, sonst wartet jede Seite aufs Neue."""

    def __init__(self, uhr: Callable[[], float] = time.monotonic):
        self._uhr = uhr
        self._werte: dict[object, tuple[float, object]] = {}
        self._lock = threading.Lock()

    def holen(
        self,
        schluessel: object,
        gilt_s: float,
        laden: Callable[[], object],
        fehler_s: float = NICHT_ERREICHBAR_S,
    ):
        with self._lock:
            bis, wert = self._werte.get(schluessel, (0.0, None))
        if self._uhr() >= bis:
            try:
                wert = laden()
            except DienstFehler as e:
                wert, gilt_s = e, fehler_s
            with self._lock:
                jetzt = self._uhr()
                self._werte = {k: w for k, w in self._werte.items() if w[0] > jetzt}
                self._werte[schluessel] = (jetzt + gilt_s, wert)
        if isinstance(wert, DienstFehler):
            raise wert
        return wert

    def vergessen(self, schluessel: object) -> None:
        with self._lock:
            self._werte.pop(schluessel, None)

    def vorhanden(self, schluessel: object):
        """Was schon da ist, ohne zu fragen und zu warten. `None`, wenn es fehlt."""
        with self._lock:
            bis, wert = self._werte.get(schluessel, (0.0, None))
        return None if self._uhr() >= bis or isinstance(wert, DienstFehler) else wert

    def leeren(self) -> None:
        with self._lock:
            self._werte.clear()
