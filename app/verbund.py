"""Signierte Ausweise zwischen „Zuhause“ und der Nebenkosten-App.

Dieselbe Datei liegt in beiden Apps. Ein Ausweis gilt für genau einen Zweck und nur kurz:
- `anmelden`: „Zuhause“ schickt eine angemeldete Person hinüber (dort nur einmal verwendbar)
- `ende`: Abmelden in der einen App beendet auch die Sitzung in der anderen
- `stand`: „Zuhause“ fragt die Kennzahlen für die Startseite ab
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time

GILT_S = 60
SCHLUESSEL_MINDESTENS = 32


def _b64(roh: bytes) -> str:
    return base64.urlsafe_b64encode(roh).decode().rstrip("=")


def _mac(schluessel: str, text: str) -> str:
    return _b64(hmac.new(schluessel.encode(), b"verbund:" + text.encode(), hashlib.sha256).digest())


def ausstellen(schluessel: str, zweck: str, inhalt: dict | None = None) -> str:
    if len(schluessel) < SCHLUESSEL_MINDESTENS:
        raise ValueError("Der gemeinsame Schlüssel ist zu kurz")
    daten = {
        **(inhalt or {}),
        "zweck": zweck,
        "bis": int(time.time()) + GILT_S,
        "nr": secrets.token_hex(8),
    }
    text = _b64(json.dumps(daten, ensure_ascii=False).encode())
    return f"{text}.{_mac(schluessel, text)}"


def pruefen(schluessel: str, zweck: str, ausweis: str) -> dict | None:
    """Inhalt des Ausweises; None, wenn er falsch, abgelaufen oder für etwas anderes ist."""
    text, _, mac = ausweis.partition(".")
    if len(schluessel) < SCHLUESSEL_MINDESTENS or not hmac.compare_digest(
        _mac(schluessel, text).encode(), mac.encode()
    ):
        return None
    daten = json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))
    if daten["zweck"] != zweck or not time.time() <= daten["bis"] <= time.time() + GILT_S + 5:
        return None
    return daten


class Benutzt:
    """Merkt sich verwendete Ausweise, bis sie ohnehin abgelaufen sind."""

    def __init__(self):
        self._bis: dict[str, float] = {}

    def erstmals(self, daten: dict) -> bool:
        jetzt = time.time()
        self._bis = {nr: bis for nr, bis in self._bis.items() if bis >= jetzt}
        if daten["nr"] in self._bis:
            return False
        self._bis[daten["nr"]] = daten["bis"]
        return True
