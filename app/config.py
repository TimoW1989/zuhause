"""Konfiguration aus Umgebungsvariablen: nur, was vor dem ersten Start feststehen muss."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

SCHLUESSEL_MINDESTENS = 32


class KonfigurationsFehler(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    # Steht nie in Logs: repr=False
    secret_key: str = field(repr=False)


def laden(umgebung: Mapping[str, str] | None = None) -> Settings:
    umgebung = os.environ if umgebung is None else umgebung
    schluessel = umgebung.get("SECRET_KEY", "").strip()
    if len(schluessel) < SCHLUESSEL_MINDESTENS:
        raise KonfigurationsFehler(
            f"SECRET_KEY fehlt oder ist kürzer als {SCHLUESSEL_MINDESTENS} Zeichen "
            "(siehe .env.example)"
        )
    return Settings(secret_key=schluessel)
