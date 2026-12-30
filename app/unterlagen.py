"""Unterlagen eines Projekts: Verweise auf Dokumente in Paperless.

Die Dateien liegen nur in Paperless. Hier stehen Nummer, Art und zum Anzeigen Titel, Absender und
Datum. Ein Schlagwort setzt „Zuhause“ dort nur, wenn das für ein Projekt eingeschaltet ist, und
nimmt nur eines wieder weg, das es selbst gesetzt hat.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from app import dokumente, projekte
from app.dienste import paperless
from app.dienste.paperless import Dok
from app.einstellungen import EingabeFehler, Verbindung
from app.projekte import Angebot, Projekt, Rechnung, Unterlage

ARTEN = {
    "angebot": "Angebot",
    "rechnung": "Rechnung",
    "vertrag": "Vertrag",
    "bescheid": "Bescheid",
    "plan": "Plan",
    "foto": "Foto",
    "sonstiges": "Sonstiges",
}
MEHRZAHL = {
    "angebot": "Angebote",
    "rechnung": "Rechnungen",
    "vertrag": "Verträge",
    "bescheid": "Bescheide",
    "plan": "Pläne",
    "foto": "Fotos",
    "sonstiges": "Sonstiges",
}
VON_HIER, SCHON_DA = 1, 2


def art_pruefen(art: str) -> str:
    if art not in ARTEN:
        raise EingabeFehler("Bitte wählen, was für ein Dokument es ist.")
    return art


def je_art(liste: list[Unterlage]) -> list[tuple[str, list[Unterlage]]]:
    """Nur, was eingelesen ist."""
    gruppen = [(MEHRZAHL[k], [u for u in liste if u.art == k and u.nr]) for k in ARTEN]
    return [(name, eigene) for name, eigene in gruppen if eigene]


def benutzt(con: sqlite3.Connection, pid: int) -> set[int]:
    """Dokumente, zu denen es im Projekt schon ein Angebot oder eine Rechnung gibt."""
    links = [x.link for art in (Angebot, Rechnung) for x in projekte.alle(con, art, pid)]
    return {nr for link in links if (nr := projekte.dokumentnummer(link))}


def anhaengen(con: sqlite3.Connection, pid: int, dok: Dok, art: str) -> bool:
    """Liefert, ob es neu ist. Ein schon verknüpftes bekommt die neue Art."""
    werte = {"art": art_pruefen(art), "titel": dok.titel, "absender": dok.absender}
    werte |= {"datum": dok.datum}
    alt = next((u for u in projekte.alle(con, Unterlage, pid) if u.nr == dok.id), None)
    projekte.speichern(con, Unterlage, alt.id if alt else None, projekt_id=pid, nr=dok.id, **werte)
    return alt is None


def geschickt(con: sqlite3.Connection, pid: int, kennung: str, art: str, titel: str, tag) -> None:
    """Hochgeladen; die Nummer kommt, sobald Paperless die Datei eingelesen hat."""
    projekte.speichern(
        con,
        Unterlage,
        None,
        projekt_id=pid,
        auftrag=kennung,
        art=art_pruefen(art),
        titel=titel,
        absender="",
        datum=tag,
    )


def loesen(con: sqlite3.Connection, u: Unterlage) -> None:
    """Auch bei Angeboten und Rechnungen, sonst käme die Verknüpfung beim Speichern wieder."""
    projekte.entfernen(con, Unterlage, u.id)
    if u.nr:
        for tabelle in ("projekte_angebot", "projekte_rechnung"):
            con.execute(
                f"UPDATE {tabelle} SET link = '' WHERE projekt_id = ? AND link = ?",  # noqa: S608
                (u.projekt_id, f"/dokumente/{u.nr}"),
            )


def projekte_zu(con: sqlite3.Connection, nr: int) -> list[tuple[Projekt, str]]:
    """Zu welchen Projekten ein Dokument gehört, mit der Art."""
    namen = {p.id: p for p in projekte.alle(con, Projekt)}
    return [
        (namen[u.projekt_id], ARTEN[u.art]) for u in projekte.alle(con, Unterlage) if u.nr == nr
    ]


def uebernahme(con: sqlite3.Connection, pid: int, nr: int) -> dict[str, str]:
    """Wie `dokumente.uebernahme`, für Dokumente, die dort noch niemand eingeordnet hat. Ohne
    Betrag: Den hat noch kein Mensch bestätigt."""
    u = next((u for u in projekte.alle(con, Unterlage, pid) if nr and u.nr == nr), None)
    if u is None:
        return {}
    tag = u.datum.isoformat() if u.datum else ""
    werte = {"titel": u.titel, "absender": u.absender, "datum": tag, "betrag": ""}
    return werte | {"link": f"/dokumente/{nr}"}


def frist_erledigt(con: sqlite3.Connection, nr: int, heute: date) -> str:
    """Ist die Frist zum Zahlen erledigt, ist die Rechnung im Projekt bezahlt. Liefert den Namen
    des Projekts. Bei mehreren offenen Rechnungen zum selben Dokument entscheidet ein Mensch."""
    e = dokumente.eintrag(con, nr)
    if e is None or e.art != "zahlen" or not e.erledigt:
        return ""
    offen = [
        r
        for r in projekte.alle(con, Rechnung)
        if projekte.dokumentnummer(r.link) == nr
        and not (r.bezahlt or r.geplant or r.ruht or r.einbehalt_zu)
    ]
    if len(offen) != 1:
        return ""
    projekte.bezahlen(con, offen[0], heute)
    return projekte.holen(con, Projekt, offen[0].projekt_id).name


# --- Mit Paperless. Während der Abfragen ist keine Schreibsperre offen --------------------------


def nachsehen(state, v: Verbindung, pid: int) -> None:
    """Holt die Nummern zu Hochgeladenem, sobald Paperless damit fertig ist."""
    with state.db.lesen() as con:
        offen = [u for u in projekte.alle(con, Unterlage, pid) if u.nr is None and not u.fehler]
    for u in offen:
        stand, nr = paperless.auftrag(v, u.auftrag, state.transport)
        if stand == "fehler":
            text = "Paperless konnte die Datei nicht einlesen."
            with state.db.schreiben() as con:
                projekte.speichern(con, Unterlage, u.id, fehler=text)
        elif nr and stand in ("fertig", "doppelt"):
            namen = paperless.absender(v, state.transport)
            liste = paperless.dokumente(v, [nr], namen, state.transport, text=False)
            with state.db.schreiben() as con:
                if projekte.holen(con, Unterlage, u.id) is None:
                    continue  # inzwischen entfernt oder von der anderen Person nachgesehen
                if liste:
                    projekte.entfernen(con, Unterlage, u.id)
                    anhaengen(con, pid, liste[0], u.art)
                else:
                    text = "Das Dokument liegt in Paperless im Papierkorb."
                    projekte.speichern(con, Unterlage, u.id, fehler=text)


def kennzeichnen(state, v: Verbindung, pid: int) -> int:
    """Setzt das Schlagwort des Projekts, wo es noch fehlt. Andere Schlagwörter bleiben."""
    with state.db.lesen() as con:
        p = projekte.holen(con, Projekt, pid)
        offen = [u for u in projekte.alle(con, Unterlage, pid) if u.nr and not u.gekennzeichnet]
    if not p or not p.schlagwort or not offen:
        return 0
    tag = paperless.schlagwort(v, p.schlagwort, state.transport)
    vorher = paperless.schlagworte(v, [u.nr for u in offen], state.transport)
    neu = [u for u in offen if u.nr in vorher and tag not in vorher[u.nr]]
    if neu:
        paperless.schlagwort_setzen(v, [u.nr for u in neu], tag, transport=state.transport)
    with state.db.schreiben() as con:
        for u in offen:
            if u.nr in vorher:
                wert = VON_HIER if u in neu else SCHON_DA
                projekte.speichern(con, Unterlage, u.id, gekennzeichnet=wert)
    return len(neu)


def kennzeichen_weg(state, v: Verbindung, p: Projekt, u: Unterlage) -> None:
    """Nur, wenn es von hier kam und kein anderes Projekt mit demselben Schlagwort es braucht."""
    if not (p.schlagwort and u.nr and u.gekennzeichnet == VON_HIER):
        return
    with state.db.lesen() as con:
        for x, _ in projekte_zu(con, u.nr):
            if x.id != p.id and x.schlagwort.casefold() == p.schlagwort.casefold():
                return
    tag = paperless.schlagwort(v, p.schlagwort, state.transport, anlegen=False)
    if tag is not None:
        paperless.schlagwort_setzen(v, [u.nr], tag, weg=True, transport=state.transport)


def kennzeichnung_setzen(con: sqlite3.Connection, pid: int, name: str) -> None:
    """Leer schaltet ab. Was in Paperless schon dransteht, bleibt dort."""
    name = " ".join(name.split())
    if len(name) > 100:
        raise EingabeFehler("Schlagwort: Höchstens 100 Zeichen.")
    p = projekte.holen(con, Projekt, pid)
    if p.schlagwort != name:
        projekte.speichern(con, Projekt, pid, schlagwort=name)
        con.execute("UPDATE projekte_unterlage SET gekennzeichnet = 0 WHERE projekt_id = ?", (pid,))
