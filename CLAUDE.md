# Zuhause

Persönliches Haushalts-Dashboard: FastAPI, Jinja2, htmx, SQLite, ein Docker-Container.

**Vor jeder Arbeit lesen:** `docs/PLAN.md`; falls vorhanden auch `PRIVAT.md` (nur lokal: Zielrechner, Links, Startpunkt).

## Regeln

- Das Repo ist öffentlich. Keine Namen, Orte, Domains, Adressen, E-Mails, Beträge oder Dokumentinhalte aus dem echten Haushalt, auch nicht in Commit-Texten, Tests oder Bildern. Beispiele sind erfunden.
- Zugangsdaten nur in `.env` oder in der Datenbank auf dem Server, nie im Browser und nie im Log.
- Nie `--no-verify`. Auf `main` nur über einen Branch mit grüner Prüfung.
- Jede neue Seite kommt in `SEITEN` von `e2e/test_groessen.py` und muss auf Handy, iPad und PC passen, hell und dunkel.
- Ein Bereich kommt nur hinein, wenn er sich selbst füllt oder einen festen Anlass hat.
- Ein neuer Bereich steht in `einstellungen.BEREICHE` (Menü, Kachel) und liefert Fälliges in `app/anstehend.py` und Treffer in `app/suche.py`. Sein Stil liegt in `app/static/css/<bereich>.css`.
- Oberfläche, Doku und Commits auf Deutsch.
