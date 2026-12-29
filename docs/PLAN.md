# Plan

## Ziel

Eine Startseite für den Haushalt, nutzbar auf Handy, iPad und PC, auch als Startseite im Browser. Sie zeigt, was ansteht, und führt in die Bereiche. Ein Bereich kommt nur hinein, wenn er sich selbst füllt oder einen festen Anlass hat.

## Entscheidungen

| Thema | Entscheidung |
|---|---|
| Technik | FastAPI, Jinja2, htmx, SQLite, ein Docker-Container |
| Zugriff | nur im Heimnetz, unterwegs per VPN, HTTPS ohne offene Ports |
| Anmeldung | eigener Zugang je Person mit Passwort, Passkey folgt; auf eigenen Geräten bleibt man angemeldet |
| Finanzen | fragen nach 15 Minuten Pause noch einmal nach |
| Nebenkosten | privater Baustein mit eigener Datenbank, läuft in derselben App mit derselben Anmeldung |
| Leser der Nebenkosten | persönlicher Link ohne Passwort, nur lesen, kein Weg ins Dashboard |
| Home Assistant | Drehscheibe für Energie, Müllabfuhr, Kalender, Einkaufsliste und Benachrichtigungen |
| Kalender | Google bleibt; Fristen kommen ohne Beträge in einen gemeinsamen Zusatzkalender |
| Dokumente | Paperless-ngx mit festen Regeln, Beträge und Fristen gelten erst nach Bestätigung |
| Design | hell und dunkel, folgt dem Gerät; Wochenleiste und Spalte je Person auf der Startseite |

## Reihenfolge

1. **Grundgerüst (gebaut):** Einrichtung, Anmeldung, Startseite, Links, Foto des Tages, Müllabfuhr, Steckstelle für Bausteine
2. **Astro und Energie (gebaut):** Bewertung der Nacht, beste Stunden, Mond, Objekte passend zum Teleskop, Wochenblick, Nachricht aufs Handy; Kachel mit Sonne, Haus, Akku und Netz
3. **Haushalt (gebaut):** Putzen, Wartung, Auto, Erinnerungen in einer Liste, Geräte mit Garantie, Einkaufsliste aus Home Assistant, Nachricht am Morgen
4. **Lernen (gebaut):** zehn Minuten am Tag, Themen frei wählbar, zwei Startpläne, auf Wunsch Inhalte vom Sprachmodell
5. **Dokumente:** Zuordnung des Bestands, Unterlagen je Bereich, Steuermappe
6. **Finanzen:** Jahresplan mit Rücklage, Verträge und Fristen, Sparziele, Kredit, Vermögen
7. **Hausprojekte (gebaut):** Ideen, Schritte mit Vorlagen, Angebote, Kosten, Lohnanteil für die Steuer, Gewährleistung
8. **Suche** über alle Bereiche

Jede Stufe ist für sich nutzbar. Die nächste beginnt, wenn die vorige im Alltag benutzt wird.

## Die Nebenkosten als Baustein

Sie passen nur zu einem bestimmten Haus und liegen deshalb in einem eigenen, privaten Repo. Beim Bauen kommen sie als Baustein dazu (`app/bausteine.py`). Ohne ihn taucht der Bereich nirgends auf.

„Zuhause“ gibt dem Baustein nur Name und Menü der angemeldeten Person, nie die Sitzung. Wer nur die Nebenkosten ansehen darf, hat keinen Zugang in „Zuhause“, sondern einen Link in den Baustein. Dessen Cookie gilt nur unter `/nebenkosten`.

`app/symbole.py`, `tokens.css`, `rahmen.css` und die Schrift liegen in beiden Repos gleich. Wer eine davon ändert, ändert beide.

## Lernen

Themen und Lernstand gehören einer Person. „Steht an“ und die Suche kennen die angemeldete Person nicht, deshalb hat Lernen eine eigene Kachel und liefert dort nichts. Bekommt die Suche die Person mit, gehören Themen, Lektionen und Karten hinein.

## Aus Stufe 1 noch offen

- Passkey als Anmeldung (braucht HTTPS im Betrieb)
- „Alles durchsuchen“ und Spalte je Person, sobald es Aufgaben und Dokumente gibt
