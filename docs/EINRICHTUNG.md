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
| Paperless (nur für Dokumente) | API-Token aus „Mein Profil“, ab Version 2.16. Das Konto braucht Rechte zum Ansehen und Hinzufügen von Dokumenten und zum Ansehen von Korrespondenten und Aufgaben. Öffnen eure Geräte Paperless unter einer anderen Adresse als der Server, trägst du diese als „Adresse für Links“ ein |
| Sprachmodell (nur für Lernen, freiwillig) | API-Schlüssel eines Anbieters mit OpenAI-kompatibler Schnittstelle, am besten mit Ausgabenlimit. Ein eigener Dienst ohne Anmeldung nimmt irgendein Wort als Schlüssel |

Die Schlüssel liegen verschlüsselt in der Datenbank und werden nach dem Speichern nicht wieder angezeigt.

## Astro

Unter „Einstellungen → Astro“ stehen Standort, Teleskop und die Nachricht aufs Handy. Der Standort lässt sich aus Home Assistant übernehmen. An den Wetterdienst Open-Meteo geht er nur auf eine Nachkommastelle gerundet (etwa zehn Kilometer), sonst nichts. Die Nachricht kommt über die Home-Assistant-App, zwischen 17 und 22 Uhr und höchstens einmal am Abend.

## Lernen

Funktioniert ohne Sprachmodell: mit den Startplänen, eigenen Lektionen, Links und Karten. Mit Sprachmodell entstehen Lernplan und Lektionen im Hintergrund, höchstens eine Lektion je Thema im Voraus. An den Anbieter gehen nur Thema, Ziel, Vorwissen und die Titel der Lektionen. Unter „Lernen → Einstellungen“ stehen die Anfragen im Monat mit Obergrenze (Vorgabe 100, gilt für alle), die Karten am Tag und die Kachel auf der Startseite.

Weitere Startpläne sind Dateien in `app/lernplaene`.

## Dokumente

Als neu gilt, was seit dem Tag der ersten Verbindung in Paperless angekommen ist. Älteres holst du auf der Seite unter „Älteres durchsehen“ dazu, schneller geht es mit Regeln auf den Bestand. Die Steuermappe lädt als ZIP höchstens 300 Dokumente oder 300 MB.

## Bewusst fest

Sprache Deutsch, Euro, Zeitzone Europe/Berlin, Aufbau der Seiten, unterstützte Systeme. Ein allgemeiner Baukasten für Kacheln und Erweiterungen wäre viel Aufwand für einen Haushalt.
