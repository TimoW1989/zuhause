"""SQLite-Datenbank: Verbindung je Anfrage und fortlaufende Migrationen (`PRAGMA user_version`)."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import date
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
    # Haushalt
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
    # Hausprojekte, Beträge in Cent
    """
    CREATE TABLE projekte_projekt (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        stand TEXT NOT NULL CHECK (stand IN ('idee', 'geplant', 'laeuft', 'fertig')),
        wunsch TEXT NOT NULL DEFAULT '',  -- wann, in eigenen Worten
        notiz TEXT NOT NULL DEFAULT '',
        budget INTEGER,
        gefoerdert INTEGER NOT NULL DEFAULT 0 CHECK (gefoerdert IN (0, 1)),
        verbaut TEXT NOT NULL DEFAULT '',
        abschluss TEXT,
        gewaehr TEXT,
        gewaehr_gesehen INTEGER NOT NULL DEFAULT 0 CHECK (gewaehr_gesehen IN (0, 1))
    );
    CREATE TABLE projekte_schritt (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        projekt_id INTEGER NOT NULL REFERENCES projekte_projekt (id) ON DELETE CASCADE,
        nr INTEGER NOT NULL,
        name TEXT NOT NULL,
        faellig TEXT,
        erledigt TEXT,
        zeit TEXT NOT NULL DEFAULT ''  -- wann abgehakt, UTC
    );
    CREATE INDEX projekte_schritt_projekt ON projekte_schritt (projekt_id);
    CREATE TABLE projekte_angebot (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        projekt_id INTEGER NOT NULL REFERENCES projekte_projekt (id) ON DELETE CASCADE,
        firma TEXT NOT NULL,
        wofuer TEXT NOT NULL,
        betrag INTEGER NOT NULL,
        gueltig TEXT,
        link TEXT NOT NULL,
        notiz TEXT NOT NULL,
        angenommen INTEGER NOT NULL DEFAULT 0 CHECK (angenommen IN (0, 1))
    );
    CREATE INDEX projekte_angebot_projekt ON projekte_angebot (projekt_id);
    CREATE TABLE projekte_rechnung (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        projekt_id INTEGER NOT NULL REFERENCES projekte_projekt (id) ON DELETE CASCADE,
        firma TEXT NOT NULL,
        datum TEXT NOT NULL,
        betrag INTEGER NOT NULL,
        lohn INTEGER NOT NULL,  -- im Betrag enthalten
        ueberweisung INTEGER NOT NULL CHECK (ueberweisung IN (0, 1)),
        bezahlt TEXT,  -- Tag der Zahlung
        link TEXT NOT NULL,
        notiz TEXT NOT NULL
    );
    CREATE INDEX projekte_rechnung_projekt ON projekte_rechnung (projekt_id);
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
    # Haushalt: freie Bereiche, flexiblere Aufgaben, Aufwand, Pause
    """
    CREATE TABLE haushalt_bereich (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        symbol TEXT NOT NULL,
        stelle INTEGER NOT NULL,
        pause INTEGER NOT NULL DEFAULT 0 CHECK (pause IN (0, 1)),
        pause_bis TEXT  -- letzter Tag der Pause, leer: bis auf Weiteres
    );
    ALTER TABLE haushalt_aufgabe
        ADD COLUMN bereich_id INTEGER REFERENCES haushalt_bereich (id) ON DELETE SET NULL;
    ALTER TABLE haushalt_aufgabe ADD COLUMN wochentage TEXT NOT NULL DEFAULT '';  -- '03': Mo, Do
    ALTER TABLE haushalt_aufgabe ADD COLUMN monate TEXT NOT NULL DEFAULT '';  -- '4-10': von, bis
    ALTER TABLE haushalt_aufgabe ADD COLUMN ohne_termin INTEGER NOT NULL DEFAULT 0;  -- und offen
    ALTER TABLE haushalt_aufgabe ADD COLUMN zusammen INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE haushalt_aufgabe ADD COLUMN punkte TEXT NOT NULL DEFAULT '';  -- einer je Zeile
    ALTER TABLE haushalt_aufgabe ADD COLUMN abgehakt TEXT NOT NULL DEFAULT '';  -- Nummern
    ALTER TABLE haushalt_aufgabe ADD COLUMN aufwand INTEGER NOT NULL DEFAULT 15;  -- Minuten
    ALTER TABLE haushalt_verlauf ADD COLUMN art TEXT NOT NULL DEFAULT 'erledigt';
    ALTER TABLE haushalt_verlauf ADD COLUMN abgehakt TEXT NOT NULL DEFAULT '';  -- Stand davor
    CREATE INDEX haushalt_aufgabe_bereich ON haushalt_aufgabe (bereich_id);
    """,
    # Anmelden ohne Passwort: je Gerät der öffentliche Schlüssel
    """
    CREATE TABLE passkey (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE,
        kennung TEXT NOT NULL UNIQUE,
        schluessel TEXT NOT NULL,
        zaehler INTEGER NOT NULL,
        host TEXT NOT NULL,
        name TEXT NOT NULL,
        angelegt TEXT NOT NULL,
        zuletzt TEXT NOT NULL DEFAULT ''
    );
    """,
    # Investitionsplan. Kosten, Förderung und Termine gehören dem Projekt, Finanzen liest sie nur.
    # `…_zeit`: wann eingetragen, UTC; entscheidet am selben Tag, was der Kontostand schon enthält
    """
    ALTER TABLE projekte_projekt ADD COLUMN reihe INTEGER NOT NULL DEFAULT 0;
    UPDATE projekte_projekt SET reihe = id;
    ALTER TABLE projekte_projekt ADD COLUMN dringend TEXT NOT NULL DEFAULT 'kann'
        CHECK (dringend IN ('muss', 'soll', 'kann'));
    ALTER TABLE projekte_projekt ADD COLUMN jahr INTEGER;  -- leer: noch nicht eingeplant
    ALTER TABLE projekte_projekt ADD COLUMN kosten_von INTEGER;  -- leer: das Budget gilt
    ALTER TABLE projekte_projekt ADD COLUMN kosten_bis INTEGER;
    ALTER TABLE projekte_projekt ADD COLUMN foerderung INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE projekte_projekt ADD COLUMN foerderung_am TEXT;  -- erwartete Auszahlung
    ALTER TABLE projekte_projekt ADD COLUMN foerderung_da TEXT;  -- ist auf dem Konto seit
    ALTER TABLE projekte_projekt ADD COLUMN foerderung_zeit TEXT NOT NULL DEFAULT '';
    ALTER TABLE projekte_projekt ADD COLUMN fin_betrag INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE projekte_projekt ADD COLUMN fin_jahre INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE projekte_projekt ADD COLUMN fin_zins INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE projekte_projekt ADD COLUMN fin_da TEXT;  -- ausgezahlt am
    ALTER TABLE projekte_projekt ADD COLUMN fin_zeit TEXT NOT NULL DEFAULT '';
    ALTER TABLE projekte_projekt ADD COLUMN verworfen TEXT;
    ALTER TABLE projekte_rechnung ADD COLUMN was TEXT NOT NULL DEFAULT '';
    ALTER TABLE projekte_rechnung ADD COLUMN faellig TEXT;
    ALTER TABLE projekte_rechnung ADD COLUMN geplant INTEGER NOT NULL DEFAULT 0;  -- ohne Rechnung
    ALTER TABLE projekte_rechnung ADD COLUMN bezahlt_zeit TEXT NOT NULL DEFAULT '';
    ALTER TABLE finanz_konto ADD COLUMN zaehlt INTEGER NOT NULL DEFAULT 0;  -- für Vorhaben
    ALTER TABLE finanz_kontostand ADD COLUMN zeit TEXT NOT NULL DEFAULT '';
    ALTER TABLE finanz_ziel
        ADD COLUMN projekt_id INTEGER REFERENCES projekte_projekt (id) ON DELETE CASCADE;
    ALTER TABLE finanz_kredit
        ADD COLUMN projekt_id INTEGER REFERENCES projekte_projekt (id) ON DELETE SET NULL;
    """,
    # Essen
    """
    CREATE TABLE essen_rezept (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        portionen INTEGER NOT NULL,
        minuten INTEGER,
        vegetarisch INTEGER NOT NULL CHECK (vegetarisch IN (0, 1)),
        zutaten TEXT NOT NULL,  -- eine je Zeile, wie geschrieben
        anleitung TEXT NOT NULL,  -- ein Schritt je Zeile
        link TEXT NOT NULL
    );
    CREATE TABLE essen_bild (
        rezept_id INTEGER PRIMARY KEY REFERENCES essen_rezept (id) ON DELETE CASCADE,
        marke TEXT NOT NULL,  -- ändert sich mit dem Bild
        art TEXT NOT NULL,
        inhalt BLOB NOT NULL
    );
    CREATE TABLE essen_plan (
        tag TEXT PRIMARY KEY,
        rezept_id INTEGER REFERENCES essen_rezept (id) ON DELETE CASCADE,
        portionen INTEGER NOT NULL,
        text TEXT NOT NULL,  -- ohne Rezept, zum Beispiel „Wir kochen nicht“
        CHECK (rezept_id IS NOT NULL OR text != '')
    );
    CREATE INDEX essen_plan_rezept ON essen_plan (rezept_id);
    CREATE TABLE essen_einkauf (
        woche TEXT NOT NULL,  -- Montag
        zutat TEXT NOT NULL,
        an INTEGER CHECK (an IN (0, 1)),  -- leer: Vorräte sind abgewählt, alles andere nicht
        gedeckt REAL NOT NULL DEFAULT 0,  -- so viel vom Bedarf der Woche ist verschickt
        versuch TEXT NOT NULL DEFAULT '',  -- hinausgegangen, Antwort noch offen
        PRIMARY KEY (woche, zutat)
    );
    CREATE TABLE essen_import (  -- geholt, noch nicht geprüft
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        art TEXT NOT NULL CHECK (art IN ('seite', 'text', 'foto')),
        link TEXT NOT NULL,
        text TEXT NOT NULL,  -- Original zum Vergleichen, bei Fotos leer
        beginn REAL NOT NULL,
        kennung TEXT NOT NULL DEFAULT '',  -- gesetzt, solange das Sprachmodell liest
        fehler TEXT NOT NULL DEFAULT '',
        modell INTEGER NOT NULL DEFAULT 0 CHECK (modell IN (0, 1)),
        rezept TEXT NOT NULL DEFAULT '',  -- JSON
        bild_link TEXT NOT NULL DEFAULT '',
        bild_art TEXT NOT NULL DEFAULT '',
        bild BLOB
    );
    """,
    # Lernplattform: Stufen, geprüfte Quellen, Lernstand je Person, Karten mit FSRS, Kosten
    """
    ALTER TABLE lernen_thema ADD COLUMN gemeinsam INTEGER NOT NULL DEFAULT 0
        CHECK (gemeinsam IN (0, 1));
    ALTER TABLE lernen_thema ADD COLUMN stunden INTEGER NOT NULL DEFAULT 2;
    ALTER TABLE lernen_thema ADD COLUMN test TEXT NOT NULL DEFAULT '';  -- JSON, Einstufung
    CREATE TABLE lernen_stufe (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        thema INTEGER NOT NULL REFERENCES lernen_thema (id) ON DELETE CASCADE,
        nr INTEGER NOT NULL,
        name TEXT NOT NULL,
        koennen TEXT NOT NULL,
        wochen INTEGER NOT NULL,
        projekt TEXT NOT NULL,  -- JSON, leer ohne Projekt
        pruefung TEXT NOT NULL  -- JSON
    );
    CREATE INDEX lernen_stufe_thema ON lernen_stufe (thema);
    ALTER TABLE lernen_lektion ADD COLUMN stufe INTEGER REFERENCES lernen_stufe (id)
        ON DELETE SET NULL;
    ALTER TABLE lernen_lektion ADD COLUMN kern TEXT NOT NULL DEFAULT '';
    ALTER TABLE lernen_lektion ADD COLUMN minuten INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE lernen_lektion ADD COLUMN uebung TEXT NOT NULL DEFAULT '';
    CREATE TABLE lernen_quelle (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        thema INTEGER NOT NULL REFERENCES lernen_thema (id) ON DELETE CASCADE,
        art TEXT NOT NULL CHECK (art IN ('web', 'video', 'buch')),
        titel TEXT NOT NULL,
        von TEXT NOT NULL,
        url TEXT NOT NULL,
        isbn TEXT NOT NULL,
        jahr INTEGER,
        sprache TEXT NOT NULL,
        kosten TEXT NOT NULL,
        warum TEXT NOT NULL,
        niveau TEXT NOT NULL,
        befund TEXT NOT NULL,  -- was genau geprüft wurde
        geprueft TEXT NOT NULL,  -- Tag
        raus INTEGER NOT NULL DEFAULT 0 CHECK (raus IN (0, 1))
    );
    CREATE INDEX lernen_quelle_thema ON lernen_quelle (thema);
    CREATE TABLE lernen_lektion_quelle (
        lektion INTEGER NOT NULL REFERENCES lernen_lektion (id) ON DELETE CASCADE,
        quelle INTEGER NOT NULL REFERENCES lernen_quelle (id) ON DELETE CASCADE,
        PRIMARY KEY (lektion, quelle)
    );
    CREATE INDEX lernen_lektion_quelle_quelle ON lernen_lektion_quelle (quelle);

    CREATE TABLE lernen_weg (  -- je Person und Thema
        person INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE,
        thema INTEGER NOT NULL REFERENCES lernen_thema (id) ON DELETE CASCADE,
        ab INTEGER NOT NULL DEFAULT 1,  -- Einstieg bei dieser Stufe
        eingestuft INTEGER NOT NULL DEFAULT 0 CHECK (eingestuft IN (0, 1)),
        pause INTEGER NOT NULL DEFAULT 0 CHECK (pause IN (0, 1)),
        PRIMARY KEY (person, thema)
    );
    CREATE INDEX lernen_weg_thema ON lernen_weg (thema);
    INSERT INTO lernen_weg (person, thema, pause) SELECT person, id, pause FROM lernen_thema;
    ALTER TABLE lernen_thema DROP COLUMN pause;

    CREATE TABLE lernen_fortschritt (
        person INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE,
        lektion INTEGER NOT NULL REFERENCES lernen_lektion (id) ON DELETE CASCADE,
        gelernt TEXT,  -- Tag
        urteil TEXT NOT NULL DEFAULT '',  -- sitzt, wackelt oder leer: gelesen vor dem Umbau
        zuletzt TEXT NOT NULL DEFAULT '',  -- Tag des letzten Urteils
        notiz TEXT NOT NULL DEFAULT '',  -- zur Übung
        PRIMARY KEY (person, lektion)
    );
    CREATE INDEX lernen_fortschritt_lektion ON lernen_fortschritt (lektion);
    INSERT INTO lernen_fortschritt (person, lektion, gelernt, zuletzt)
        SELECT t.person, l.id, l.gelernt, l.gelernt FROM lernen_lektion l
        JOIN lernen_thema t ON t.id = l.thema WHERE l.gelernt IS NOT NULL;
    CREATE TABLE lernen_stufenstand (
        person INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE,
        stufe INTEGER NOT NULL REFERENCES lernen_stufe (id) ON DELETE CASCADE,
        haken TEXT NOT NULL DEFAULT '[]',  -- JSON, Nummern der erledigten Punkte
        notiz TEXT NOT NULL DEFAULT '',
        projekt TEXT,  -- Tag, an dem es fertig war
        pruefung TEXT,  -- Tag, an dem sie bestanden war
        PRIMARY KEY (person, stufe)
    );
    CREATE INDEX lernen_stufenstand_stufe ON lernen_stufenstand (stufe);

    ALTER TABLE lernen_karte ADD COLUMN umkehr INTEGER NOT NULL DEFAULT 0
        CHECK (umkehr IN (0, 1));
    ALTER TABLE lernen_karte ADD COLUMN person INTEGER REFERENCES person (id)
        ON DELETE CASCADE;  -- eigene Karte, leer: gehört zum Thema
    CREATE INDEX lernen_karte_person ON lernen_karte (person);
    CREATE TABLE lernen_stapel (  -- je Person und Abfrage; eine Karte kann mehrere haben
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE,
        karte INTEGER NOT NULL REFERENCES lernen_karte (id) ON DELETE CASCADE,
        teil INTEGER NOT NULL,  -- 0: vorwärts, -1: umgekehrt, ab 1: Lücke c1, c2 …
        stabil REAL,  -- Tage; leer: noch nie abgefragt
        schwer REAL,
        faellig TEXT,  -- Tag
        zuletzt TEXT NOT NULL DEFAULT '',  -- Zeitpunkt
        antworten INTEGER NOT NULL DEFAULT 0,
        patzer INTEGER NOT NULL DEFAULT 0,
        note INTEGER NOT NULL DEFAULT 0,  -- letzte Antwort, 1 bis 4
        ruht_bis TEXT NOT NULL DEFAULT '',
        aus INTEGER NOT NULL DEFAULT 0 CHECK (aus IN (0, 1)),
        markiert INTEGER NOT NULL DEFAULT 0 CHECK (markiert IN (0, 1)),
        weg INTEGER NOT NULL DEFAULT 0 CHECK (weg IN (0, 1)),  -- für diese Person gestrichen
        UNIQUE (person, karte, teil)
    );
    CREATE INDEX lernen_stapel_faellig ON lernen_stapel (person, faellig);
    CREATE INDEX lernen_stapel_karte ON lernen_stapel (karte);
    -- Der bisherige Abstand ist der, nach dem man sie noch zu 90 % weiß: So rechnet auch FSRS
    INSERT INTO lernen_stapel
        (person, karte, teil, stabil, schwer, faellig, zuletzt, antworten, note)
    SELECT t.person, k.id, 0,
        CASE WHEN k.note = '' THEN NULL ELSE CASE k.stufe WHEN 0 THEN 0.4 WHEN 1 THEN 1
            WHEN 2 THEN 3 WHEN 3 THEN 7 WHEN 4 THEN 16 WHEN 5 THEN 35 WHEN 6 THEN 90
            ELSE 180 END END,
        CASE k.note WHEN '' THEN NULL WHEN 'gewusst' THEN 5 WHEN 'ging' THEN 6.5 ELSE 8 END,
        CASE WHEN k.note = '' THEN NULL ELSE k.faellig END,
        CASE WHEN k.note = '' THEN '' WHEN k.zuletzt != '' THEN k.zuletzt ELSE k.faellig END,
        k.note != '',
        CASE k.note WHEN '' THEN 0 WHEN 'gewusst' THEN 3 WHEN 'ging' THEN 2 ELSE 1 END
    FROM lernen_karte k JOIN lernen_thema t ON t.id = k.thema
    LEFT JOIN lernen_lektion l ON l.id = k.lektion
    WHERE k.faellig IS NOT NULL OR l.gelernt IS NOT NULL OR k.lektion IS NULL;
    DROP INDEX lernen_karte_thema;
    ALTER TABLE lernen_karte DROP COLUMN stufe;
    ALTER TABLE lernen_karte DROP COLUMN note;
    ALTER TABLE lernen_karte DROP COLUMN faellig;
    ALTER TABLE lernen_karte DROP COLUMN zuletzt;
    CREATE INDEX lernen_karte_thema ON lernen_karte (thema);
    ALTER TABLE lernen_lektion DROP COLUMN gelernt;

    CREATE TABLE lernen_antwort (  -- Protokoll
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE,
        stapel INTEGER REFERENCES lernen_stapel (id) ON DELETE SET NULL,
        karte INTEGER REFERENCES lernen_karte (id) ON DELETE SET NULL,
        tag TEXT NOT NULL,
        zeit TEXT NOT NULL,
        note INTEGER NOT NULL CHECK (note BETWEEN 1 AND 4),
        art TEXT NOT NULL,  -- neu, wieder (nach Abstand) oder gleich (nochmal am selben Tag)
        abstand INTEGER NOT NULL,  -- Tage seit der Antwort davor
        vorher TEXT NOT NULL  -- JSON, zum Zurücknehmen
    );
    CREATE INDEX lernen_antwort_tag ON lernen_antwort (person, tag);
    CREATE INDEX lernen_antwort_stapel ON lernen_antwort (stapel);
    CREATE INDEX lernen_antwort_karte ON lernen_antwort (karte);
    DROP TABLE lernen_tag;  -- das Protokoll zählt jetzt mit
    ALTER TABLE lernen_person ADD COLUMN neu INTEGER NOT NULL DEFAULT 10;
    ALTER TABLE lernen_person ADD COLUMN behalten INTEGER NOT NULL DEFAULT 90;  -- Prozent

    ALTER TABLE lernen_auftrag ADD COLUMN lektion INTEGER;
    CREATE TABLE lernen_recherche (  -- vom Auftrag bis zur Freigabe
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE,
        angaben TEXT NOT NULL,  -- JSON
        phase TEXT NOT NULL,  -- sammeln, pruefen, planen, fertig
        kennung TEXT NOT NULL,  -- des Fadens, der daran arbeitet, siehe app/hintergrund.py
        fehler TEXT NOT NULL DEFAULT '',
        sammlung TEXT NOT NULL DEFAULT '',  -- JSON, schon bezahlt
        quellen TEXT NOT NULL DEFAULT '',  -- JSON, geprüft
        plan TEXT NOT NULL DEFAULT '',  -- JSON
        fertig TEXT NOT NULL DEFAULT ''  -- Tag
    );
    CREATE INDEX lernen_recherche_person ON lernen_recherche (person);
    CREATE TABLE lernen_tutor (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE,
        lektion INTEGER REFERENCES lernen_lektion (id) ON DELETE CASCADE,
        karte INTEGER REFERENCES lernen_karte (id) ON DELETE CASCADE,
        art TEXT NOT NULL,
        frage TEXT NOT NULL,
        antwort TEXT NOT NULL DEFAULT '',
        kennung TEXT NOT NULL,
        fehler TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX lernen_tutor_lektion ON lernen_tutor (lektion);
    CREATE INDEX lernen_tutor_karte ON lernen_tutor (karte);
    CREATE INDEX lernen_tutor_person ON lernen_tutor (person);
    CREATE TABLE ki_kosten (  -- auch für Rezepte
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        monat TEXT NOT NULL,
        zeit TEXT NOT NULL,
        zweck TEXT NOT NULL,
        modell TEXT NOT NULL,
        betrag REAL,  -- Dollar; leer: unbekannt
        stand TEXT NOT NULL CHECK (stand IN ('offen', 'geschaetzt', 'gerechnet', 'genannt'))
    );
    CREATE INDEX ki_kosten_monat ON ki_kosten (monat);

    -- Ein gemeinsames Thema überlebt, wenn die Person geht, die es angelegt hat
    CREATE TRIGGER lernen_thema_weitergeben BEFORE DELETE ON person BEGIN
        UPDATE lernen_thema SET person =
            (SELECT w.person FROM lernen_weg w
             WHERE w.thema = lernen_thema.id AND w.person != OLD.id ORDER BY w.person LIMIT 1)
        WHERE person = OLD.id AND gemeinsam AND EXISTS
            (SELECT 1 FROM lernen_weg w WHERE w.thema = lernen_thema.id AND w.person != OLD.id);
    END;
    """,
    # Essen: Kategorien, Mengen in Stücken oder Blechen, Kuchen zusätzlich zum Gericht
    """
    CREATE TABLE essen_kategorie (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        stelle INTEGER NOT NULL,
        woche INTEGER NOT NULL DEFAULT 1 CHECK (woche IN (0, 1)),  -- im Wochenplan vorschlagen
        original INTEGER NOT NULL DEFAULT 0 CHECK (original IN (0, 1)),  -- nicht umrechnen
        art TEXT NOT NULL DEFAULT ''  -- Kennung der mitgelieferten
    );
    INSERT INTO essen_kategorie (name, stelle, woche, original, art) VALUES
        ('Hauptgericht', 1, 1, 0, 'hauptgericht'),
        ('Suppe', 2, 1, 0, 'suppe'),
        ('Salat', 3, 1, 0, 'salat'),
        ('Beilage', 4, 1, 0, 'beilage'),
        ('Frühstück', 5, 1, 0, 'fruehstueck'),
        ('Kuchen und Torten', 6, 0, 1, 'kuchen'),
        ('Kekse und Gebäck', 7, 0, 1, 'kekse'),
        ('Brot und Brötchen', 8, 1, 1, 'brot'),
        ('Dessert', 9, 0, 0, 'dessert'),
        ('Snack und Fingerfood', 10, 1, 0, 'snack'),
        ('Getränke', 11, 0, 0, 'getraenke');
    CREATE TABLE essen_rezept_kategorie (
        rezept_id INTEGER NOT NULL REFERENCES essen_rezept (id) ON DELETE CASCADE,
        kategorie_id INTEGER NOT NULL REFERENCES essen_kategorie (id) ON DELETE CASCADE,
        PRIMARY KEY (rezept_id, kategorie_id)
    );
    CREATE INDEX essen_rezept_kategorie_nr ON essen_rezept_kategorie (kategorie_id);
    -- Leer heißt Portionen, sonst zum Beispiel „Stücke“ oder „Springform 26 cm“
    ALTER TABLE essen_rezept ADD COLUMN einheit TEXT NOT NULL DEFAULT '';
    CREATE TABLE essen_dazu (  -- neben dem Gericht des Tages, etwa ein Kuchen
        tag TEXT NOT NULL,
        rezept_id INTEGER NOT NULL REFERENCES essen_rezept (id) ON DELETE CASCADE,
        portionen INTEGER NOT NULL,
        PRIMARY KEY (tag, rezept_id)
    );
    CREATE INDEX essen_dazu_rezept ON essen_dazu (rezept_id);
    """,
    # Projekte für große Vorhaben: Angebote vergleichen, Aufträge mit Nachträgen, Skonto und
    # Einbehalt, Unterlagen aus Paperless, Tagebuch. Eine Rechnung ohne `angebot_id` und ohne
    # `zusatz` ist nicht zugeordnet: Sie zählt wie bisher gegen das, was beauftragt ist
    """
    ALTER TABLE projekte_angebot ADD COLUMN lohn INTEGER;  -- im Preis enthalten; leer: unbekannt
    ALTER TABLE projekte_angebot ADD COLUMN beginn TEXT;  -- frühester Termin
    ALTER TABLE projekte_angebot ADD COLUMN bedingungen TEXT NOT NULL DEFAULT '';
    ALTER TABLE projekte_angebot ADD COLUMN grund TEXT NOT NULL DEFAULT '';  -- warum dieses
    ALTER TABLE projekte_angebot ADD COLUMN abnahme TEXT;  -- Termin oder Tag, an dem sie war
    ALTER TABLE projekte_angebot ADD COLUMN gewaehr TEXT;
    ALTER TABLE projekte_angebot ADD COLUMN gewaehr_gesehen INTEGER NOT NULL DEFAULT 0
        CHECK (gewaehr_gesehen IN (0, 1));
    CREATE TABLE projekte_merkmal (  -- eigener Punkt im Vergleich, je Gewerk
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        projekt_id INTEGER NOT NULL REFERENCES projekte_projekt (id) ON DELETE CASCADE,
        gewerk TEXT NOT NULL,
        name TEXT NOT NULL
    );
    CREATE INDEX projekte_merkmal_projekt ON projekte_merkmal (projekt_id);
    CREATE TABLE projekte_wertung (  -- fehlt eine, ist der Punkt offen
        angebot_id INTEGER NOT NULL REFERENCES projekte_angebot (id) ON DELETE CASCADE,
        merkmal_id INTEGER NOT NULL REFERENCES projekte_merkmal (id) ON DELETE CASCADE,
        stand TEXT NOT NULL CHECK (stand IN ('ja', 'nein', 'offen')),
        aufschlag INTEGER NOT NULL DEFAULT 0,  -- geschätzt, wenn es fehlt
        notiz TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (angebot_id, merkmal_id)
    );
    CREATE INDEX projekte_wertung_merkmal ON projekte_wertung (merkmal_id);
    CREATE TABLE projekte_nachtrag (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        projekt_id INTEGER NOT NULL REFERENCES projekte_projekt (id) ON DELETE CASCADE,
        angebot_id INTEGER NOT NULL REFERENCES projekte_angebot (id) ON DELETE CASCADE,
        merkmal_id INTEGER REFERENCES projekte_merkmal (id) ON DELETE SET NULL,  -- deckt es ab
        datum TEXT NOT NULL,
        was TEXT NOT NULL,
        grund TEXT NOT NULL,
        betrag INTEGER NOT NULL,  -- negativ: etwas entfällt
        stand TEXT NOT NULL CHECK (stand IN ('angefragt', 'freigegeben', 'abgelehnt'))
    );
    CREATE INDEX projekte_nachtrag_projekt ON projekte_nachtrag (projekt_id);
    CREATE INDEX projekte_nachtrag_angebot ON projekte_nachtrag (angebot_id);

    ALTER TABLE projekte_rechnung
        ADD COLUMN angebot_id INTEGER REFERENCES projekte_angebot (id) ON DELETE SET NULL;
    ALTER TABLE projekte_rechnung ADD COLUMN zusatz INTEGER NOT NULL DEFAULT 0
        CHECK (zusatz IN (0, 1));  -- gehört ausdrücklich zu keinem Auftrag
    ALTER TABLE projekte_rechnung
        ADD COLUMN schritt_id INTEGER REFERENCES projekte_schritt (id) ON DELETE SET NULL;
    ALTER TABLE projekte_rechnung ADD COLUMN schluss INTEGER NOT NULL DEFAULT 0
        CHECK (schluss IN (0, 1));  -- danach kommt zu diesem Auftrag nichts mehr
    ALTER TABLE projekte_rechnung ADD COLUMN skonto INTEGER NOT NULL DEFAULT 0;  -- 1/1000 Prozent
    ALTER TABLE projekte_rechnung ADD COLUMN skonto_bis TEXT;
    -- Mit Skonto bezahlt: `betrag` und `lohn` sind das Gezahlte, der Abzug steht hier
    ALTER TABLE projekte_rechnung ADD COLUMN abzug INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE projekte_rechnung ADD COLUMN abzug_lohn INTEGER NOT NULL DEFAULT 0;
    -- Einbehalt ist ein eigener Teil derselben Rechnung mit eigenem Termin
    ALTER TABLE projekte_rechnung
        ADD COLUMN einbehalt_zu INTEGER REFERENCES projekte_rechnung (id) ON DELETE CASCADE;
    CREATE INDEX projekte_rechnung_angebot ON projekte_rechnung (angebot_id);
    CREATE INDEX projekte_rechnung_schritt ON projekte_rechnung (schritt_id);
    CREATE INDEX projekte_rechnung_einbehalt ON projekte_rechnung (einbehalt_zu);
    UPDATE projekte_rechnung SET angebot_id = (
        SELECT MIN(a.id) FROM projekte_angebot a
        WHERE a.projekt_id = projekte_rechnung.projekt_id AND a.angenommen
            AND lower(a.firma) = lower(projekte_rechnung.firma)
        GROUP BY a.projekt_id HAVING COUNT(*) = 1);

    ALTER TABLE projekte_projekt ADD COLUMN schlagwort TEXT NOT NULL DEFAULT '';  -- in Paperless
    CREATE TABLE projekte_unterlage (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        projekt_id INTEGER NOT NULL REFERENCES projekte_projekt (id) ON DELETE CASCADE,
        nr INTEGER,  -- in Paperless; leer, solange es dort noch eingelesen wird
        auftrag TEXT NOT NULL DEFAULT '',  -- Kennung des Einlesens
        fehler TEXT NOT NULL DEFAULT '',
        art TEXT NOT NULL,
        titel TEXT NOT NULL,
        absender TEXT NOT NULL,
        datum TEXT,
        gekennzeichnet INTEGER NOT NULL DEFAULT 0,  -- 1: von hier, 2: trug das Schlagwort schon
        UNIQUE (projekt_id, nr)
    );
    CREATE INDEX projekte_unterlage_nr ON projekte_unterlage (nr);
    INSERT OR IGNORE INTO projekte_unterlage (projekt_id, nr, art, titel, absender, datum)
        SELECT x.projekt_id, x.nr, x.art, COALESCE(d.titel, 'Dokument ' || x.nr),
            COALESCE(d.absender, x.firma), COALESCE(d.datum, x.datum)
        FROM (
            SELECT projekt_id, CAST(substr(link, 12) AS INTEGER) AS nr, 'rechnung' AS art, firma,
                datum, link FROM projekte_rechnung
            UNION ALL
            SELECT projekt_id, CAST(substr(link, 12) AS INTEGER), 'angebot', firma, NULL, link
                FROM projekte_angebot
        ) x LEFT JOIN dokumente_dokument d ON d.id = x.nr
        WHERE x.link GLOB '/dokumente/[1-9]*' AND substr(x.link, 12) NOT GLOB '*[^0-9]*'
            AND x.nr < 2147483648;

    CREATE TABLE projekte_eintrag (  -- Tagebuch
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        projekt_id INTEGER NOT NULL REFERENCES projekte_projekt (id) ON DELETE CASCADE,
        datum TEXT NOT NULL,
        text TEXT NOT NULL,
        mangel INTEGER NOT NULL DEFAULT 0 CHECK (mangel IN (0, 1)),
        frist TEXT,
        erledigt TEXT,
        zeit TEXT NOT NULL DEFAULT ''  -- wann abgehakt, UTC
    );
    CREATE INDEX projekte_eintrag_projekt ON projekte_eintrag (projekt_id);
    CREATE TABLE projekte_foto (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        eintrag_id INTEGER NOT NULL REFERENCES projekte_eintrag (id) ON DELETE CASCADE,
        art TEXT NOT NULL,
        inhalt BLOB NOT NULL
    );
    CREATE INDEX projekte_foto_eintrag ON projekte_foto (eintrag_id);
    """,
    # Abmelden beendet die Sitzung am Server, Gescheitertes am Sprachmodell, Wartung nach Messwert
    """
    CREATE TABLE abgemeldet (  -- Kennungen beendeter Sitzungen, ihr Cookie gilt nicht mehr
        kennung TEXT PRIMARY KEY,
        person_id INTEGER NOT NULL REFERENCES person (id) ON DELETE CASCADE
    );
    CREATE INDEX abgemeldet_person ON abgemeldet (person_id);
    -- Abgelehnt oder nie angekommen: kostet nichts und zählt nicht als Anfrage
    ALTER TABLE ki_kosten ADD COLUMN gescheitert INTEGER NOT NULL DEFAULT 0
        CHECK (gescheitert IN (0, 1));
    CREATE TABLE haus_messwert (  -- Wartung, sobald ein Wert aus Home Assistant es anzeigt
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        kennung TEXT NOT NULL,  -- in Home Assistant
        richtung TEXT NOT NULL CHECK (richtung IN ('unter', 'ueber')),
        schwelle REAL NOT NULL
    );
    """,
    # Astro: Aufnahmesitzungen
    """
    CREATE TABLE astro_aufnahme (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        objekt TEXT NOT NULL,  -- Kennung aus app/objekte.py
        tag TEXT NOT NULL,  -- der Abend, an dem die Nacht begann
        minuten INTEGER CHECK (minuten > 0),  -- Belichtung, leer: nicht notiert
        notiz TEXT NOT NULL DEFAULT ''
    );
    """,
    # Astro: Bilder aus Immich an den Aufnahmen
    """
    ALTER TABLE astro_aufnahme ADD COLUMN bild TEXT NOT NULL DEFAULT '';  -- Kennung in Immich
    CREATE TABLE astro_bild_weg (kennung TEXT PRIMARY KEY);  -- soll nicht vorgeschlagen werden
    """,
)

TAEGLICH, VOR_MIGRATION = 7, 3  # so viele Sicherungen bleiben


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

    def sichern(self, name: str, behalten: int) -> bool:
        """Vollständige Kopie nach `sicherung/`, auch während jemand schreibt. Eine vorhandene
        bleibt stehen, von denen mit demselben Wortanfang bleiben die neuesten `behalten`."""
        ordner = self.pfad.parent / "sicherung"
        ziel, halb = ordner / f"{name}.sqlite3", ordner / f"{name}.halb"
        if ziel.exists():
            return False
        ordner.mkdir(mode=0o700, exist_ok=True)
        halb.unlink(missing_ok=True)
        with self.lesen() as con, closing(sqlite3.connect(halb)) as kopie:
            con.backup(kopie)
            kopie.execute("PRAGMA journal_mode = DELETE")  # alles in einer Datei
            # Eine beschädigte Kopie darf keine gute verdrängen
            if (befund := kopie.execute("PRAGMA quick_check").fetchone()[0]) != "ok":
                raise sqlite3.DatabaseError(f"Die Datenbank ist beschädigt: {befund}")
        os.replace(halb, ziel)
        gleiche = sorted(ordner.glob(f"{name.split('-')[0]}-*.sqlite3"))
        for alt in gleiche[:-behalten]:
            alt.unlink(missing_ok=True)
        return True

    def migrieren(self) -> None:
        self.pfad.parent.mkdir(parents=True, exist_ok=True)
        with self.lesen() as con:
            con.execute("PRAGMA journal_mode = WAL")
            stand = con.execute("PRAGMA user_version").fetchone()[0]
            if stand > len(MIGRATIONEN):
                raise RuntimeError("Die Datenbank stammt aus einer neueren Version der App")
            if 0 < stand < len(MIGRATIONEN):
                self.sichern(f"vor-{date.today()}-stand-{stand:03d}", VOR_MIGRATION)
            for nr, skript in enumerate(MIGRATIONEN[stand:], stand + 1):
                con.executescript(f"BEGIN IMMEDIATE;{skript};PRAGMA user_version = {nr};COMMIT;")
