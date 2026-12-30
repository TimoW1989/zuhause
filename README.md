# Zuhause

Persönliches Dashboard für den Haushalt, selbst gehostet: was heute ansteht, Finanzen, Haushalt, Dokumente, Astrofotografie und eigene Links. Oberfläche und Doku sind auf Deutsch.

**Stand:** Das Grundgerüst läuft: Einrichtung, Anmeldung, Startseite mit Wochenleiste, Müllabfuhr aus Home Assistant, Foto des Tages aus Immich, Energie auf einen Blick, Astro-Vorhersage für die Nacht, Haushalt mit Aufgaben in eigenen Bereichen, Geräten und Einkaufsliste, Essen mit Wochenplan, Rezepten und Kochansicht, Finanzen mit Budget, Verträgen und Sparzielen, Dokumente aus Paperless mit Fristen und Steuermappe, Hausprojekte, Lernen mit Stufenplänen, geprüften Quellen und Karteikarten, eigene Links und eine Steckstelle für private Bausteine. Was folgt, steht in [docs/PLAN.md](docs/PLAN.md), das Aufspielen in [docs/BETRIEB.md](docs/BETRIEB.md).

Die App ist auf einen bestimmten Haushalt zugeschnitten. Was fest eingebaut und was einstellbar ist, steht in [docs/EINRICHTUNG.md](docs/EINRICHTUNG.md).

## Entwickeln

```powershell
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\playwright install chromium
git config core.hooksPath .githooks
$env:SECRET_KEY = "nur-fuer-die-entwicklung-mindestens-32-zeichen"
.venv\Scripts\uvicorn app.main:create_app --factory --reload
```

Dazu eine Datei `.privat-woerter` anlegen: eigene Namen, Domain und Ort, je Zeile ein Wort. Vor jedem Push sucht `tools/privat.py` danach.

Bilder aller Seiten in allen Größen legen die Browsertests ab, wenn `BILDER` auf einen Ordner zeigt.

## Prüfen

```powershell
.venv\Scripts\python -m tools.privat
.venv\Scripts\ruff check .
.venv\Scripts\ruff format --check .
.venv\Scripts\pytest
.venv\Scripts\pytest e2e
```

GitHub prüft bei jedem Push dasselbe, dazu bekannte Schwachstellen und den Container. `main` nimmt nur Commits an, die diese Prüfung bestanden haben: zuerst einen Branch pushen, nach grüner Prüfung zusammenführen.
