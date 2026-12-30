"""Anmelden ohne Passwort: Face ID, Fingerabdruck oder Windows Hello (Passkeys, WebAuthn).

Der geheime Schlüssel bleibt auf dem Gerät, hier liegt nur der öffentliche. Er gilt genau für die
Adresse, unter der er eingerichtet wurde.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date

import webauthn
from fastapi import Request
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.personen import Person, PersonenFehler

GUELTIG_S = 300
JE_PERSON = 20
NAME_MAX = 40
# In einem iPad steckt auch „Macintosh“, Android nennt sich auch „Linux“
GERAETE = (
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Android", "Android"),
    ("Macintosh", "Mac oder iPad"),
    ("Windows", "Windows-PC"),
)
_UNGUELTIG = (WebAuthnException, ValueError, KeyError, TypeError, AttributeError)


@dataclass(frozen=True)
class Passkey:
    id: int
    name: str
    host: str
    angelegt: date
    zuletzt: date | None


class Aufgaben:
    """Offene Anfragen an Geräte. Jede gilt kurz und genau einmal, damit sich eine mitgelesene
    Antwort nicht noch einmal verwenden lässt."""

    def __init__(self, uhr=time.monotonic):
        self._uhr, self._lock = uhr, threading.Lock()
        # Getrennt, damit massenhafte Anfragen ohne Anmeldung kein Einrichten verdrängen
        self._toepfe: dict[bool, OrderedDict[str, tuple[bytes, str, float]]] = {
            True: OrderedDict(),
            False: OrderedDict(),
        }

    def neu(self, zweck: str) -> tuple[str, bytes]:
        kennung, aufgabe = secrets.token_urlsafe(16), secrets.token_bytes(32)
        offen = self._toepfe[zweck == "login"]
        with self._lock:
            offen[kennung] = (aufgabe, zweck, self._uhr())
            while len(offen) > 1000:
                offen.popitem(last=False)
        return kennung, aufgabe

    def einloesen(self, kennung: object, zweck: str) -> bytes | None:
        with self._lock:
            offen = self._toepfe[zweck == "login"]
            aufgabe, fuer, seit = offen.pop(str(kennung), (None, "", 0.0))
        return aufgabe if fuer == zweck and self._uhr() - seit < GUELTIG_S else None


def wo(request: Request) -> tuple[str, str]:
    """Name und volle Adresse, unter der diese App gerade läuft."""
    schema = "https" if request.app.state.settings.https else request.url.scheme
    return request.url.hostname or "", f"{schema}://{request.headers.get('host', '')}"


def alle(con: sqlite3.Connection, pid: int) -> list[Passkey]:
    return [
        Passkey(
            z["id"],
            z["name"],
            z["host"],
            date.fromisoformat(z["angelegt"]),
            date.fromisoformat(z["zuletzt"]) if z["zuletzt"] else None,
        )
        for z in con.execute("SELECT * FROM passkey WHERE person_id = ? ORDER BY id", (pid,))
    ]


def gibt_es(con: sqlite3.Connection, host: str, pid: int | None = None) -> bool:
    return bool(
        con.execute(
            "SELECT 1 FROM passkey WHERE host = ? AND (? IS NULL OR person_id = ?) LIMIT 1",
            (host, pid, pid),
        ).fetchone()
    )


def geraetename(kennung: str) -> str:
    """Vorschlag aus dem, was der Browser über sich sagt."""
    return next((n for teil, n in GERAETE if teil in kennung), "Gerät")


def einrichten_anfang(
    con: sqlite3.Connection, p: Person, host: str, aufgabe: bytes, geheim: str
) -> dict:
    vorhanden = con.execute(
        "SELECT kennung FROM passkey WHERE person_id = ? AND host = ?", (p.id, host)
    ).fetchall()
    if len(alle(con, p.id)) >= JE_PERSON:
        raise PersonenFehler("Das sind schon viele Geräte. Bitte zuerst eines entfernen.")
    # Gleich bleibend, damit ein Gerät seinen alten Schlüssel ersetzt, aber ohne den Namen
    nutzer = hmac.new(geheim.encode(), f"passkey-{p.id}".encode(), hashlib.sha256).digest()
    wahl = webauthn.generate_registration_options(
        rp_id=host,
        rp_name="Zuhause",
        user_id=nutzer,
        user_name=p.name,
        user_display_name=p.name,
        challenge=aufgabe,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=[
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(z["kennung"])) for z in vorhanden
        ],
    )
    return json.loads(webauthn.options_to_json(wahl))


def einrichten(
    con: sqlite3.Connection,
    p: Person,
    antwort: object,
    aufgabe: bytes | None,
    ort: tuple[str, str],
    name: str,
    heute: date,
) -> None:
    if aufgabe is None:
        raise PersonenFehler("Das hat zu lange gedauert. Bitte noch einmal versuchen.")
    try:
        neu = webauthn.verify_registration_response(
            credential=antwort,
            expected_challenge=aufgabe,
            expected_rp_id=ort[0],
            expected_origin=ort[1],
            require_user_verification=True,
        )
        con.execute(
            "INSERT INTO passkey (person_id, kennung, schluessel, zaehler, host, name, angelegt)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                p.id,
                bytes_to_base64url(neu.credential_id),
                bytes_to_base64url(neu.credential_public_key),
                neu.sign_count,
                ort[0],
                " ".join(re.sub(r"[^\w .-]", "", name).split())[:NAME_MAX] or "Gerät",
                heute.isoformat(),
            ),
        )
    except (*_UNGUELTIG, sqlite3.IntegrityError):
        raise PersonenFehler("Das Gerät ließ sich nicht einrichten.") from None


def anmelden_anfang(host: str, aufgabe: bytes) -> dict:
    """Ohne Liste der Geräte: Wer sich anmeldet, weiß erst das Gerät."""
    wahl = webauthn.generate_authentication_options(
        rp_id=host, challenge=aufgabe, user_verification=UserVerificationRequirement.REQUIRED
    )
    return json.loads(webauthn.options_to_json(wahl))


def pruefen(
    con: sqlite3.Connection,
    antwort: object,
    aufgabe: bytes | None,
    ort: tuple[str, str],
    heute: date,
) -> int | None:
    """Kennung der Person oder nichts. Warum es nicht passt, steht absichtlich nirgends."""
    if aufgabe is None or not isinstance(antwort, dict):
        return None
    try:
        z = con.execute(
            "SELECT * FROM passkey WHERE kennung = ? AND host = ?",
            (str(antwort.get("id")), ort[0]),
        ).fetchone()
        if z is None:
            return None
        stand = webauthn.verify_authentication_response(
            credential=antwort,
            expected_challenge=aufgabe,
            expected_rp_id=ort[0],
            expected_origin=ort[1],
            credential_public_key=base64url_to_bytes(z["schluessel"]),
            credential_current_sign_count=z["zaehler"],
            require_user_verification=True,
        )
    except _UNGUELTIG:
        return None
    con.execute(
        "UPDATE passkey SET zaehler = ?, zuletzt = ? WHERE id = ?",
        (stand.new_sign_count, heute.isoformat(), z["id"]),
    )
    return z["person_id"]


def entfernen(con: sqlite3.Connection, pid: int, nr: int) -> bool:
    """Nur eigene."""
    return bool(
        con.execute("DELETE FROM passkey WHERE id = ? AND person_id = ?", (nr, pid)).rowcount
    )
