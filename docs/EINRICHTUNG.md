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

Die Schlüssel liegen verschlüsselt in der Datenbank und werden nach dem Speichern nicht wieder angezeigt.

## Haushalt

Der Bereich beginnt mit einer Liste von Vorschlägen zum Ankreuzen. Aufgaben und Geräte brauchen keine Verbindung. Einkaufsliste und Nachricht kommen über Home Assistant: Die Liste (zum Beispiel Bring) wählt ihr einmal unter „Haushalt → Einkauf“, die Nachricht stellt jede Person unter „Haushalt → Nachricht“ für sich ein. Sie kommt höchstens einmal am Tag und nur, wenn etwas fällig ist. War der Server zur gewählten Zeit aus, wird sie bis zu drei Stunden später nachgeholt.

## Astro

Unter „Einstellungen → Astro“ stehen Standort, Teleskop und die Nachricht aufs Handy. Der Standort lässt sich aus Home Assistant übernehmen. An den Wetterdienst Open-Meteo geht er nur auf eine Nachkommastelle gerundet (etwa zehn Kilometer), sonst nichts. Die Nachricht kommt über die Home-Assistant-App, zwischen 17 und 22 Uhr und höchstens einmal am Abend.

## Bewusst fest

Sprache Deutsch, Euro, Zeitzone Europe/Berlin, Aufbau der Seiten, unterstützte Systeme. Ein allgemeiner Baukasten für Kacheln und Erweiterungen wäre viel Aufwand für einen Haushalt.
