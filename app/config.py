"""Konfiguration aus Umgebungsvariablen: nur, was vor dem ersten Start feststehen muss."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Berlin")
SCHLUESSEL_MINDESTENS = 32


class KonfigurationsFehler(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    # Steht nie in Logs: repr=False
    secret_key: str = field(repr=False)
    data_dir: Path = Path("data")
    # Läuft die App hinter HTTPS, gibt der Browser das Sitzungs-Cookie nur noch verschlüsselt her
    https: bool = False
    # Zusätzlich eingebaute Teile, siehe app/bausteine.py
    bausteine: tuple[str, ...] = ()

    @property
    def db_pfad(self) -> Path:
        return self.data_dir / "zuhause.sqlite3"


def laden(umgebung: Mapping[str, str] | None = None) -> Settings:
    umgebung = os.environ if umgebung is None else umgebung
    schluessel = umgebung.get("SECRET_KEY", "").strip()
    if len(schluessel) < SCHLUESSEL_MINDESTENS:
        raise KonfigurationsFehler(
            f"SECRET_KEY fehlt oder ist kürzer als {SCHLUESSEL_MINDESTENS} Zeichen "
            "(siehe .env.example)"
        )
    return Settings(
        secret_key=schluessel,
        data_dir=Path(umgebung.get("DATA_DIR") or "data"),
        https=umgebung.get("HTTPS", "").strip().lower() in ("1", "ja", "true"),
        bausteine=tuple(umgebung.get("BAUSTEINE", "").replace(",", " ").split()),
    )
