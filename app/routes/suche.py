"""Eine Suche für alles."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request

from app import einstellungen, suche
from app.personen import Person
from app.routes import haushalt
from app.suche import Treffer
from app.web import angemeldet, menue, render

log = logging.getLogger("zuhause")
router = APIRouter(dependencies=[Depends(angemeldet)])


def _bausteine(request: Request, text: str, aktive: list[str]) -> dict[str, list[Treffer]]:
    out = {}
    for b in request.app.state.bausteine:
        if b.suche is None or b.kennung not in aktive:
            continue
        try:
            treffer = [
                Treffer(t["titel"], t["text"], b.basis + t["ziel"], b.name) for t in b.suche(text)
            ]
        except Exception:  # fremder Code, die übrige Suche bleibt brauchbar
            log.exception("Suche im Baustein %s fehlgeschlagen", b.kennung)
            continue
        if treffer:
            out[b.name] = treffer[: suche.JE_BEREICH]
    return out


@router.get("/suche")
def seite(request: Request, q: str = "", person: Person = Depends(angemeldet)):
    text, state = " ".join(q.split())[:100], request.app.state
    gruppen, weiter = {}, []
    if len(text) >= 2:
        klein = text.casefold()
        with state.db.lesen() as con:
            aktive = einstellungen.aktive_bereiche(con, state.bereiche)
            gruppen = suche.alle(con, text, person.id, aktive)
            links = [
                Treffer(x.name, "Link", x.adresse, "Links")
                for x in einstellungen.links(con)
                if klein in x.name.casefold()
            ]
        bereiche = [
            Treffer(m["name"], "Bereich", m["ziel"], "Bereiche")
            for m in menue(aktive, state.bausteine)
            if klein in m["name"].casefold() and m["ziel"] not in ("/eintragen", "/mehr")
        ]
        einkauf = haushalt.einkauf_suche(request, text) if "haushalt" in aktive else []
        gruppen = {
            **({"Einkauf": einkauf[: suche.JE_BEREICH]} if einkauf else {}),
            **gruppen,
            **_bausteine(request, text, aktive),
            **{k: v for k, v in (("Links", links), ("Bereiche", bereiche)) if v},
        }
        # Die eigene Suche eines Bereichs führt ohne seine Verbindung in eine Sackgasse
        with state.db.lesen() as con:
            schluessel = state.settings.secret_key
            weiter = [
                suche.WEITER[b.kennung]
                for b in einstellungen.BEREICHE
                if b.kennung in aktive
                and b.kennung in suche.WEITER
                and (not b.dienst or einstellungen.verbindung(con, b.dienst, schluessel))
            ]
    return render(request, "suche.html", q=text, gruppen=gruppen, weiter=weiter, pfad="/suche")
