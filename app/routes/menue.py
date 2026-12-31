"""„Alles“ mit jedem Bereich samt Unterseiten und der Knopf „Eintragen“ in der Leiste."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app import einstellungen, essen, finanzen, haushalt, lernen, schutz
from app.personen import Person
from app.routes import haushalt as einkauf
from app.web import angemeldet, heute, menue, render

router = APIRouter()

# Kennung → (Name, Adresse). Dieselben stehen im Bereich selbst oben als Reiter.
UNTERSEITEN = {
    "haushalt": (
        ("Aufgaben", "/haushalt"),
        ("Einkauf", "/haushalt/einkauf"),
        ("Geräte", "/haushalt/geraete"),
        ("Eure Woche", "/haushalt/woche"),
    ),
    "essen": (
        ("Diese Woche", "/essen"),
        ("Rezepte", "/essen/rezepte"),
        ("Einkauf", "/essen/einkauf"),
    ),
    "finanzen": (
        ("Übersicht", "/finanzen"),
        ("Budget", "/finanzen/budget"),
        ("Verträge", "/finanzen/vertraege"),
        ("Sparziele", "/finanzen/ziele"),
        ("Kredit", "/finanzen/kredit"),
        ("Vermögen", "/finanzen/vermoegen"),
        ("Vorhaben", "/finanzen/vorhaben"),
    ),
    "dokumente": (
        ("Übersicht", "/dokumente"),
        ("Neue Post", "/dokumente/neu"),
        ("Steuermappe", "/dokumente/steuer"),
        ("Regeln", "/dokumente/regeln"),
    ),
    "projekte": (
        ("Projekte", "/projekte"),
        ("Investitionsplan", "/projekte/plan"),
        ("Steuer", "/projekte/steuer"),
    ),
    "lernen": (
        ("Heute", "/lernen"),
        ("Karten", "/lernen/karten"),
        ("Themen", "/lernen/themen"),
    ),
    "astro": (
        ("Heute Nacht", "/astro"),
        ("Aufnahmen", "/astro/aufnahmen"),
    ),
}
# Name, Bereich, Adresse, Symbol
EINTRAGEN = (
    ("Ausgabe", "finanzen", "/finanzen/budget", "euro"),
    ("Einkauf", "haushalt", "/haushalt/einkauf", "korb"),
    ("Aufgabe", "haushalt", "/haushalt/neu", "haken"),
    ("Dokument", "dokumente", "/dokumente/hochladen", "dokument"),
    ("Rezept", "essen", "/essen/holen", "topf"),
    ("Projekt", "projekte", "/projekte", "werkzeug"),
)


def _anzahl(n: int, eins: str, viele: str) -> str:
    return "" if not n else f"Ein{eins}" if n == 1 else f"{n} {viele}"


def staende(con, ich: Person, aktive: list[str]) -> dict[str, str]:
    """Je Bereich eine kurze Auskunft, nur aus der eigenen Datenbank. Keine Beträge: Diese Seite
    steht vor der Passwortfrage der Finanzen."""
    tag, out = heute(), {}
    if "haushalt" in aktive:
        n = haushalt.heute_offen(con, ich.id, tag)
        out["haushalt"] = f"{n} heute" if n else "Heute ist nichts dran"
    if "essen" in aktive:
        g = essen.plan(con, tag, tag, tag).get(tag)
        out["essen"] = f"Heute: {g.name}" if g else "Heute ist nichts geplant"
    if "finanzen" in aktive:
        n = sum(p.ziel.startswith("/finanzen/vertraege") for p in finanzen.steht_an(con, tag))
        out["finanzen"] = _anzahl(n, " Vertrag ist zu prüfen", "Verträge sind zu prüfen")
    if "projekte" in aktive:
        sql = "SELECT COUNT(*) FROM projekte_projekt WHERE stand = 'laeuft' AND verworfen IS NULL"
        n = con.execute(sql).fetchone()[0]
        out["projekte"] = _anzahl(n, "s läuft", "laufen")
    if "lernen" in aktive:
        n = lernen.heute(con, ich.id, tag).stapel.offen
        out["lernen"] = _anzahl(n, "e Karte für heute", "Karten für heute")
    return out


@router.get("/mehr")
def alles(request: Request, ich: Person = Depends(angemeldet)):
    state = request.app.state
    with state.db.lesen() as con:
        aktive = einstellungen.aktive_bereiche(con, state.bereiche)
        stand = staende(con, ich, aktive)
    energie = next((b for b in state.bausteine if b.energie and b.kennung in aktive), None)
    return render(
        request,
        "mehr.html",
        bereiche=[
            p
            | {"stand": stand.get(p["ziel"][1:], ""), "seiten": UNTERSEITEN.get(p["ziel"][1:], ())}
            for p in menue(aktive, state.bausteine)
            if p["ziel"] not in ("/", "/eintragen", "/mehr", "/einstellungen")
        ],
        energie=energie and energie.basis + energie.energie,
        pfad="/mehr",
    )


def _eintragen(request: Request) -> dict:
    state = request.app.state
    with state.db.lesen() as con:
        aktive = einstellungen.aktive_bereiche(con, state.bereiche)
        budget = "finanzen" in aktive and not schutz.nachfrage(con)
    listen, zuletzt = einkauf._listen(request) if "haushalt" in aktive else ([], "")
    if listen and einkauf._verbindung(request) is None:
        listen = []
    gleich = {"Ausgabe": budget, "Einkauf": bool(listen)}  # geht direkt hier, ohne Seitenwechsel
    return {
        "wahl": [
            (name, f"/eintragen?was={name.lower()}" if gleich.get(name) else ziel, zeichen, name)
            for name, bereich, ziel, zeichen in EINTRAGEN
            if bereich in aktive
        ],
        "toepfe": finanzen.BUDGETGRUPPEN if budget else {},
        "listen": sorted(listen, key=lambda x: x["kennung"] != zuletzt),
    }


@router.get("/teile/eintragen", dependencies=[Depends(angemeldet)])
def eintragen_teil(request: Request):
    """Alles auf einmal, damit es beim Antippen sofort da ist."""
    return render(request, "teile/eintragen.html", was="", **_eintragen(request))


@router.get("/eintragen", dependencies=[Depends(angemeldet)])
def eintragen(request: Request, was: str = ""):
    """Dasselbe als Seite, ohne JavaScript oder wenn das Blatt nicht lädt."""
    ctx = _eintragen(request)
    if not ((was == "ausgabe" and ctx["toepfe"]) or (was == "einkauf" and ctx["listen"])):
        was = "wahl"
    return render(request, "eintragen.html", was=was, pfad="/eintragen", **ctx)
