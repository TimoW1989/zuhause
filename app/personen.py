"""Personen, Passwörter und Bremse gegen Durchprobieren.

Passwort vergessen (auf dem Server):
    docker compose exec zuhause python -m app.personen "Name"
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

PASSWORT_MIN = 8
PASSWORT_MAX = 200
NAME_MAX = 60
# scrypt mit 32 MB je Prüfung: bremst das Durchprobieren gestohlener Hashes
_N, _R, _P = 2**15, 8, 1


# Jede Prüfung braucht 32 MB, viele gleichzeitig dürfen den Speicher nicht füllen
_GLEICHZEITIG = threading.BoundedSemaphore(4)


class PersonenFehler(ValueError):
    """Meldung für die Oberfläche."""


@dataclass(frozen=True)
class Person:
    id: int
    name: str
    verwalter: bool
    sitzung: str


def _scrypt(passwort: str, salz: bytes, n: int, r: int, p: int) -> bytes:
    with _GLEICHZEITIG:
        return hashlib.scrypt(
            passwort.encode(), salt=salz, n=n, r=r, p=p, dklen=32, maxmem=256 * n * r
        )


def passwort_hash(passwort: str) -> str:
    salz = secrets.token_bytes(16)
    teile = (base64.b64encode(x).decode() for x in (salz, _scrypt(passwort, salz, _N, _R, _P)))
    return "$".join(("scrypt", str(_N), str(_R), str(_P), *teile))


def passwort_stimmt(passwort: str, gespeichert: str) -> bool:
    try:
        art, n, r, p, salz, soll = gespeichert.split("$")
        if art != "scrypt" or len(passwort) > PASSWORT_MAX:
            return False
        ist = _scrypt(passwort, base64.b64decode(salz), int(n), int(r), int(p))
        return hmac.compare_digest(ist, base64.b64decode(soll))
    except ValueError:
        return False


_ATTRAPPE = passwort_hash(secrets.token_urlsafe(16))


def _passwort_pruefen(passwort: str, wiederholung: str, name: str) -> None:
    if len(passwort) < PASSWORT_MIN:
        raise PersonenFehler(f"Das Passwort braucht mindestens {PASSWORT_MIN} Zeichen.")
    if len(passwort) > PASSWORT_MAX:
        raise PersonenFehler(f"Das Passwort darf höchstens {PASSWORT_MAX} Zeichen haben.")
    if passwort.casefold() == name.casefold():
        raise PersonenFehler("Das Passwort darf nicht der Name sein.")
    if passwort != wiederholung:
        raise PersonenFehler("Die beiden Passwörter sind nicht gleich.")


class Bremse:
    """Nach mehreren Fehlversuchen ist ein Name kurz gesperrt.

    Je Name statt je Adresse: Hinter Docker kommen alle Anfragen von derselben Adresse.
    """

    def __init__(self, versuche: int = 5, sperre_s: float = 60, uhr=time.monotonic):
        self.versuche, self.sperre_s, self._uhr = versuche, sperre_s, uhr
        self._stand: OrderedDict[str, tuple[int, float]] = OrderedDict()
        self._lock = threading.Lock()

    def gesperrt(self, name: str) -> bool:
        with self._lock:
            anzahl, seit = self._stand.get(schluessel(name), (0, 0.0))
            return anzahl >= self.versuche and self._uhr() - seit < self.sperre_s

    def fehlversuch(self, name: str) -> None:
        with self._lock:
            k, jetzt = schluessel(name), self._uhr()
            anzahl, seit = self._stand.pop(k, (0, jetzt))
            if jetzt - seit >= self.sperre_s:
                anzahl = 0
            self._stand[k] = (anzahl + 1, jetzt)
            while len(self._stand) > 1000:
                self._stand.popitem(last=False)

    def erfolg(self, name: str) -> None:
        with self._lock:
            self._stand.pop(schluessel(name), None)


def schluessel(name: str) -> str:
    """Groß-/Kleinschreibung und doppelte Leerzeichen spielen beim Anmelden keine Rolle."""
    return " ".join(name.split()).casefold()[:120]


def _person(z: sqlite3.Row | None) -> Person | None:
    return Person(z["id"], z["name"], bool(z["verwalter"]), z["sitzung"]) if z else None


def alle(con: sqlite3.Connection) -> list[Person]:
    return [_person(z) for z in con.execute("SELECT * FROM person ORDER BY id")]


def holen(con: sqlite3.Connection, pid: int) -> Person | None:
    return _person(con.execute("SELECT * FROM person WHERE id = ?", (pid,)).fetchone())


def noch_keine(con: sqlite3.Connection) -> bool:
    return con.execute("SELECT 1 FROM person LIMIT 1").fetchone() is None


def pruefen(con: sqlite3.Connection, name: str, passwort: str) -> Person | None:
    """Die Person, wenn Name und Passwort stimmen. Rechnet auch bei unbekanntem Namen."""
    z = con.execute("SELECT * FROM person WHERE name_schluessel = ?", (schluessel(name),))
    z = z.fetchone()
    stimmt = passwort_stimmt(passwort, z["passwort_hash"] if z else _ATTRAPPE)
    return _person(z) if stimmt else None


def anlegen(
    con: sqlite3.Connection, name: str, passwort: str, wiederholung: str, verwalter: bool
) -> Person:
    name = " ".join(name.split())
    if not name:
        raise PersonenFehler("Bitte einen Namen eingeben.")
    if len(name) > NAME_MAX:
        raise PersonenFehler(f"Der Name darf höchstens {NAME_MAX} Zeichen haben.")
    _passwort_pruefen(passwort, wiederholung, name)
    try:
        cur = con.execute(
            "INSERT INTO person (name, name_schluessel, passwort_hash, verwalter, sitzung)"
            " VALUES (?, ?, ?, ?, ?)",
            (name, schluessel(name), passwort_hash(passwort), verwalter, secrets.token_hex(16)),
        )
    except sqlite3.IntegrityError:
        raise PersonenFehler("Diesen Namen gibt es schon.") from None
    return holen(con, cur.lastrowid)


def umbenennen(con: sqlite3.Connection, p: Person, name: str) -> None:
    """Nur die Schreibweise: Mit dem Namen meldet sich die Person weiter an."""
    name = " ".join(name.split())
    if schluessel(name) != schluessel(p.name):
        raise PersonenFehler("Ändern lässt sich nur die Schreibweise, zum Beispiel groß und klein.")
    con.execute("UPDATE person SET name = ? WHERE id = ?", (name, p.id))


def passwort_setzen(con: sqlite3.Connection, p: Person, passwort: str, wiederholung: str) -> Person:
    """Neues Passwort; alle bisherigen Anmeldungen dieser Person enden damit, auch die Geräte mit
    Face ID: Wer das alte Passwort kannte, könnte dort eines eingerichtet haben."""
    _passwort_pruefen(passwort, wiederholung, p.name)
    con.execute("DELETE FROM passkey WHERE person_id = ?", (p.id,))
    con.execute(
        "UPDATE person SET passwort_hash = ?, sitzung = ? WHERE id = ?",
        (passwort_hash(passwort), secrets.token_hex(16), p.id),
    )
    return holen(con, p.id)


def ueberall_abmelden(con: sqlite3.Connection, p: Person) -> Person:
    con.execute("UPDATE person SET sitzung = ? WHERE id = ?", (secrets.token_hex(16), p.id))
    return holen(con, p.id)


def sitzung_beendet(con: sqlite3.Connection, kennung: str) -> bool:
    z = con.execute("SELECT 1 FROM abgemeldet WHERE kennung = ?", (kennung,))
    return z.fetchone() is not None


def sitzung_beenden(con: sqlite3.Connection, p: Person, kennung: str) -> None:
    """Nur diese eine Anmeldung, andere Geräte der Person bleiben angemeldet.

    Der Eintrag bleibt stehen: Ein kopiertes Cookie ließe sich sonst später wieder benutzen.
    """
    con.execute("INSERT OR IGNORE INTO abgemeldet VALUES (?, ?)", (kennung, p.id))


def entfernen(con: sqlite3.Connection, p: Person, von: Person) -> None:
    if p.id == von.id:
        raise PersonenFehler("Der eigene Zugang lässt sich nicht entfernen.")
    con.execute("DELETE FROM person WHERE id = ?", (p.id,))
    eigene = [f"{k}_{p.id}" for k in ("start", "haushalt_budget", "haushalt_nachricht")]
    con.executemany("DELETE FROM einstellung WHERE schluessel = ?", [(k,) for k in eigene])


def main() -> int:
    """Notweg auf dem Server: neues Passwort für eine vorhandene Person."""
    import getpass
    import sys

    from app.config import laden
    from app.db import Datenbank

    with Datenbank(laden().db_pfad).schreiben() as con:
        gesucht = schluessel(" ".join(sys.argv[1:]))
        p = next((p for p in alle(con) if schluessel(p.name) == gesucht), None)
        if p is None:
            print('Aufruf: python -m app.personen "Name"')
            print("Vorhanden: " + (", ".join(p.name for p in alle(con)) or "noch niemand"))
            return 1
        try:
            passwort_setzen(
                con, p, getpass.getpass("Neues Passwort: "), getpass.getpass("Wiederholen: ")
            )
        except PersonenFehler as e:
            print(e)
            return 1
    print(f"Neues Passwort für {p.name} gespeichert.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
