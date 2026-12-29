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
    """
    CREATE TABLE haushalt_geraet (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        art TEXT NOT NULL CHECK (art IN ('geraet', 'auto')),
        kauf TEXT,
        garantie TEXT,
        garantie_gesehen INTEGER NOT NULL DEFAULT 0,
        notiz TEXT NOT NULL,
        link TEXT NOT NULL
    );
    CREATE TABLE haushalt_aufgabe (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        art TEXT NOT NULL,
        geraet_id INTEGER REFERENCES haushalt_geraet (id) ON DELETE CASCADE,
        anzahl INTEGER NOT NULL,  -- 0: einmalig
        einheit TEXT NOT NULL,
        ab_termin INTEGER NOT NULL,
        anker TEXT NOT NULL,
        faellig TEXT,  -- leer: einmalig und erledigt
        vorlauf INTEGER NOT NULL,
        zustaendig TEXT NOT NULL CHECK (zustaendig IN ('egal', 'person', 'wechsel')),
        person_id INTEGER REFERENCES person (id) ON DELETE SET NULL,
        notiz TEXT NOT NULL,
        vorlage TEXT NOT NULL DEFAULT ''  -- Kennung des Vorschlags, aus dem sie entstand
    );
    CREATE TABLE haushalt_verlauf (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        aufgabe_id INTEGER NOT NULL REFERENCES haushalt_aufgabe (id) ON DELETE CASCADE,
        person_id INTEGER REFERENCES person (id) ON DELETE SET NULL,
        tag TEXT NOT NULL,
        zeit TEXT NOT NULL,  -- wann eingetragen, UTC
        faellig TEXT NOT NULL,  -- Stand davor, zum Zurücknehmen
        person_vorher INTEGER REFERENCES person (id) ON DELETE SET NULL
    );
    CREATE INDEX haushalt_verlauf_aufgabe ON haushalt_verlauf (aufgabe_id);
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
