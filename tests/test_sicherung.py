"""Sicherung der Datenbank, Migration eines alten Stands und gleichzeitiges Schreiben."""

import sqlite3
import threading
from datetime import datetime

import pytest

from app import db as modul
from app import melder
from app.config import TZ
from app.db import MIGRATIONEN, Datenbank


@pytest.fixture
def alt(tmp_path, monkeypatch):
    """Eine Datenbank mit Stand 2, wie sie vor den Bereichen im Betrieb war."""
    db = Datenbank(tmp_path / "zuhause.sqlite3")
    with monkeypatch.context() as m:
        m.setattr(modul, "MIGRATIONEN", MIGRATIONEN[:2])
        db.migrieren()
    with db.schreiben() as con:
        con.execute("INSERT INTO person VALUES (1, 'Alex', 'alex', 'h', 1, 's')")
        con.execute("INSERT INTO person VALUES (4, 'Kim', 'kim', 'h', 0, 't')")
        con.execute("INSERT INTO link VALUES (1, 'Router', 'http://x.example', 'netz', 1)")
        con.execute("INSERT INTO einstellung VALUES ('bereiche', '[\"astro\"]')")
        con.execute("INSERT INTO verbindung VALUES ('immich', 'http://i.example', 'geheim')")
    return db


def _bestand(pfad) -> tuple:
    con = sqlite3.connect(pfad)
    try:
        tabellen = ("person", "link", "einstellung", "verbindung")
        zeilen = [con.execute(f"SELECT * FROM {t}").fetchall() for t in tabellen]  # noqa: S608
        return con.execute("PRAGMA user_version").fetchone()[0], zeilen
    finally:
        con.close()


def _kopien(db, anfang: str) -> list:
    return sorted((db.pfad.parent / "sicherung").glob(f"{anfang}-*.sqlite3"))


def test_migration_von_stand_2(alt):
    stand, vorher = _bestand(alt.pfad)
    assert stand == 2
    alt.migrieren()
    assert _bestand(alt.pfad) == (len(MIGRATIONEN), vorher)
    with alt.lesen() as con:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
    (kopie,) = _kopien(alt, "vor")
    assert _bestand(kopie) == (2, vorher)
    alt.migrieren()  # nichts mehr zu tun, keine weitere Kopie
    assert len(_kopien(alt, "vor")) == 1


def test_neue_datenbank_braucht_keine_kopie(tmp_path):
    db = Datenbank(tmp_path / "x.sqlite3")
    db.migrieren()
    assert not (tmp_path / "sicherung").exists()


def test_abbruch_mitten_in_der_migration(alt, monkeypatch):
    _, vorher = _bestand(alt.pfad)
    kaputt = "CREATE TABLE halb (id INTEGER); DELETE FROM person; INSERT INTO gibtsnicht VALUES (1)"
    with monkeypatch.context() as m:
        m.setattr(modul, "MIGRATIONEN", (*MIGRATIONEN[:4], kaputt))
        for _ in range(2):  # auch der nächste Start scheitert, ohne etwas zu verlieren
            with pytest.raises(sqlite3.OperationalError):
                alt.migrieren()
            assert _bestand(alt.pfad) == (4, vorher)
    with alt.lesen() as con:
        assert not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'halb'").fetchone()
    alt.migrieren()
    assert _bestand(alt.pfad) == (len(MIGRATIONEN), vorher)
    assert _bestand(_kopien(alt, "vor")[0])[0] == 2


def test_taegliche_kopie_behaelt_sieben(app, leer):
    db = app.state.db
    for tag in range(1, 11):
        melder.sichern(app.state, datetime(2027, 3, tag, 4, tzinfo=TZ))
    kopien = [k.stem for k in _kopien(db, "tag") if k.stem.startswith("tag-2027")]
    assert kopien == [f"tag-2027-03-{t:02d}" for t in range(4, 11)]
    assert not db.sichern("tag-2027-03-10", 7)  # am selben Tag nur einmal
    assert not list((db.pfad.parent / "sicherung").glob("*.halb"))


def test_kopie_enthaelt_auch_was_noch_im_protokoll_steht(alt):
    with alt.lesen(), alt.schreiben() as con:  # der offene Leser verhindert das Aufräumen
        con.execute("INSERT INTO einstellung VALUES ('neu', '1')")
        alt.sichern("tag-ohne", 7)  # sieht nur Abgeschlossenes
    alt.sichern("tag-mit", 7)
    ohne, mit = (len(_bestand(k)[1][2]) for k in reversed(_kopien(alt, "tag")))
    assert (ohne, mit) == (1, 2)


def test_beschaedigte_datenbank_verdraengt_keine_gute_kopie(app, leer, monkeypatch, caplog):
    def kaputt(*_):
        raise sqlite3.DatabaseError("beschädigt")

    melder.sichern(app.state, datetime(2027, 3, 1, tzinfo=TZ))
    monkeypatch.setattr(sqlite3, "connect", kaputt)
    melder.sichern(app.state, datetime(2027, 3, 2, tzinfo=TZ))
    assert "Sicherung der Datenbank ist fehlgeschlagen" in caplog.text
    assert _kopien(app.state.db, "tag-2027")


def test_gleichzeitig_schreiben(alt):
    alt.migrieren()

    def zaehlen():
        for _ in range(20):
            with alt.schreiben() as con:
                n = con.execute("SELECT wert FROM einstellung WHERE schluessel = 'n'").fetchone()
                wert = str(int(n["wert"]) + 1 if n else 1)
                con.execute("INSERT OR REPLACE INTO einstellung VALUES ('n', ?)", (wert,))

    faeden = [threading.Thread(target=zaehlen) for _ in range(6)]
    for f in faeden:
        f.start()
    for f in faeden:
        f.join()
    with alt.lesen() as con:
        n = con.execute("SELECT wert FROM einstellung WHERE schluessel = 'n'").fetchone()
    assert n["wert"] == "120"
