# Einrichtung

Vor dem ersten Start steht nur `SECRET_KEY` fest, alles andere fragt der Assistent im Browser ab. Aufspielen: [BETRIEB.md](BETRIEB.md).

1. **Eigener Zugang:** Name und Passwort. Nur möglich, solange es noch keinen Zugang gibt, und nur mit dem Einmalcode aus dem Protokoll des Containers.
2. **Personen:** weitere Zugänge. Alle sehen und bearbeiten alles, nur die erste Person verwaltet Personen, Bereiche und Verbindungen.
3. **Bereiche:** jeder einzeln an oder aus. Ausgeschaltete erscheinen weder im Menü noch auf der Startseite.
4. **Verbindungen:** nur für die gewählten Bereiche. „Prüfen und speichern“ speichert erst, wenn die Gegenstelle antwortet. Bei Home Assistant danach Kalender und Sensoren aus der Liste wählen; passende Sensoren sind vorgeschlagen.
5. **Links:** eigene Links für die Startseite.

## Was die Verbindungen brauchen

| System | Schlüssel |
|---|---|
| Home Assistant | langlebiger Zugriffstoken, am besten von einem eigenen Benutzer ohne Verwalterrechte |
| Immich | API-Schlüssel mit den Rechten `memory.read`, `asset.read` und `asset.view` |
| Paperless (nur für Dokumente) | API-Token aus „Mein Profil“, ab Version 2.16. Das Konto braucht Rechte zum Ansehen und Hinzufügen von Dokumenten und zum Ansehen von Korrespondenten und Aufgaben. Nur wer bei einem Projekt das Schlagwort einschaltet, braucht auch Rechte zum Ansehen und Hinzufügen von Schlagwörtern und zum Ändern von Dokumenten. Öffnen eure Geräte Paperless unter einer anderen Adresse als der Server, trägst du diese als „Adresse für Links“ ein |
| Sprachmodell (für Lernen und Rezepte, freiwillig) | API-Schlüssel von OpenRouter, am besten mit Ausgabenlimit; passende Modelle sind schon ausgewählt. Über „Anderer Anbieter“ geht auch jede andere OpenAI-kompatible Schnittstelle, zum Beispiel Ollama. Im Netz suchen kann nur OpenRouter. Ein eigener Dienst ohne Anmeldung nimmt irgendein Wort als Schlüssel |

Die Schlüssel liegen verschlüsselt in der Datenbank und werden nach dem Speichern nicht wieder angezeigt.

## Haushalt

Der Bereich beginnt mit einer Liste von Vorschlägen zum Ankreuzen. Aufgaben und Geräte brauchen keine Verbindung. Einkaufsliste und Nachricht kommen über Home Assistant: Die Liste (zum Beispiel Bring) wählt ihr einmal unter „Haushalt → Einkauf“, die Nachricht stellt jede Person unter „Haushalt → Nachricht“ für sich ein. Sie kommt höchstens einmal am Tag und nur, wenn etwas fällig ist. War der Server zur gewählten Zeit aus, wird sie bis zu drei Stunden später nachgeholt.

## Astro

Unter „Einstellungen → Astro“ stehen Standort, Teleskop und die Nachricht aufs Handy. Der Standort lässt sich aus Home Assistant übernehmen. An den Wetterdienst Open-Meteo geht er nur auf eine Nachkommastelle gerundet (etwa zehn Kilometer), sonst nichts. Die Nachricht kommt über die Home-Assistant-App, zwischen 17 und 22 Uhr und höchstens einmal am Abend.

## Lernen

Funktioniert ohne Sprachmodell: mit den Startplänen, eigenen Lektionen, Links und Karten. Mit Sprachmodell entstehen Lernplan und Lektionen im Hintergrund, höchstens eine Lektion je Thema im Voraus. An den Anbieter gehen Thema, Ziel, Vorwissen, Inhalte der Lektionen, Quellen und Fragen an den Tutor, nie Namen oder Lernstände; der genaue Wortlaut ist vor jedem Auftrag zu sehen. Unter „Einstellungen → Verbindungen“ lässt sich je Aufgabe (Rezepte, Quellen sammeln, Plan schreiben, Lektionen und Tutor) ein Modell mit geschätztem Preis auswählen. „Immer das neueste der Reihe“ wechselt beim Anbieter von selbst auf das Nachfolgemodell. Eine feste Version bleibt; gibt es etwas Neueres, läuft sie ab oder ändert sich der Preis spürbar, steht dort ein Hinweis, gewechselt wird nur per Knopf.

Unter „Lernen → Einstellungen“ stehen die Grenzen im Monat für alle zusammen (Vorgabe 5 Dollar und 100 Anfragen) und für jede Person die Karten am Tag, die gewünschte Behaltensquote und die Kachel auf der Startseite.

Karten lassen sich je Thema als Textdatei mit Anki austauschen. Bilder, Töne und der Lernstand gehen nicht mit.

Weitere Startpläne sind Dateien in `app/lernplaene`.

## Finanzen

Am schnellsten geht es mit einem Kontoauszug als CSV: „Verträge → Aus Kontoauszug“ schlägt vor, was regelmäßig kommt und geht. Die Umsätze selbst werden nicht gespeichert.

Nach 15 Minuten ohne Aktivität fragt der Bereich noch einmal nach dem eigenen Passwort (`app/schutz.py`). Abschalten lässt sich das unter Einstellungen, Bereiche. Startseite und Suche liegen davor und zeigen deshalb nur Namen und Tage, nie Beträge. In der Datenbank und ihren Sicherungen stehen die Beträge unverschlüsselt.

## Dokumente

Als neu gilt, was seit dem Tag der ersten Verbindung in Paperless angekommen ist. Älteres holst du auf der Seite unter „Älteres durchsehen“ dazu, schneller geht es mit Regeln auf den Bestand. Die Steuermappe lädt als ZIP höchstens 300 Dokumente oder 300 MB.

## Bewusst fest

Sprache Deutsch, Euro, Zeitzone Europe/Berlin, Aufbau der Seiten, unterstützte Systeme. Ein allgemeiner Baukasten für Kacheln und Erweiterungen wäre viel Aufwand für einen Haushalt.
