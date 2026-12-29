"""SQLite-Datenbank: Verbindung je Anfrage und fortlaufende Migrationen (`PRAGMA user_version`)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

# Nur anhängen, nie ändern: Eine bestehende Datenbank führt aus, was ihr noch fehlt.
MIGRATIONEN = (
    """
    CREATE TABLE person (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        name_schluessel TEXT NOT NULL UNIQUE,
        passwort_hash TEXT NOT NULL,
        verwalter INTEGER NOT NULL CHECK (verwalter IN (0, 1)),
        sitzung TEXT NOT NULL
    );
    CREATE TABLE link (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        adresse TEXT NOT NULL,
        symbol TEXT NOT NULL,
        reihenfolge INTEGER NOT NULL
    );
    CREATE TABLE einstellung (schluessel TEXT PRIMARY KEY, wert TEXT NOT NULL);
    CREATE TABLE verbindung (
        dienst TEXT PRIMARY KEY,
        adresse TEXT NOT NULL,
        schluessel TEXT NOT NULL  -- verschlüsselt, siehe app/geheim.py
    );
    """,
    # Die Nebenkosten laufen als Baustein mit, der gemeinsame Schlüssel entfällt
    "DELETE FROM verbindung WHERE dienst = 'nebenkosten'",
    # Finanzen: Beträge in Cent, Zinsen in Tausendstel Prozent, Tage als ISO-Text
    """
    CREATE TABLE finanz_posten (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        einnahme INTEGER NOT NULL CHECK (einnahme IN (0, 1)),
        betrag INTEGER NOT NULL CHECK (betrag > 0),
        rhythmus TEXT NOT NULL,
        naechste TEXT NOT NULL,
        stand TEXT NOT NULL,
        gruppe TEXT NOT NULL,
        anbieter TEXT NOT NULL,
        ende TEXT,
        frist TEXT NOT NULL,
        verlaengerung INTEGER NOT NULL,
        gekuendigt INTEGER NOT NULL DEFAULT 0 CHECK (gekuendigt IN (0, 1)),
        behalten TEXT,
        notiz TEXT NOT NULL,
        dokument TEXT NOT NULL
    );
    CREATE TABLE finanz_budget (gruppe TEXT PRIMARY KEY, betrag INTEGER NOT NULL);
    CREATE TABLE finanz_ausgabe (
        id INTEGER PRIMARY KEY,
        tag TEXT NOT NULL,
        gruppe TEXT NOT NULL,
        betrag INTEGER NOT NULL CHECK (betrag > 0),
        notiz TEXT NOT NULL
    );
    CREATE INDEX finanz_ausgabe_tag ON finanz_ausgabe (tag);
    CREATE TABLE finanz_ziel (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        betrag INTEGER NOT NULL CHECK (betrag > 0),
        vorhanden INTEGER NOT NULL,
        bis TEXT,
        foerderung INTEGER NOT NULL,
        zins INTEGER NOT NULL,
        laufzeit INTEGER NOT NULL,
        notiz TEXT NOT NULL
    );
    CREATE TABLE finanz_kredit (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        rest INTEGER NOT NULL,
        stand TEXT NOT NULL,
        zins INTEGER NOT NULL,
        rate INTEGER NOT NULL CHECK (rate > 0),
        bindung TEXT,
        sonder INTEGER NOT NULL,
        geregelt INTEGER NOT NULL DEFAULT 0 CHECK (geregelt IN (0, 1))
    );
    CREATE TABLE finanz_konto (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
    CREATE TABLE finanz_kontostand (
        konto INTEGER NOT NULL REFERENCES finanz_konto (id) ON DELETE CASCADE,
        tag TEXT NOT NULL,
        betrag INTEGER NOT NULL,
        PRIMARY KEY (konto, tag)
    );
    """,
)


class Datenbank:
    def __init__(self, pfad: Path):
        self.pfad = pfad

    def _oeffnen(self) -> sqlite3.Connection:
        # isolation_level=None: Transaktionen beginnen und enden nur in `schreiben`
        con = sqlite3.connect(self.pfad, timeout=10, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        return con

    @contextmanager
    def lesen(self) -> Iterator[sqlite3.Connection]:
        con = self._oeffnen()
        try:
            yield con
        finally:
            con.close()

    @contextmanager
    def schreiben(self) -> Iterator[sqlite3.Connection]:
        """Alles oder nichts; gleichzeitige Schreiber warten aufeinander."""
        con = self._oeffnen()
        try:
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")
        finally:
            con.close()

    def migrieren(self) -> None:
        self.pfad.parent.mkdir(parents=True, exist_ok=True)
        with self.lesen() as con:
            con.execute("PRAGMA journal_mode = WAL")
            stand = con.execute("PRAGMA user_version").fetchone()[0]
            if stand > len(MIGRATIONEN):
                raise RuntimeError("Die Datenbank stammt aus einer neueren Version der App")
            for nr, skript in enumerate(MIGRATIONEN[stand:], stand + 1):
                con.executescript(f"BEGIN IMMEDIATE;{skript};PRAGMA user_version = {nr};COMMIT;")
