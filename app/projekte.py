"""Hausprojekte: Idee, Schritte, Angebote, Kosten und was man Jahre später noch wissen will.

Startseite und Suche nennen nie Beträge.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta

from app import anstehend, einstellungen, suche
from app.einstellungen import EingabeFehler
from app.geld import betrag, plus_monate
from app.haushalt import RUECKGAENGIG, name_pruefen, tag_pruefen, wann
from app.haushalt import text as text_pruefen

STAENDE = {"idee": "Idee", "geplant": "geplant", "laeuft": "läuft", "fertig": "fertig"}
WUNSCH_MAX = 60
NOTIZ_MAX = 2000
SCHRITT_VORLAUF = timedelta(days=1)
ANGEBOT_VORLAUF = timedelta(days=7)
GEWAEHR_VORLAUF = 3  # Monate
# § 634a BGB: fünf Jahre bei Arbeiten am Bauwerk, sonst zwei, jeweils ab der Abnahme
GEWAEHR = {
    "5": "5 Jahre, Arbeiten am Haus",
    "2": "2 Jahre, alles andere",
    "0": "keine, selbst gemacht",
}
# § 35a Abs. 3 EStG: ab diesem Jahr Prozent vom Lohn und Höchstbetrag in Cent.
# Der Entwurf für 2027 (15 %, 900 €) war im Dezember 2026 nicht beschlossen.
STEUER = {2009: (20, 1200_00)}
STEUER_UNSICHER_AB = 2027


@dataclass(frozen=True)
class Projekt:
    id: int
    name: str
    stand: str
    wunsch: str
    notiz: str
    budget: int | None
    gefoerdert: bool  # dann gibt es keine Steuerermäßigung
    verbaut: str
    abschluss: date | None
    gewaehr: date | None
    gewaehr_gesehen: bool

    @property
    def stand_name(self) -> str:
        return STAENDE[self.stand]


@dataclass(frozen=True)
class Schritt:
    id: int
    projekt_id: int
    nr: int
    name: str
    faellig: date | None
    erledigt: date | None
    zeit: str  # wann abgehakt, UTC


@dataclass(frozen=True)
class Angebot:
    id: int
    projekt_id: int
    firma: str
    wofuer: str  # Gewerk; je Gewerk wird eines angenommen
    betrag: int
    gueltig: date | None
    link: str
    notiz: str
    angenommen: bool


@dataclass(frozen=True)
class Rechnung:
    id: int
    projekt_id: int
    firma: str
    datum: date
    betrag: int
    lohn: int
    ueberweisung: bool
    bezahlt: date | None
    link: str
    notiz: str


# --- Lesen und Schreiben -----------------------------------------------------------------------

_TAGE = {"faellig", "erledigt", "gueltig", "datum", "bezahlt", "abschluss", "gewaehr"}
_WAHR = {"gefoerdert", "gewaehr_gesehen", "angenommen", "ueberweisung"}
_TABELLEN = {
    Projekt: ("projekte_projekt", "name COLLATE NOCASE, id"),
    Schritt: ("projekte_schritt", "nr, id"),
    Angebot: ("projekte_angebot", "betrag, id"),
    Rechnung: ("projekte_rechnung", "datum, id"),
}


def _lesen(art, z: sqlite3.Row):
    w = {k: z[k] for k in art.__dataclass_fields__}
    w |= {k: date.fromisoformat(w[k]) for k in _TAGE & w.keys() if w[k]}
    return art(**{**w, **{k: bool(w[k]) for k in _WAHR & w.keys()}})


def alle(con: sqlite3.Connection, art, pid: int | None = None) -> list:
    tabelle, ordnung = _TABELLEN[art]
    wo = "" if pid is None else " WHERE projekt_id = ?"
    sql = f"SELECT * FROM {tabelle}{wo} ORDER BY {ordnung}"  # noqa: S608
    return [_lesen(art, z) for z in con.execute(sql, () if pid is None else (pid,))]


def holen(con: sqlite3.Connection, art, nr: int):
    z = con.execute(f"SELECT * FROM {_TABELLEN[art][0]} WHERE id = ?", (nr,)).fetchone()  # noqa: S608
    return _lesen(art, z) if z else None


def entfernen(con: sqlite3.Connection, art, nr: int) -> None:
    con.execute(f"DELETE FROM {_TABELLEN[art][0]} WHERE id = ?", (nr,))  # noqa: S608


def speichern(con: sqlite3.Connection, art, nr: int | None, /, **werte) -> int:
    """Tabelle und Spalten stehen fest im Code, nur die Werte kommen von außen."""
    tabelle = _TABELLEN[art][0]
    inhalt = [w.isoformat() if isinstance(w, date) else w for w in werte.values()]
    if nr:
        sql = f"UPDATE {tabelle} SET {', '.join(f'{k} = ?' for k in werte)} WHERE id = ?"  # noqa: S608
        con.execute(sql, (*inhalt, nr))
        return nr
    stellen = ", ".join("?" * len(werte))
    sql = f"INSERT INTO {tabelle} ({', '.join(werte)}) VALUES ({stellen})"  # noqa: S608
    return con.execute(sql, inhalt).lastrowid


# --- Eingaben ----------------------------------------------------------------------------------


def _zeile(roh: str, was: str, laenge: int = 80, pflicht: bool = False) -> str:
    wert = text_pruefen(" ".join(roh.split()), was, laenge)
    if pflicht and not wert:
        raise EingabeFehler(f"{was}: Bitte ausfüllen.")
    return wert


def _notiz(roh: str, was: str = "Notiz") -> str:
    return text_pruefen(roh.replace("\r\n", "\n"), was, NOTIZ_MAX)


def _link(roh: str) -> str:
    """Eine Adresse oder eine Seite in „Zuhause“, etwa ein Dokument."""
    roh = roh.strip()
    if roh.startswith("/") and not roh.startswith("//") and "\\" not in roh and roh.isprintable():
        return text_pruefen(roh, "Link", 500)
    return einstellungen.adresse_pruefen(roh) if roh else ""


# --- Projekt -----------------------------------------------------------------------------------


def anlegen(con: sqlite3.Connection, name: str, vorlage: str = "") -> int:
    """Ohne Vorlage eine Idee, für die der Name reicht."""
    if vorlage and vorlage not in VORLAGEN:
        raise EingabeFehler("Diese Vorlage gibt es nicht.")
    name = name_pruefen(name or (VORLAGEN[vorlage][0] if vorlage else ""))
    pid = speichern(con, Projekt, None, name=name, stand="geplant" if vorlage else "idee")
    if vorlage:
        vorlage_uebernehmen(con, pid, vorlage)
    return pid


def vorlage_uebernehmen(con: sqlite3.Connection, pid: int, vorlage: str) -> None:
    if vorlage not in VORLAGEN:
        raise EingabeFehler("Diese Vorlage gibt es nicht.")
    if alle(con, Schritt, pid):
        return  # zweimal getippt
    for nr, name in enumerate(VORLAGEN[vorlage][1], 1):
        speichern(con, Schritt, None, projekt_id=pid, nr=nr, name=name)


def aendern(con: sqlite3.Connection, p: Projekt, w: dict[str, str]) -> None:
    budget = w.get("budget", "")
    werte = {
        "name": name_pruefen(w.get("name", "")),
        "wunsch": _zeile(w.get("wunsch", ""), "Wann", WUNSCH_MAX),
        "budget": betrag(budget, "Budget") if budget.strip() else None,
        "gefoerdert": w.get("gefoerdert") == "1",
        "notiz": _notiz(w.get("notiz", "")),
        "verbaut": _notiz(w.get("verbaut", ""), "Was verbaut wurde"),
    }
    if p.stand == "fertig":
        abschluss = tag_pruefen(w.get("abschluss", ""), "Fertig seit")
        gewaehr = tag_pruefen(w.get("gewaehr", ""), "Gewährleistung bis", pflicht=False)
        if gewaehr and gewaehr < abschluss:
            raise EingabeFehler("Die Gewährleistung endet vor dem Abschluss.")
        werte |= {
            "abschluss": abschluss,
            "gewaehr": gewaehr,
            "gewaehr_gesehen": p.gewaehr_gesehen and gewaehr == p.gewaehr,
        }
    else:
        werte["stand"] = w.get("stand", p.stand)
        if werte["stand"] not in ("idee", "geplant", "laeuft"):
            raise EingabeFehler("Bitte einen Stand auswählen.")
    speichern(con, Projekt, p.id, **werte)


def abschliessen(con: sqlite3.Connection, p: Projekt, w: dict[str, str], heute: date) -> None:
    tag = tag_pruefen(w.get("abschluss", ""), "Fertig seit")
    if tag > heute:
        raise EingabeFehler("Fertig seit: Das Datum liegt in der Zukunft.")
    if (jahre := w.get("jahre", "")) not in GEWAEHR:
        raise EingabeFehler("Bitte die Gewährleistung auswählen.")
    speichern(
        con,
        Projekt,
        p.id,
        stand="fertig",
        abschluss=tag,
        gewaehr=plus_monate(tag, 12 * int(jahre)) if jahre != "0" else None,
        gewaehr_gesehen=False,
        verbaut=_notiz(w.get("verbaut", ""), "Was verbaut wurde"),
    )


# --- Schritte ----------------------------------------------------------------------------------


def schritt_speichern(
    con: sqlite3.Connection, pid: int, s: Schritt | None, w: dict[str, str]
) -> int:
    werte = {
        "name": _zeile(w.get("name", ""), "Schritt", 120, pflicht=True),
        "faellig": tag_pruefen(w.get("faellig", ""), "Datum", pflicht=False),
    }
    if s:
        return speichern(con, Schritt, s.id, **werte)
    nr = max((x.nr for x in alle(con, Schritt, pid)), default=0) + 1
    return speichern(con, Schritt, None, projekt_id=pid, nr=nr, **werte)


def abhaken(con: sqlite3.Connection, s: Schritt, fertig: bool, heute: date, jetzt: datetime):
    if fertig != bool(s.erledigt):
        zeit = jetzt.astimezone(UTC).isoformat(timespec="seconds") if fertig else ""
        speichern(con, Schritt, s.id, erledigt=heute if fertig else None, zeit=zeit)


def schieben(con: sqlite3.Connection, s: Schritt, um: int) -> None:
    ids = [x.id for x in alle(con, Schritt, s.projekt_id)]
    alt = ids.index(s.id)
    ids.insert(max(alt + um, 0), ids.pop(alt))
    for nr, sid in enumerate(ids, 1):
        speichern(con, Schritt, sid, nr=nr)


# --- Angebote ----------------------------------------------------------------------------------


def angebot_speichern(
    con: sqlite3.Connection, pid: int, a: Angebot | None, w: dict[str, str]
) -> int:
    werte = {
        "firma": _zeile(w.get("firma", ""), "Firma", pflicht=True),
        "wofuer": _zeile(w.get("wofuer", ""), "Wofür", 40),
        "betrag": betrag(w.get("betrag", ""), "Preis"),
        "gueltig": tag_pruefen(w.get("gueltig", ""), "Gültig bis", pflicht=False),
        "link": _link(w.get("link", "")),
        "notiz": _notiz(w.get("notiz", "")),
    }
    if a is None:
        return speichern(con, Angebot, None, projekt_id=pid, **werte)
    speichern(con, Angebot, a.id, **werte)
    if a.angenommen:  # im neuen Gewerk darf es nur eines geben
        annehmen(con, holen(con, Angebot, a.id))
    return a.id


def annehmen(con: sqlite3.Connection, a: Angebot) -> None:
    """Je Gewerk eines, das vorige verliert die Zusage."""
    for x in alle(con, Angebot, a.projekt_id):
        if x.wofuer.casefold() == a.wofuer.casefold():
            speichern(con, Angebot, x.id, angenommen=x.id == a.id)


def gewerke(angebote: list[Angebot]) -> list[tuple[str, list[Angebot]]]:
    """Nach Gewerk zum Vergleichen, das angenommene zuerst, dann nach Preis."""
    gruppen: dict[str, list[Angebot]] = {}
    for a in angebote:
        gruppen.setdefault(a.wofuer.casefold(), []).append(a)
    return [
        (g[0].wofuer, sorted(g, key=lambda a: (not a.angenommen, a.betrag)))
        for _, g in sorted(gruppen.items())
    ]


def ablaufende(angebote: list[Angebot], heute: date) -> list[Angebot]:
    vergeben = {(a.projekt_id, a.wofuer.casefold()) for a in angebote if a.angenommen}
    return [
        a
        for a in angebote
        if a.gueltig
        and heute <= a.gueltig <= heute + ANGEBOT_VORLAUF
        and (a.projekt_id, a.wofuer.casefold()) not in vergeben
    ]


# --- Kosten und Steuer -------------------------------------------------------------------------


@dataclass(frozen=True)
class Kosten:
    budget: int | None
    beauftragt: int
    ausgegeben: int
    offen: int  # davon noch nicht bezahlt

    @property
    def rest(self) -> int:
        return (self.budget or 0) - self.ausgegeben


def kosten(p: Projekt, angebote: list[Angebot], rechnungen: list[Rechnung]) -> Kosten:
    eigene = [r for r in rechnungen if r.projekt_id == p.id]
    return Kosten(
        p.budget,
        sum(a.betrag for a in angebote if a.angenommen and a.projekt_id == p.id),
        sum(r.betrag for r in eigene),
        sum(r.betrag for r in eigene if not r.bezahlt),
    )


def rechnung_speichern(
    con: sqlite3.Connection, pid: int, r: Rechnung | None, w: dict[str, str], heute: date
) -> int:
    summe = betrag(w.get("betrag", ""), "Betrag")
    lohn = betrag(w.get("lohn", ""), "Davon Lohn", leer=0, null=True)
    if lohn > summe:
        raise EingabeFehler("Davon Lohn: Das ist mehr als der ganze Betrag.")
    bezahlt = tag_pruefen(w.get("bezahlt", ""), "Bezahlt am", pflicht=False)
    if bezahlt and bezahlt > heute:
        raise EingabeFehler("Bezahlt am: Das Datum liegt in der Zukunft.")
    werte = {
        "firma": _zeile(w.get("firma", ""), "Firma oder Laden", pflicht=True),
        "datum": tag_pruefen(w.get("datum", ""), "Rechnung vom"),
        "betrag": summe,
        "lohn": lohn,
        "ueberweisung": w.get("ueberweisung") == "1",
        "bezahlt": bezahlt,
        "link": _link(w.get("link", "")),
        "notiz": _notiz(w.get("notiz", "")),
    }
    return speichern(con, Rechnung, r.id if r else None, projekt_id=pid, **werte)


@dataclass(frozen=True)
class Steuer:
    satz: int
    hoechstens: int
    zaehlt: list[Rechnung]
    nicht: list[tuple[Rechnung, str]]  # mit Grund
    offen: list[Rechnung]

    @property
    def lohn(self) -> int:
        return sum(r.lohn for r in self.zaehlt)

    @property
    def ermaessigung(self) -> int:
        return min(self.lohn * self.satz // 100, self.hoechstens)

    @property
    def frei(self) -> int:
        """So viel Lohn zählt in diesem Jahr noch."""
        return max(self.hoechstens * 100 // self.satz - self.lohn, 0)


def steuer(con: sqlite3.Connection, jahr: int, heute: date) -> Steuer:
    """Es zählt das Jahr, in dem überwiesen wurde, nicht das der Rechnung."""
    satz, hoechstens = STEUER[max(j for j in STEUER if j <= jahr)]
    gefoerdert = {p.id for p in alle(con, Projekt) if p.gefoerdert}
    zaehlt, nicht, offen = [], [], []
    for r in alle(con, Rechnung):
        if not r.lohn:
            continue
        if r.bezahlt is None:
            if jahr == heute.year and r.ueberweisung and r.projekt_id not in gefoerdert:
                offen.append(r)
        elif r.bezahlt.year != jahr:
            continue
        elif r.projekt_id in gefoerdert:
            nicht.append((r, "Projekt ist öffentlich gefördert"))
        elif not r.ueberweisung:
            nicht.append((r, "nicht überwiesen"))
        else:
            zaehlt.append(r)
    return Steuer(satz, hoechstens, zaehlt, nicht, offen)


def steuerjahre(con: sqlite3.Connection, heute: date) -> list[int]:
    jahre = {r.bezahlt.year for r in alle(con, Rechnung) if r.lohn and r.bezahlt}
    jahre = {j for j in jahre if j >= min(STEUER)}
    return sorted(jahre | {heute.year}, reverse=True)


# --- Vorlagen ----------------------------------------------------------------------------------

VORLAGEN: dict[str, tuple[str, tuple[str, ...]]] = {
    "bad": (
        "Bad renovieren",
        (
            "Wünsche sammeln und Maße aufschreiben",
            "Budget festlegen",
            "Angebote für Sanitär, Fliesen und Elektro einholen",
            "Angebote vergleichen und beauftragen",
            "Fliesen, Becken und Armaturen aussuchen",
            "Termine abstimmen und Dusche für die Bauzeit klären",
            "Altes Bad ausbauen",
            "Leitungen und Abdichtung, vor dem Fliesen fotografieren",
            "Fliesen und Montage",
            "Gemeinsam abnehmen und Mängel aufschreiben",
            "Fliesen, Fugenfarbe und Armaturen notieren",
        ),
    ),
    "zimmer": (
        "Zimmer streichen",
        (
            "Farbe aussuchen und Probe streichen",
            "Wände messen und Farbe berechnen",
            "Farbe, Rollen, Kreppband und Folie kaufen",
            "Möbel rücken und abdecken",
            "Löcher spachteln und abkleben",
            "Decke streichen",
            "Wände streichen",
            "Aufräumen und Farbton notieren",
        ),
    ),
    "garten": (
        "Garten oder Terrasse",
        (
            "Fläche messen und Skizze machen",
            "Klären, ob eine Genehmigung nötig ist",
            "Material aussuchen",
            "Angebote einholen und vergleichen",
            "Lage von Leitungen klären, bevor gegraben wird",
            "Entsorgung und Anlieferung planen",
            "Unterbau und Gefälle anlegen",
            "Belag verlegen oder pflanzen",
            "Abnehmen und Material notieren",
        ),
    ),
    "heizung": (
        "Heizung tauschen",
        (
            "Verbrauch und Alter der Heizung heraussuchen",
            "Energieberatung vereinbaren",
            "Heizlast berechnen lassen",
            "Angebote einholen",
            "Förderung klären, bevor ihr den Auftrag fest vergebt",
            "Angebote vergleichen und beauftragen",
            "Termin außerhalb der Heizzeit abstimmen",
            "Einbau und hydraulischer Abgleich",
            "Einweisung, Abnahme und Unterlagen",
            "Nachweise für die Förderung einreichen",
            "Wartung unter Haushalt eintragen",
        ),
    ),
}


# --- Startseite und Suche ----------------------------------------------------------------------


def _anstehend(con: sqlite3.Connection, heute: date) -> list[anstehend.Punkt]:
    projekte = {p.id: p for p in alle(con, Projekt)}
    seit = (datetime.now(UTC) - RUECKGAENGIG).isoformat(timespec="seconds")
    out = []
    for s in alle(con, Schritt):
        p = projekte[s.projekt_id]
        if p.stand != "laeuft" or not s.faellig or s.faellig > heute + SCHRITT_VORLAUF:
            continue
        punkt = anstehend.Punkt(s.faellig, s.name, "erledigt", f"/projekte/{p.id}", "werkzeug")
        if not s.erledigt:
            text = f"{wann(s.faellig, heute)}, {p.name}"
            out.append(replace(punkt, text=text, erledigen=f"/projekte/schritte/{s.id}/erledigt"))
        elif s.zeit >= seit:
            out.append(replace(punkt, zuruecknehmen=f"/projekte/schritte/{s.id}/offen"))
    for a in ablaufende(alle(con, Angebot), heute):
        p = projekte[a.projekt_id]
        if p.stand != "fertig":
            titel, text = f"Angebot läuft ab: {a.firma}", f"{wann(a.gueltig, heute)}, {p.name}"
            out.append(anstehend.Punkt(a.gueltig, titel, text, f"/projekte/{p.id}", "werkzeug"))
    for p in projekte.values():
        if (
            p.stand == "fertig"
            and p.gewaehr
            and not p.gewaehr_gesehen
            and plus_monate(p.gewaehr, -GEWAEHR_VORLAUF) <= heute <= p.gewaehr
        ):
            out.append(
                anstehend.Punkt(
                    p.gewaehr,
                    f"Auf Mängel prüfen: {p.name}",
                    f"Gewährleistung endet {wann(p.gewaehr, heute)}",
                    f"/projekte/{p.id}",
                    "werkzeug",
                    f"/projekte/{p.id}/gewaehrleistung",
                )
            )
    return out


def _suche(con: sqlite3.Connection, begriff: str) -> list[suche.Treffer]:
    """Je Projekt ein Treffer, mit der Stelle, an der es gefunden wurde."""
    begriff = begriff.casefold()
    stellen: dict[int, list[tuple[str, str]]] = {}
    for art, was in ((Angebot, "Angebot von"), (Rechnung, "Rechnung von")):
        for x in alle(con, art):
            inhalt = f"{x.firma}\n{x.notiz}\n{getattr(x, 'wofuer', '')}"
            stellen.setdefault(x.projekt_id, []).append((inhalt, f"{was} {x.firma}"))
    for s in alle(con, Schritt):
        stellen.setdefault(s.projekt_id, []).append((s.name, f"Schritt: {s.name}"))
    out = []
    for p in alle(con, Projekt):
        selbst = (f"{p.name}\n{p.wunsch}\n{p.notiz}\n{p.verbaut}", f"Projekt, {p.stand_name}")
        for inhalt, text in (selbst, *stellen.get(p.id, [])):
            if begriff in inhalt.casefold():
                out.append(suche.Treffer(p.name, text, f"/projekte/{p.id}", "Projekte"))
                break
    return out


anstehend.QUELLEN["projekte"] = _anstehend
suche.QUELLEN["projekte"] = _suche
