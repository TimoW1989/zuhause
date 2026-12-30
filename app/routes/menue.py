"""Das Menü über der Leiste auf Handy und iPad: zu jedem Bereich seine Unterseiten."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app import einstellungen, finanzen, haushalt
from app.personen import Person
from app.routes.einstellungen import unterseiten as einstellungsseiten
from app.web import angemeldet, heute, menue, render

router = APIRouter()

# Kennung → (Name, Adresse, Symbol). Wer hier fehlt, hat nur eine Seite und öffnet sich direkt.
UNTERSEITEN = {
    "haushalt": (
        ("Aufgaben", "/haushalt", "haken"),
        ("Einkauf", "/haushalt/einkauf", "korb"),
        ("Geräte", "/haushalt/geraete", "werkzeug"),
        ("Eure Woche", "/haushalt/woche", "kalender"),
        ("Nachrichten aufs Handy", "/haushalt/nachricht", "glocke"),
    ),
    "essen": (
        ("Diese Woche", "/essen", "kalender"),
        ("Rezepte", "/essen/rezepte", "buch"),
        ("Einkauf", "/essen/einkauf", "korb"),
    ),
    "finanzen": (
        ("Übersicht", "/finanzen", "tabelle"),
        ("Budget", "/finanzen/budget", "euro"),
        ("Verträge", "/finanzen/vertraege", "dokument"),
        ("Sparziele", "/finanzen/ziele", "stern"),
        ("Kredit", "/finanzen/kredit", "haus"),
        ("Vermögen", "/finanzen/vermoegen", "puls"),
        ("Vorhaben", "/finanzen/vorhaben", "werkzeug"),
    ),
    "dokumente": (
        ("Alle Dokumente", "/dokumente", "tabelle"),
        ("Neue Post", "/dokumente/neu", "dokument"),
        ("Steuermappe", "/dokumente/steuer", "euro"),
        ("Regeln", "/dokumente/regeln", "regler"),
    ),
    "projekte": (
        ("Alle Projekte", "/projekte", "werkzeug"),
        ("Investitionsplan", "/projekte/plan", "kalender"),
        ("Steuer", "/projekte/steuer", "euro"),
    ),
    "lernen": (
        ("Heute", "/lernen", "buch"),
        ("Karten", "/lernen/karten", "tabelle"),
        ("Themen", "/lernen/themen", "stern"),
        ("Lernen einstellen", "/lernen/einstellungen", "regler"),
    ),
}
# Der häufigste Handgriff gleich dazu
KNOPF = {
    "haushalt": ("Neue Aufgabe", "/haushalt/neu"),
    "essen": ("Rezept holen", "/essen/holen"),
    "finanzen": ("Ausgabe eintragen", "/finanzen/budget"),
    "lernen": ("Neues Thema", "/lernen/themen/neu"),
    "dokumente": ("Hochladen", "/dokumente/hochladen"),
}
SYMBOLE = {
    "personen": "haus",
    "bereiche": "tabelle",
    "verbindungen": "netz",
    "astro": "stern",
    "links": "plus",
    "zugang": "tuer",
}


@router.get("/teile/menue")
def menue_teil(request: Request, ich: Person = Depends(angemeldet)):
    """Alles auf einmal, damit es beim Antippen sofort da ist. Keine Beträge: Das Menü steht vor
    der Passwortfrage der Finanzen."""
    state, tag = request.app.state, heute()
    with state.db.lesen() as con:
        aktive = einstellungen.aktive_bereiche(con, state.bereiche)
        zahlen = {}
        if "haushalt" in aktive:
            zahlen["/haushalt"] = haushalt.heute_offen(con, ich.id, tag)
        if "finanzen" in aktive:
            punkte = finanzen.steht_an(con, tag)
            vertraege = [p for p in punkte if p.ziel.startswith("/finanzen/vertraege")]
            zahlen["/finanzen/vertraege"] = len(vertraege)
        eigene = einstellungsseiten(ich, aktive)
    seiten = {f"/{k}": u for k, u in UNTERSEITEN.items() if k in aktive}
    seiten["/einstellungen"] = [(n, f"/einstellungen/{k}", SYMBOLE[k]) for k, n in eigene]
    punkte = menue(aktive, state.bausteine)
    return render(
        request,
        "teile/menue.html",
        blaetter=[p for p in punkte if p["ziel"] in seiten],
        weitere=[p for p in punkte if p["klasse"] == "nur-gross"],
        seiten=seiten,
        zahlen=zahlen,
        knoepfe={f"/{k}": v for k, v in KNOPF.items()},
    )
