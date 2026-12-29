"""Verschlüsselt Zugänge zu anderen Systemen für die Datenbank.

Der Schlüssel entsteht aus `SECRET_KEY` und steht damit nur in der Umgebung, nie in der Datenbank.
Eine kopierte Datenbank oder Sicherung gibt die Zugänge also nicht preis.
"""

from __future__ import annotations

import base64

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


def _fernet(secret_key: str, zweck: str) -> Fernet:
    kdf = HKDF(algorithm=SHA256(), length=32, salt=None, info=f"zuhause/{zweck}".encode())
    return Fernet(base64.urlsafe_b64encode(kdf.derive(secret_key.encode())))


def verschluesseln(klartext: str, secret_key: str, zweck: str) -> str:
    return _fernet(secret_key, zweck).encrypt(klartext.encode()).decode()


def entschluesseln(text: str, secret_key: str, zweck: str) -> str | None:
    """None, wenn der Text verändert wurde oder zu einem anderen `SECRET_KEY` gehört."""
    try:
        return _fernet(secret_key, zweck).decrypt(text.encode()).decode()
    except InvalidToken:
        return None
