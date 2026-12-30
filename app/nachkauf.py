"""Bringt den Wocheneinkauf auf die Liste in Home Assistant.

Braucht ein neues Gericht mehr von einer Zutat, wächst der Eintrag, den das Dashboard selbst
angelegt hat: aus 375 g werden 500 g. Das geschieht nur, wenn er sicher wiederzuerkennen ist: an der
Kennung, die die Liste nach dem Schicken neu vergeben hat, noch offen und Wort für Wort unverändert.
Sonst kommt der Rest als eigener Eintrag dazu. Was jemand von Hand eingetragen oder geändert hat,
bleibt, wie es ist.
"""

from __future__ import annotations

from datetime import date

from app import essen
from app import zutaten as zt
from app.dienste import homeassistant as ha
from app.dienste.abruf import DienstFehler


class Lieferung:
    """Ein Gang zur Liste. `schicken` und `steht_schon` ruft `essen.verschicken` auf."""

    def __init__(self, db, v, liste: str, woche: date, transport=None):
        self.db, self.v, self.liste, self.woche, self.transport = db, v, liste, woche, transport
        self.kann = ha.merkmale(v, liste, transport)
        self._vorher = self._lesen()
        self._neu: list[essen.Zeile] = []

    def _lesen(self) -> list[ha.Artikel]:
        return ha.artikel(self.v, [self.liste], self.transport).get(self.liste, [])

    def _text(self, name: str, menge: str) -> tuple[str, str]:
        """Artikel und Menge. Kann die Liste keine Mengen, steht sie hinter dem Artikel."""
        if self.kann & ha.MIT_MENGE or not menge:
            return name, menge
        return f"{name} ({menge})", ""

    def _eigener(self, z: essen.Zeile) -> tuple[ha.Artikel, dict, bool] | None:
        """Der eigene Eintrag, wie er danach heißen soll und ob er schon so heißt."""
        with self.db.lesen() as con:
            alt = essen.geschickt(con, self.woche).get(z.schluessel)
        if not alt or alt["liste"] != self.liste or not self.kann & ha.AENDERBAR:
            return None
        a = next((a for a in self._vorher if a.kennung == alt["kennung"] and a.offen), None)
        neu = alt | {"menge": alt["menge"] + z.rest}
        for stand in (neu, alt):
            menge = zt.kauf_text(stand["menge"], z.einheit)
            if a and (a.name, a.zusatz) == self._text(alt["name"], menge):
                return a, neu, stand is neu
        return None

    def _merken(self, z: essen.Zeile, eintrag: dict) -> None:
        with self.db.schreiben() as con:
            essen.geschickt_merken(con, self.woche, z.schluessel, eintrag)

    def schicken(self, z: essen.Zeile) -> None:
        if eigener := self._eigener(z):
            a, neu, schon = eigener
            if not schon:
                name, menge = self._text(neu["name"], zt.kauf_text(neu["menge"], z.einheit))
                name = "" if name == a.name else name
                ha.artikel_aendern(self.v, self.liste, a.kennung, name, menge, self.transport)
            self._merken(z, neu)
            return
        ha.artikel_dazu(self.v, self.liste, *self._text(z.name, z.menge), self.transport)
        self._neu.append(z)

    def steht_schon(self, zeilen: list[essen.Zeile]) -> set[str]:
        """Was beim letzten Mal ohne Antwort hinausging und trotzdem ankam."""
        da, out = {(a.name, a.zusatz) for a in self._vorher if a.offen}, set()
        for z in zeilen:
            if eigener := self._eigener(z):
                if eigener[2]:
                    self._merken(z, eigener[1])
                    out.add(z.kennung)
            elif self._text(z.name, z.menge) in da:
                out.add(z.kennung)
        return out

    def abschliessen(self) -> None:
        """Merkt sich die Kennungen der neuen Einträge. Klappt das nicht, kommt ein Nachkauf eben
        als eigener Eintrag."""
        if not self._neu:
            return
        vorher = {a.kennung for a in self._vorher}
        try:
            dazu = [a for a in self._lesen() if a.offen and a.kennung not in vorher]
        except DienstFehler:
            return
        for z in self._neu:
            text = self._text(z.name, z.menge)
            passend = [a for a in dazu if (a.name, a.zusatz) == text]
            # Ohne eigene Kennung nennt Home Assistant nur den Namen, das ist nicht sicher genug
            if len(passend) == 1 and passend[0].kennung != passend[0].name:
                eintrag = {"liste": self.liste, "kennung": passend[0].kennung}
                self._merken(z, eintrag | {"name": z.name, "menge": z.rest})
