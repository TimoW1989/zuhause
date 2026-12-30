"""Finanzen in der Datenbank, dazu was ansteht und was die Suche findet.

Startseite und Suche liegen vor dem zweiten Schloss (app/schutz.py): Von hier gehen dorthin nur
Namen und Tage, nie Beträge.
"""

from __future__ import annotations

import csv
import io
import sqlite3
from collections.abc import Collection, Mapping
from datetime import UTC, date, datetime

from app import anstehend, suche
from app.einstellungen import EingabeFehler, adresse_pruefen
from app.finanzen_rechnen import (
    FRISTEN,
    RHYTHMEN,
    Kredit,
    Posten,
    Ziel,
    naechste_zahlung,
    plus_monate,
    pruefen_faellig,
    rest_am,
    tilgungsplan,
)
from app.geld import betrag, eingabe, monatsende, prozent
from app.web import sicheres_ziel

GRUPPEN = {
    "wohnen": "Wohnen",
    "versicherung": "Versicherung",
    "mobilitaet": "Mobilität",
    "freizeit": "Freizeit",
    "sonstiges": "Sonstiges",
}
# Veränderliche Ausgaben: Essen kommt dazu, Versicherungen sind immer Verträge
BUDGETGRUPPEN = {
    "lebensmittel": "Lebensmittel",
    "wohnen": "Haushalt",
    "mobilitaet": "Mobilität",
    "freizeit": "Freizeit",
    "sonstiges": "Sonstiges",
}
VERLAENGERUNGEN = {
    "12": "verlängert sich um 1 Jahr",
    "24": "verlängert sich um 2 Jahre",
    "6": "verlängert sich um 6 Monate",
    "3": "verlängert sich um 3 Monate",
    "1": "läuft monatlich weiter",
    "0": "endet dann von selbst",
}
NAME_MAX = 80
MONATSNAMEN = [
    "Januar",
    "Februar",
    "März",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Dezember",
]


def tag_text(tag: date) -> str:
    return f"{tag.day}. {MONATSNAMEN[tag.month - 1]} {tag.year}"


def tag_kurz(tag: date, heute: date) -> str:
    """Ohne Jahr, solange klar ist, welches gemeint ist."""
    text = tag_text(tag)
    return text[:-5] if 0 <= (tag - heute).days < 330 else text


def monat_text(tag: date) -> str:
    return f"{MONATSNAMEN[tag.month - 1]} {tag.year}"


# --- Eingaben ----------------------------------------------------------------------------------


def _text(roh: str, name: str, hoechstens: int = NAME_MAX, pflicht: bool = False) -> str:
    text = " ".join(roh.split())
    if pflicht and not text:
        raise EingabeFehler(f"{name}: Bitte ausfüllen.")
    if len(text) > hoechstens:
        raise EingabeFehler(f"{name}: Höchstens {hoechstens} Zeichen.")
    return text


def tag(roh: str, name: str) -> date:
    try:
        wert = date.fromisoformat(roh.strip())
    except ValueError:
        raise EingabeFehler(f"{name}: Bitte ein Datum eingeben.") from None
    if not 1990 <= wert.year <= 2100:
        raise EingabeFehler(f"{name}: Bitte ein Jahr zwischen 1990 und 2100 eingeben.")
    return wert


def _tag_oder_leer(roh: str, name: str) -> date | None:
    return tag(roh, name) if roh.strip() else None


def _wahl(roh: str, name: str, erlaubt: Mapping) -> str:
    if roh not in erlaubt:
        raise EingabeFehler(f"{name}: Bitte aus der Liste wählen.")
    return roh


def _dokument(roh: str) -> str:
    text = roh.strip()
    if text != "/" and sicheres_ziel(text) == text and len(text) <= 500:
        return text  # eine Seite in „Zuhause“
    return adresse_pruefen(text) if text else ""


# --- Einnahmen und Verträge ----------------------------------------------------------------------


def _iso(tag: date | None) -> str | None:
    return tag.isoformat() if tag else None


def _datum(text: str | None) -> date | None:
    return date.fromisoformat(text) if text else None


def _posten(z: sqlite3.Row) -> Posten:
    tage = {k: _datum(z[k]) for k in ("naechste", "stand", "ende", "behalten")}
    wahr = {k: bool(z[k]) for k in ("einnahme", "gekuendigt")}
    return Posten(**{**dict(z), **tage, **wahr})


def posten(con: sqlite3.Connection) -> list[Posten]:
    alle = con.execute("SELECT * FROM finanz_posten")
    return sorted(map(_posten, alle), key=lambda p: (p.name.casefold(), p.id))


def posten_holen(con: sqlite3.Connection, nr: int) -> Posten | None:
    z = con.execute("SELECT * FROM finanz_posten WHERE id = ?", (nr,)).fetchone()
    return _posten(z) if z else None


def posten_pruefen(f: Mapping[str, str], heute: date, alt: Posten | None = None) -> Posten:
    """Baut einen Posten aus dem Formular."""
    einnahme = _wahl(f.get("art", ""), "Art", {"einnahme": 1, "ausgabe": 1}) == "einnahme"
    ende = _tag_oder_leer(f.get("ende", ""), "Vertragsende")
    rhythmus = _wahl(f.get("rhythmus", ""), "Rhythmus", RHYTHMEN)
    naechste, stand = tag(f.get("naechste", ""), "Nächste Zahlung"), heute
    if alt and naechste == (naechste_zahlung(alt, heute) or alt.naechste):
        # Unverändert: beim alten Tag bleiben, sonst würde aus dem 31. für immer der 28.
        naechste, stand = alt.naechste, alt.stand
        if rhythmus != alt.rhythmus:
            naechste, stand = naechste_zahlung(alt, heute) or alt.naechste, heute
    return Posten(
        id=alt.id if alt else None,
        name=_text(f.get("name", ""), "Name", pflicht=True),
        einnahme=einnahme,
        betrag=betrag(f.get("betrag", "")),
        rhythmus=rhythmus,
        naechste=naechste,
        stand=stand,
        gruppe=_wahl(f.get("gruppe") or "sonstiges", "Gruppe", GRUPPEN),
        anbieter=_text(f.get("anbieter", ""), "Anbieter"),
        ende=ende,
        frist=_wahl(f.get("frist", ""), "Kündigungsfrist", FRISTEN),
        verlaengerung=int(_wahl(f.get("verlaengerung") or "12", "Verlängerung", VERLAENGERUNGEN)),
        gekuendigt=bool(alt and alt.gekuendigt and ende),
        behalten=alt.behalten if alt else None,
        notiz=_text(f.get("notiz", ""), "Notiz", 500),
        dokument=_dokument(f.get("dokument", "")),
    )


def posten_formular(p: Posten, heute: date) -> dict[str, str]:
    return {
        "art": "einnahme" if p.einnahme else "ausgabe",
        "name": p.name,
        "betrag": eingabe(p.betrag),
        "rhythmus": p.rhythmus,
        "naechste": (naechste_zahlung(p, heute) or p.naechste).isoformat(),
        "gruppe": p.gruppe,
        "anbieter": p.anbieter,
        "ende": _iso(p.ende) or "",
        "frist": p.frist,
        "verlaengerung": str(p.verlaengerung),
        "notiz": p.notiz,
        "dokument": p.dokument,
    }


def _speichern(con: sqlite3.Connection, tabelle: str, werte: dict) -> int:
    """Neu ohne `id`, sonst ändern. Tabelle und Spalten kommen nie aus einer Eingabe."""
    nr = werte.pop("id")
    werte = {k: _iso(w) if isinstance(w, date) else w for k, w in werte.items()}
    if nr is None:
        spalten, platz = ", ".join(werte), ", ".join("?" * len(werte))
        sql = f"INSERT INTO {tabelle} ({spalten}) VALUES ({platz})"  # noqa: S608
        return con.execute(sql, tuple(werte.values())).lastrowid
    paare = ", ".join(f"{k} = ?" for k in werte)
    sql = f"UPDATE {tabelle} SET {paare} WHERE id = ?"  # noqa: S608
    con.execute(sql, (*werte.values(), nr))
    return nr


def posten_speichern(con: sqlite3.Connection, p: Posten) -> int:
    return _speichern(con, "finanz_posten", dict(vars(p)))


def posten_entfernen(con: sqlite3.Connection, nr: int) -> None:
    con.execute("DELETE FROM finanz_posten WHERE id = ?", (nr,))


# --- Budget ------------------------------------------------------------------------------------


def budgets(con: sqlite3.Connection) -> dict[str, int]:
    gespeichert = dict(con.execute("SELECT gruppe, betrag FROM finanz_budget").fetchall())
    return {g: gespeichert.get(g, 0) for g in BUDGETGRUPPEN}


def budgets_setzen(con: sqlite3.Connection, werte: Mapping[str, int]) -> None:
    con.executemany(
        "INSERT INTO finanz_budget VALUES (?, ?)"
        " ON CONFLICT (gruppe) DO UPDATE SET betrag = excluded.betrag",
        [(g, w) for g, w in werte.items() if g in BUDGETGRUPPEN],
    )


def ausgabe_eintragen(con: sqlite3.Connection, f: Mapping[str, str], heute: date) -> dict:
    am = _tag_oder_leer(f.get("tag", ""), "Tag") or heute
    if am > heute:
        raise EingabeFehler("Tag: Bitte heute oder früher. Geplantes gehört zu den Verträgen.")
    a = {
        "id": None,
        "tag": am,
        "gruppe": _wahl(f.get("gruppe", ""), "Gruppe", BUDGETGRUPPEN),
        "betrag": betrag(f.get("betrag", "")),
        "notiz": _text(f.get("notiz", ""), "Notiz"),
    }
    _speichern(con, "finanz_ausgabe", dict(a))
    return a


def ausgaben(con: sqlite3.Connection, monat: date) -> list[dict]:
    zeilen = con.execute(
        "SELECT * FROM finanz_ausgabe WHERE tag BETWEEN ? AND ? ORDER BY tag DESC, id DESC",
        (monat.replace(day=1).isoformat(), monatsende(monat).isoformat()),
    )
    return [{**dict(z), "tag": _datum(z["tag"])} for z in zeilen]


def ausgabe_entfernen(con: sqlite3.Connection, nr: int) -> None:
    con.execute("DELETE FROM finanz_ausgabe WHERE id = ?", (nr,))


def budgetstand(con: sqlite3.Connection, monat: date) -> list[dict]:
    """Je Gruppe Budget, ausgegeben und Rest."""
    aus = dict.fromkeys(BUDGETGRUPPEN, 0)
    for a in ausgaben(con, monat):
        aus[a["gruppe"]] += a["betrag"]
    return [
        {"kennung": g, "name": BUDGETGRUPPEN[g], "budget": b, "aus": aus[g], "rest": b - aus[g]}
        for g, b in budgets(con).items()
    ]


# --- Sparziele ---------------------------------------------------------------------------------


def ziele(con: sqlite3.Connection) -> list[Ziel]:
    alle = con.execute("SELECT * FROM finanz_ziel ORDER BY id")
    return [Ziel(**{**dict(z), "bis": _datum(z["bis"])}) for z in alle]


def ziel_pruefen(
    f: Mapping[str, str], alt: Ziel | None = None, projekte: Mapping[str, str] | None = None
) -> Ziel:
    if f.get("projekt"):
        # Betrag und Jahr gehören dem Projekt. Der eine Cent steht nur da, weil die Spalte einen
        # Wert verlangt, gezeigt und gerechnet wird er nie.
        return Ziel(
            id=alt.id if alt else None,
            name=_text(f.get("name", ""), "Name", pflicht=True),
            betrag=1,
            notiz=_text(f.get("notiz", ""), "Notiz", 500),
            projekt_id=int(_wahl(f["projekt"], "Vorhaben", projekte or {})),
        )
    laufzeit = f.get("laufzeit", "").strip()
    if laufzeit and not (laufzeit.isdecimal() and 1 <= int(laufzeit) <= 480):
        raise EingabeFehler("Laufzeit: Bitte Monate zwischen 1 und 480 eingeben.")
    return Ziel(
        id=alt.id if alt else None,
        name=_text(f.get("name", ""), "Name", pflicht=True),
        betrag=betrag(f.get("betrag", ""), "Zielbetrag"),
        vorhanden=betrag(f.get("vorhanden", ""), "Vorhanden", leer=0, null=True),
        bis=_tag_oder_leer(f.get("bis", ""), "Bis wann"),
        foerderung=betrag(f.get("foerderung", ""), "Förderung", leer=0, null=True),
        zins=prozent(f.get("zins", "").strip() or "0"),
        laufzeit=int(laufzeit or 0),
        notiz=_text(f.get("notiz", ""), "Notiz", 500),
    )


def ziel_speichern(con: sqlite3.Connection, z: Ziel) -> int:
    return _speichern(con, "finanz_ziel", dict(vars(z)))


def ziel_entfernen(con: sqlite3.Connection, nr: int) -> None:
    con.execute("DELETE FROM finanz_ziel WHERE id = ?", (nr,))


def ziel_einzahlen(con: sqlite3.Connection, z: Ziel, wert: int) -> None:
    if z.vorhanden + wert < 0:
        raise EingabeFehler("So viel ist noch nicht gespart.")
    con.execute("UPDATE finanz_ziel SET vorhanden = vorhanden + ? WHERE id = ?", (wert, z.id))


# --- Kredit ------------------------------------------------------------------------------------


def kredite(con: sqlite3.Connection) -> list[Kredit]:
    alle = con.execute("SELECT * FROM finanz_kredit ORDER BY id")
    return [
        Kredit(
            **{
                **dict(z),
                "stand": _datum(z["stand"]),
                "bindung": _datum(z["bindung"]),
                "geregelt": bool(z["geregelt"]),
            }
        )
        for z in alle
    ]


def kredit_pruefen(
    f: Mapping[str, str],
    heute: date,
    alt: Kredit | None = None,
    projekte: Mapping[str, str] | None = None,
) -> Kredit:
    projekt = alt.projekt_id if alt else None
    if "projekt" in f:
        projekt = int(_wahl(f["projekt"], "Vorhaben", projekte or {})) if f["projekt"] else None
    stand = tag(f.get("stand", ""), "Stand vom")
    if stand > heute:
        raise EingabeFehler("Stand vom: Bitte heute oder früher.")
    bindung = _tag_oder_leer(f.get("bindung", ""), "Zinsbindung")
    return Kredit(
        id=alt.id if alt else None,
        name=_text(f.get("name", ""), "Name", pflicht=True),
        rest=betrag(f.get("rest", ""), "Restschuld", null=True),
        stand=stand,
        zins=prozent(f.get("zins", "")),
        rate=betrag(f.get("rate", ""), "Monatsrate"),
        bindung=bindung,
        sonder=betrag(f.get("sonder", ""), "Sondertilgung", leer=0, null=True),
        geregelt=bool(alt and alt.geregelt and alt.bindung == bindung),
        projekt_id=projekt,
    )


def kredit_speichern(con: sqlite3.Connection, k: Kredit) -> int:
    return _speichern(con, "finanz_kredit", dict(vars(k)))


def kredit_entfernen(con: sqlite3.Connection, nr: int) -> None:
    con.execute("DELETE FROM finanz_kredit WHERE id = ?", (nr,))


def restschuld(con: sqlite3.Connection, heute: date) -> int:
    return sum(rest_am(k, tilgungsplan(k), heute) for k in kredite(con))


# --- Vermögen ----------------------------------------------------------------------------------


def konten(con: sqlite3.Connection) -> list[dict]:
    """Jedes Konto mit seinem neuesten Stand (`tag` ist `None`, solange keiner da ist)."""
    zeilen = con.execute(
        "SELECT k.id, k.name, k.zaehlt, s.tag, s.betrag, s.zeit FROM finanz_konto k"
        " LEFT JOIN finanz_kontostand s ON s.konto = k.id AND s.tag ="
        " (SELECT MAX(tag) FROM finanz_kontostand WHERE konto = k.id) ORDER BY k.id"
    )
    return [{**dict(z), "tag": _datum(z["tag"]), "betrag": z["betrag"] or 0} for z in zeilen]


def konto_anlegen(
    con: sqlite3.Connection, name: str, stand: int, am: date, zaehlt: bool = False
) -> None:
    cur = con.execute(
        "INSERT INTO finanz_konto (name, zaehlt) VALUES (?, ?)",
        (_text(name, "Name", pflicht=True), zaehlt),
    )
    staende_setzen(con, am, {cur.lastrowid: stand})


def konto_entfernen(con: sqlite3.Connection, nr: int) -> None:
    con.execute("DELETE FROM finanz_konto WHERE id = ?", (nr,))


def staende_setzen(con: sqlite3.Connection, am: date, werte: Mapping[int, int]) -> None:
    """`zeit` sagt am selben Tag, ob eine Zahlung vor oder nach diesem Stand kam."""
    zeit = datetime.now(UTC).isoformat(timespec="microseconds")
    con.executemany(
        "INSERT INTO finanz_kontostand (konto, tag, betrag, zeit) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (konto, tag) DO UPDATE SET betrag = excluded.betrag, zeit = excluded.zeit",
        [(konto, am.isoformat(), wert, zeit) for konto, wert in werte.items()],
    )


def konten_zaehlen(con: sqlite3.Connection, nummern: Collection[int]) -> None:
    """Welche Konten für Vorhaben zählen."""
    for k in konten(con):
        con.execute(
            "UPDATE finanz_konto SET zaehlt = ? WHERE id = ?", (k["id"] in nummern, k["id"])
        )


def verlauf(con: sqlite3.Connection) -> list[tuple[date, int]]:
    """Summe aller Konten an jedem Tag mit einer Angabe; fehlende Konten behalten ihren Stand."""
    stand: dict[int, int] = {}
    summen: dict[date, int] = {}
    for z in con.execute("SELECT * FROM finanz_kontostand ORDER BY tag"):
        stand[z["konto"]] = z["betrag"]
        summen[_datum(z["tag"])] = sum(stand.values())
    return list(summen.items())


# --- Export ------------------------------------------------------------------------------------


def _zelle(wert) -> str:
    text = "" if wert is None else str(wert)
    # Eine Tabelle soll Text nie als Formel ausführen
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t") else text


def _csv(kopf: list[str], zeilen) -> bytes:
    puffer = io.StringIO()
    w = csv.writer(puffer, delimiter=";", lineterminator="\r\n")
    w.writerow(kopf)
    w.writerows(zeilen)
    return puffer.getvalue().encode("utf-8-sig")  # so erkennt Excel die Umlaute


def _datum_de(tag: date | None) -> str:
    return f"{tag:%d.%m.%Y}" if tag else ""


def export(con: sqlite3.Connection, was: str, heute: date) -> bytes | None:
    if was == "vertraege":
        kopf = "Art Name Betrag Rhythmus Nächste Gruppe Anbieter Ende Frist Verlängerung"
        return _csv(
            [*kopf.split(), "Gekündigt", "Notiz", "Dokument"],
            [
                [
                    "Einnahme" if p.einnahme else "Ausgabe",
                    _zelle(p.name),
                    eingabe(p.betrag),
                    RHYTHMEN[p.rhythmus][0],
                    _datum_de(naechste_zahlung(p, heute) or p.naechste),
                    "" if p.einnahme else GRUPPEN[p.gruppe],
                    _zelle(p.anbieter),
                    _datum_de(p.ende),
                    FRISTEN[p.frist] if p.frist else "",
                    VERLAENGERUNGEN[str(p.verlaengerung)] if p.ende else "",
                    "ja" if p.gekuendigt else "",
                    _zelle(p.notiz),
                    _zelle(p.dokument),
                ]
                for p in posten(con)
            ],
        )
    if was == "ausgaben":
        alle = con.execute("SELECT * FROM finanz_ausgabe ORDER BY tag, id")
        return _csv(
            ["Tag", "Gruppe", "Betrag", "Notiz"],
            [
                [
                    _datum_de(_datum(z["tag"])),
                    BUDGETGRUPPEN[z["gruppe"]],
                    eingabe(z["betrag"]),
                    _zelle(z["notiz"]),
                ]
                for z in alle
            ],
        )
    if was == "konten":
        alle = con.execute(
            "SELECT s.tag, k.name, s.betrag FROM finanz_kontostand s"
            " JOIN finanz_konto k ON k.id = s.konto ORDER BY s.tag, k.id"
        )
        return _csv(
            ["Tag", "Konto", "Stand"],
            [[_datum_de(_datum(t)), _zelle(n), eingabe(b)] for t, n, b in alle],
        )
    return None


# --- Startseite und Suche: ohne Beträge -----------------------------------------------------------


def steht_an(con: sqlite3.Connection, heute: date) -> list[anstehend.Punkt]:
    punkte = []
    for p in posten(con):
        if faellig := pruefen_faellig(p, heute):
            am, anlass = faellig
            endet = anlass == "endet"
            punkte.append(
                anstehend.Punkt(
                    am,
                    f"{p.name}: {'Vertrag läuft aus' if endet else 'Kündigen oder behalten?'}",
                    f"{'am' if endet else 'kündbar bis'} {tag_text(am)}",
                    f"/finanzen/vertraege/{p.id}",
                    "euro",
                )
            )
    for k in kredite(con):
        if k.bindung and not k.geregelt and heute <= k.bindung <= plus_monate(heute, 12):
            text = f"am {tag_text(k.bindung)}, jetzt Angebote für den Anschluss einholen"
            titel = f"{k.name}: Zinsbindung endet"
            punkte.append(anstehend.Punkt(k.bindung, titel, text, "/finanzen/kredit", "euro"))
    staende = [k["tag"] for k in konten(con) if k["tag"]]
    if staende and (am := plus_monate(max(staende), 3)) <= heute:
        punkte.append(
            anstehend.Punkt(
                # der Tag heute, sonst wäre die Erinnerung sofort überfällig
                heute,
                "Kontostände aktualisieren",
                f"zuletzt am {tag_text(max(staende))}",
                "/finanzen/vermoegen",
                "euro",
            )
        )
    return punkte


def suchen(con: sqlite3.Connection, text: str) -> list[suche.Treffer]:
    gesucht = text.casefold()
    treffer = [
        (p.name, "Einnahme" if p.einnahme else GRUPPEN[p.gruppe], f"/finanzen/vertraege/{p.id}")
        for p in posten(con)
        if gesucht in f"{p.name} {p.anbieter}".casefold()
    ]
    treffer += [
        (name, art, ziel)
        for art, ziel, namen in (
            ("Sparziel", "/finanzen/ziele", [z.name for z in ziele(con)]),
            ("Kredit", "/finanzen/kredit", [k.name for k in kredite(con)]),
            ("Konto", "/finanzen/vermoegen", [k["name"] for k in konten(con)]),
        )
        for name in namen
        if gesucht in name.casefold()
    ]
    return [suche.Treffer(name, art, ziel, "Finanzen") for name, art, ziel in treffer]


anstehend.QUELLEN["finanzen"] = steht_an
suche.QUELLEN["finanzen"] = suchen
