"""Sprachmodell über eine OpenAI-kompatible Schnittstelle, zum Beispiel OpenRouter oder Ollama."""

from __future__ import annotations

from app.dienste.abruf import Abruf, DienstFehler
from app.einstellungen import EingabeFehler, Verbindung

NAME = "Das Sprachmodell"
WARTEZEIT_S = 90.0
ANTWORT_MAX_TOKEN = 6000
FEHLER = {
    400: "Der Anbieter lehnt die Anfrage ab. Stimmt der Modellname?",
    402: "Das Guthaben beim Anbieter reicht nicht aus.",
    403: "Der Anbieter verweigert diese Anfrage.",
    404: "Unter dieser Adresse gibt es dieses Modell nicht.",
    429: "Der Anbieter nimmt gerade keine weiteren Anfragen an. Bitte später noch einmal.",
}


def modell_pruefen(roh: str) -> str:
    modell = roh.strip()
    if not modell:
        raise EingabeFehler("Bitte den Namen des Modells eingeben.")
    if len(modell) > 120 or not modell.isprintable() or " " in modell:
        raise EingabeFehler("Dieser Modellname kann nicht stimmen.")
    return modell


def fragen(
    v: Verbindung, modell: str, nachrichten: list[dict], transport=None, zeit: float = WARTEZEIT_S
) -> str:
    """Eine Anfrage, eine Antwort als Text."""
    kopf = {"Authorization": f"Bearer {v.schluessel}"}
    grund = {"model": modell, "messages": nachrichten}
    genau = {"max_tokens": ANTWORT_MAX_TOKEN, "response_format": {"type": "json_object"}}
    with Abruf(NAME, v, kopf, transport, zeit) as a:
        try:
            try:
                r = a.antwort("POST", "/chat/completions", json=grund | genau)
            except DienstFehler as e:
                if e.status != 400:
                    raise
                # Manche Modelle kennen die Zusätze nicht und lehnen dann ab, ohne zu rechnen
                r = a.antwort("POST", "/chat/completions", json=grund)
        except DienstFehler as e:
            raise DienstFehler(FEHLER.get(e.status, str(e)), e.status) from None
    try:
        text = r.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise DienstFehler("Unter dieser Adresse antwortet kein Sprachmodell.") from None
    return text if isinstance(text, str) else ""


def pruefen(v: Verbindung, modell: str, transport=None) -> None:
    """Eine Mini-Anfrage. Die Modellliste allein sagt nichts über Schlüssel und Guthaben."""
    fragen(v, modell, [{"role": "user", "content": 'Antworte nur mit {"ok": true}'}], transport, 30)
