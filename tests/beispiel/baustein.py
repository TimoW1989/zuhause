"""Kleinster denkbarer Baustein für die Tests."""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse


def erstellen(basis, data_dir, https):
    @asynccontextmanager
    async def lifespan(app):
        app.state.laeuft = True
        yield
        app.state.laeuft = False

    app = FastAPI(lifespan=lifespan)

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

    return {
        "name": "Beispiel",
        "text": "ein Baustein zum Testen",
        "symbol": "tabelle",
        "app": app,
        "stand": stand,
        "zugaenge": "/zugaenge",
    }
