"""Kleinster denkbarer Baustein für die Tests."""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse


class Leser:
    text = "sieht nur das Beispiel"
    vorschau = "/vorschau"

    def __init__(self):
        self.namen, self.stand = {}, 0

    def einer(self, nr):
        if nr not in self.namen:
            return None
        link = f"/ansehen/{nr}-{self.stand}"
        return {"id": nr, "name": self.namen[nr], "zuletzt": None, "link": link}

    def alle(self):
        return [self.einer(nr) for nr in self.namen]

    def anlegen(self, name):
        if not name.strip():
            raise ValueError("Bitte einen Namen eingeben.")
        nr = len(self.namen) + 1
        self.namen[nr] = name
        return nr

    def erneuern(self, nr):
        self.stand += 1

    def entfernen(self, nr):
        del self.namen[nr]

    def qr(self, adresse):
        return "M4 4h1v1h-1z", 9


def erstellen(basis, data_dir, https, verbindung):
    @asynccontextmanager
    async def lifespan(app):
        app.state.laeuft = True
        yield
        app.state.laeuft = False

    app = FastAPI(lifespan=lifespan)
    app.state.verbunden = []

    @app.get("/")
    def start(request: Request):
        wer = request.scope["zuhause"]
        return HTMLResponse(f"<h1>Beispiel für {wer['name'] if wer else 'niemanden'}</h1>")

    @app.get("/umgebung")
    def umgebung(request: Request):
        request.scope["session"] = {"person": 999}  # darf „Zuhause“ nicht erreichen
        wer = request.scope["zuhause"]
        return {"wer": wer, "adresse": str(request.base_url), "ordner": data_dir.name}

    def stand():
        if getattr(app.state, "kaputt", False):
            raise RuntimeError("kaputt")
        punkte = [{"titel": "Zähler ablesen", "text": "bis Sonntag", "ziel": "/ablesen"}]
        return {"wert": "120 €", "text": "voraussichtliches Guthaben", "punkte": punkte}

    def suche(text):
        if getattr(app.state, "kaputt", False):
            raise RuntimeError("kaputt")
        seiten = [{"titel": "Zähler <1>", "text": "Seite", "ziel": "/zaehler"}]
        return [x for x in seiten if text.casefold() in x["titel"].casefold()]

    return {
        "name": "Beispiel",
        "text": "ein Baustein zum Testen",
        "symbol": "tabelle",
        "app": app,
        "stand": stand,
        "suche": suche,
        "leser": Leser(),
        "dienst": "homeassistant",
        "neu_verbunden": lambda: app.state.verbunden.append(verbindung("homeassistant")),
    }
