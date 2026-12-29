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
    # Lernen
    """
    CREATE TABLE lernen_thema (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        ziel TEXT NOT NULL,
        vorwissen TEXT NOT NULL,
        vorlage TEXT NOT NULL DEFAULT '',  -- mitgelieferter Startplan
        pause INTEGER NOT NULL DEFAULT 0 CHECK (pause IN (0, 1))
    );
    CREATE INDEX lernen_thema_person ON lernen_thema (person);
    CREATE TABLE lernen_lektion (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        thema INTEGER NOT NULL REFERENCES lernen_thema (id) ON DELETE CASCADE,
        nr INTEGER NOT NULL,
        etappe TEXT NOT NULL,
        titel TEXT NOT NULL,
        inhalt TEXT NOT NULL DEFAULT '',  -- leer: nur geplant
        link TEXT NOT NULL DEFAULT '',
        modell INTEGER NOT NULL DEFAULT 0 CHECK (modell IN (0, 1)),
        gelernt TEXT
    );
    CREATE INDEX lernen_lektion_thema ON lernen_lektion (thema);
    CREATE TABLE lernen_karte (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        thema INTEGER NOT NULL REFERENCES lernen_thema (id) ON DELETE CASCADE,
        lektion INTEGER REFERENCES lernen_lektion (id) ON DELETE SET NULL,
        frage TEXT NOT NULL,
        antwort TEXT NOT NULL,
        stufe INTEGER NOT NULL DEFAULT 0,
        note TEXT NOT NULL DEFAULT '',
        faellig TEXT,  -- leer: Frage zu einer Lektion, noch nicht beantwortet
        zuletzt TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX lernen_karte_thema ON lernen_karte (thema, faellig);
    CREATE INDEX lernen_karte_lektion ON lernen_karte (lektion);
    CREATE TABLE lernen_tag (
        person INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE,
        tag TEXT NOT NULL,
        wiederholt INTEGER NOT NULL,
        PRIMARY KEY (person, tag)
    );
    CREATE TABLE lernen_person (
        person INTEGER PRIMARY KEY REFERENCES person (id) ON DELETE CASCADE,
        karten INTEGER NOT NULL,
        startseite INTEGER NOT NULL CHECK (startseite IN (0, 1))
    );
    CREATE TABLE lernen_auftrag (
        thema INTEGER PRIMARY KEY REFERENCES lernen_thema (id) ON DELETE CASCADE,
        art TEXT NOT NULL,
        kennung TEXT NOT NULL,
        beginn REAL NOT NULL,
        fehler TEXT NOT NULL
    );
    CREATE TABLE lernen_anfragen (monat TEXT PRIMARY KEY, anzahl INTEGER NOT NULL);
    """,
    # Dokumente
    """
    CREATE TABLE dokumente_dokument (
        id INTEGER PRIMARY KEY,  -- Nummer in Paperless
        titel TEXT NOT NULL,
        absender TEXT NOT NULL,
        datum TEXT NOT NULL,
        bereich TEXT NOT NULL,  -- leer: angesehen, nichts zu tun
        thema TEXT NOT NULL,  -- leer: nicht für die Steuer
        jahr INTEGER,
        betrag INTEGER,  -- Cent, von einem Menschen bestätigt
        frist TEXT,  -- ebenso
        art TEXT NOT NULL,
        erledigt TEXT,
        CHECK (thema = '' OR jahr IS NOT NULL)
    );
    CREATE INDEX dokumente_dokument_bereich ON dokumente_dokument (bereich, datum);
    CREATE INDEX dokumente_dokument_frist ON dokumente_dokument (frist);
    CREATE TABLE dokumente_regel (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        feld TEXT NOT NULL,
        enthaelt TEXT NOT NULL,
        bereich TEXT NOT NULL,
        thema TEXT NOT NULL
    );
    CREATE TABLE dokumente_abgehakt (  -- fehlt in der Steuermappe zu Recht
        jahr INTEGER NOT NULL,
        thema TEXT NOT NULL,
        absender TEXT NOT NULL,
        PRIMARY KEY (jahr, thema, absender)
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
