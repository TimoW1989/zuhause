"""Einstellungen, Bereiche, Verbindungen und Links in der Datenbank."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from app.astro import TELESKOPE, Ort
from app.geheim import entschluesseln, verschluesseln

NAME_MAX = 40
SYMBOLE = {
    "haus": "Haus",
    "foto": "Fotos",
    "dokument": "Dokumente",
    "korb": "Einkauf",
    "kalender": "Kalender",
    "netz": "WLAN und Router",
    "puls": "Überwachung",
    "euro": "Geld",
    "auto": "Auto",
    "stern": "Sonstiges",
}


class EingabeFehler(ValueError):
    """Meldung für die Oberfläche."""


@dataclass(frozen=True)
class Bereich:
    kennung: str
    name: str
    text: str
    dienst: str | None = None  # nutzt diese Verbindung
    symbol: str = ""  # mit eigener Seite `/<kennung>` und Menüpunkt
    # „oben“ (gleich nach „Zu tun“), „links“ oder „rechts“: Platz auf der Startseite,
    # die Kachel lädt `/teile/<kennung>`
    kachel: str = ""
    takt: str = "15m"  # so oft lädt die Kachel neu
    auch: str | None = None  # nutzt zusätzlich diese Verbindung


# Die Reihenfolge gilt auch für Menü und Startseite
BEREICHE = (
    Bereich("termine", "Müllabfuhr und Termine", "Kalender aus Home Assistant", "homeassistant"),
    Bereich(
        "haushalt",
        "Haushalt",
        "Putzen, Wartung, Auto, Geräte und die Einkaufsliste aus Home Assistant",
        "homeassistant",  # nur für Einkaufsliste und Nachricht, der Rest geht ohne
        symbol="besen",
        kachel="oben",
    ),
    Bereich(
        "essen",
        "Essen",
        "Wochenplan, Rezepte und der Einkauf daraus; ein Sprachmodell ist möglich, nicht nötig",
        "homeassistant",  # nur für die Einkaufsliste
        symbol="topf",
        kachel="oben",
        auch="sprachmodell",
    ),
    Bereich("finanzen", "Finanzen", "was frei bleibt, Verträge, Budget und Kredit", symbol="euro"),
    Bereich(
        "dokumente",
        "Dokumente",
        "neue Post aus Paperless einordnen, Fristen und die Steuermappe",
        "paperless",
        symbol="dokument",
        kachel="rechts",
    ),
    Bereich(
        "projekte",
        "Projekte",
        "Vorhaben am Haus mit Schritten, Angeboten, Kosten und Gewährleistung",
        symbol="werkzeug",
    ),
    Bereich(
        "lernen",
        "Lernen",
        "zehn Minuten am Tag, Themen frei wählbar; ein Sprachmodell ist möglich, aber nicht nötig",
        "sprachmodell",
        symbol="buch",
        kachel="rechts",
    ),
    Bereich(
        "astro",
        "Astro",
        "ob sich die Nacht zum Fotografieren lohnt",
        symbol="stern",
        kachel="links",
        takt="30m",
    ),
    Bereich(
        "energie",
        "Energie",
        "Solaranlage, Akku und Netz auf einen Blick",
        "homeassistant",
        kachel="rechts",
        takt="30s",
    ),
    Bereich("foto", "Foto des Tages", "eine Erinnerung aus Immich", "immich"),
)


@dataclass(frozen=True)
class Verbindung:
    dienst: str
    adresse: str
    schluessel: str = field(repr=False)


@dataclass(frozen=True)
class Link:
    id: int
    name: str
    adresse: str
    symbol: str


def lesen(con: sqlite3.Connection, schluessel: str, vorgabe=None):
    z = con.execute("SELECT wert FROM einstellung WHERE schluessel = ?", (schluessel,)).fetchone()
    return json.loads(z["wert"]) if z else vorgabe


def verbundene(con: sqlite3.Connection) -> set[str]:
    return {z["dienst"] for z in con.execute("SELECT dienst FROM verbindung")}


def startwahl(con: sqlite3.Connection, pid: int) -> dict:
    """Was jede Person für sich wählt: Bereiche unten am Handy und ausgeblendete Kacheln."""
    return {"unten": [], "aus": []} | (lesen(con, f"start_{pid}") or {})


def setzen(con: sqlite3.Connection, schluessel: str, wert) -> None:
    con.execute(
        "INSERT INTO einstellung VALUES (?, ?)"
        " ON CONFLICT (schluessel) DO UPDATE SET wert = excluded.wert",
        (schluessel, json.dumps(wert, ensure_ascii=False)),
    )


def alle_bereiche(bausteine) -> tuple[Bereich, ...]:
    return (*(Bereich(b.kennung, b.name, b.text, b.dienst) for b in bausteine), *BEREICHE)


def aktive_bereiche(con: sqlite3.Connection, bereiche: tuple[Bereich, ...]) -> list[str]:
    an = lesen(con, "bereiche", [])
    return [b.kennung for b in bereiche if b.kennung in an]


def adresse_pruefen(
    roh: str, sonst: str = "Der Link muss mit https:// oder http:// beginnen."
) -> str:
    """`sonst` ist die Meldung, wenn es keine Adresse ist."""
    adresse = roh.strip()
    if adresse and "://" not in adresse:
        adresse = f"http://{adresse}"
    try:
        teile = urlsplit(adresse)
        _ = teile.port  # wirft bei unsinnigem Port
    except ValueError:
        teile = None
    if (
        teile is None
        or teile.scheme not in ("http", "https")
        or not teile.hostname
        or teile.username is not None
        or any(z.isspace() for z in adresse)
        or len(adresse) > 500
    ):
        raise EingabeFehler(sonst)
    return adresse


# --- Astro -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Astro:
    ort: Ort | None = None
    teleskop: str = "seestar-s50"  # oder „eigenes“, dann gilt `feld`
    feld: tuple[float, float] = (2.0, 1.5)
    handy: str = ""  # leer: keine Nachrichten
    ab: int = 70
    kachel_ab: int = 40  # darunter fehlt die Kachel auf der Startseite, 0: immer zeigen
    album: str = ""  # Kennung in Immich, leer: keine Bilder übernehmen

    @property
    def name(self) -> str:
        return TELESKOPE[self.teleskop][0] if self.teleskop in TELESKOPE else "dein Teleskop"

    @property
    def bildfeld(self) -> tuple[float, float]:
        return TELESKOPE[self.teleskop][1:] if self.teleskop in TELESKOPE else self.feld


def astro(con: sqlite3.Connection) -> Astro:
    w = lesen(con, "astro", {})
    ort, feld = w.pop("ort", None), w.pop("feld", Astro.feld)
    kante = tuple(w.pop("horizont", ()))
    return Astro(ort=Ort(*ort, kante) if ort else None, feld=tuple(feld), **w)


def astro_setzen(con: sqlite3.Connection, a: Astro) -> None:
    ort = [a.ort.breite, a.ort.laenge] if a.ort else None
    kante = a.ort.horizont if a.ort else ()
    setzen(con, "astro", {**vars(a), "ort": ort, "horizont": kante})


def grad(roh: str, name: str, von: float, bis: float) -> float:
    try:
        wert = float(roh.strip().replace(",", "."))
    except ValueError:
        wert = float("nan")
    if not von <= wert <= bis:
        raise EingabeFehler(f"{name}: Bitte eine Zahl zwischen {von:g} und {bis:g} eingeben.")
    return wert


# --- Verbindungen ------------------------------------------------------------------------------


def verbindung(con: sqlite3.Connection, dienst: str, secret_key: str) -> Verbindung | None:
    z = con.execute("SELECT * FROM verbindung WHERE dienst = ?", (dienst,)).fetchone()
    if z is None:
        return None
    klar = entschluesseln(z["schluessel"], secret_key, dienst)
    return Verbindung(dienst, z["adresse"], klar) if klar else None


def verbindung_pruefen(alt: Verbindung | None, dienst: str, adresse: str, schluessel: str):
    """Baut eine Verbindung aus der Eingabe. Ohne neuen Schlüssel gilt der gespeicherte weiter,
    aber nur für dieselbe Adresse: Sonst bekäme ein fremder Server den alten Schlüssel."""
    beispiel = "Bitte eine Adresse wie http://server.example:8123 eingeben."
    adresse = adresse_pruefen(adresse, beispiel).split("?")[0].split("#")[0].rstrip("/")
    schluessel = schluessel.strip()
    if not schluessel:
        if alt is None:
            raise EingabeFehler("Bitte den Schlüssel eingeben.")
        if alt.adresse != adresse:
            raise EingabeFehler("Bei einer neuen Adresse bitte auch den Schlüssel neu eingeben.")
        schluessel = alt.schluessel
    if not schluessel.isascii() or not schluessel.isprintable() or " " in schluessel:
        raise EingabeFehler("Der Schlüssel enthält Zeichen, die dort nicht vorkommen.")
    return Verbindung(dienst, adresse, schluessel)


def verbindung_speichern(con: sqlite3.Connection, v: Verbindung, secret_key: str) -> None:
    con.execute(
        "INSERT OR REPLACE INTO verbindung VALUES (?, ?, ?)",
        (v.dienst, v.adresse, verschluesseln(v.schluessel, secret_key, v.dienst)),
    )


def verbindung_trennen(con: sqlite3.Connection, dienst: str) -> None:
    con.execute("DELETE FROM verbindung WHERE dienst = ?", (dienst,))


# --- Links -------------------------------------------------------------------------------------


def links(con: sqlite3.Connection) -> list[Link]:
    zeilen = con.execute("SELECT id, name, adresse, symbol FROM link ORDER BY reihenfolge, id")
    return [Link(**z) for z in zeilen]


def link_speichern(
    con: sqlite3.Connection, lid: int | None, name: str, adresse: str, symbol: str
) -> None:
    name = " ".join(name.split())
    if not name:
        raise EingabeFehler("Bitte einen Namen eingeben.")
    if len(name) > NAME_MAX:
        raise EingabeFehler(f"Der Name darf höchstens {NAME_MAX} Zeichen haben.")
    if symbol not in SYMBOLE:
        raise EingabeFehler("Bitte ein Symbol wählen.")
    werte = (name, adresse_pruefen(adresse), symbol)
    if lid is None:
        con.execute(
            "INSERT INTO link (name, adresse, symbol, reihenfolge)"
            " SELECT ?, ?, ?, COALESCE(MAX(reihenfolge), 0) + 1 FROM link",
            werte,
        )
    else:
        con.execute("UPDATE link SET name = ?, adresse = ?, symbol = ? WHERE id = ?", (*werte, lid))


def link_nach_vorn(con: sqlite3.Connection, lid: int) -> None:
    ids = [x.id for x in links(con)]
    if lid in ids and (i := ids.index(lid)):
        ids[i - 1], ids[i] = ids[i], ids[i - 1]
        con.executemany("UPDATE link SET reihenfolge = ? WHERE id = ?", list(enumerate(ids, 1)))


def link_entfernen(con: sqlite3.Connection, lid: int) -> None:
    con.execute("DELETE FROM link WHERE id = ?", (lid,))
