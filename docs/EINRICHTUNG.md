# Einrichtung

Vor dem ersten Start steht nur `SECRET_KEY` fest, alles andere fragt der Assistent im Browser ab. Aufspielen: [BETRIEB.md](BETRIEB.md).

1. **Eigener Zugang:** Name und Passwort. Nur möglich, solange es noch keinen Zugang gibt, und nur mit dem Einmalcode aus dem Protokoll des Containers. Wer die Nebenkosten-App schon nutzt, nimmt hier denselben Namen wie dort.
2. **Personen:** weitere Zugänge. Alle sehen und bearbeiten alles, nur die erste Person verwaltet Personen, Bereiche und Verbindungen.
3. **Bereiche:** jeder einzeln an oder aus. Ausgeschaltete erscheinen weder im Menü noch auf der Startseite.
4. **Verbindungen:** nur für die gewählten Bereiche. „Prüfen und speichern“ speichert erst, wenn die Gegenstelle antwortet. Bei Home Assistant danach die Kalender aus der Liste wählen.
5. **Links:** eigene Links für die Startseite.

## Was die Verbindungen brauchen

| System | Schlüssel |
|---|---|
| Home Assistant | langlebiger Zugriffstoken, am besten von einem eigenen Benutzer ohne Verwalterrechte |
| Immich | API-Schlüssel mit den Rechten `memory.read`, `asset.read` und `asset.view` |
| Nebenkosten | derselbe Wert wie `ZUHAUSE_SCHLUESSEL` in der `.env` der Nebenkosten-App |

Die Schlüssel liegen verschlüsselt in der Datenbank und werden nach dem Speichern nicht wieder angezeigt.

## Bewusst fest

Sprache Deutsch, Euro, Zeitzone Europe/Berlin, Aufbau der Seiten, unterstützte Systeme. Ein allgemeiner Baukasten für Kacheln und Erweiterungen wäre viel Aufwand für einen Haushalt.
