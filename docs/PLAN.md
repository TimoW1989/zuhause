# Plan

## Ziel

Eine Startseite für den Haushalt, nutzbar auf Handy, iPad und PC, auch als Startseite im Browser. Sie zeigt, was ansteht, und führt in die Bereiche. Ein Bereich kommt nur hinein, wenn er sich selbst füllt oder einen festen Anlass hat.

## Entscheidungen

| Thema | Entscheidung |
|---|---|
| Technik | FastAPI, Jinja2, htmx, SQLite, ein Docker-Container |
| Zugriff | nur im Heimnetz, unterwegs per VPN, HTTPS ohne offene Ports |
| Anmeldung | eigener Zugang je Person mit Passwort, dazu Face ID, Fingerabdruck oder Windows Hello (`app/passkey.py`); auf eigenen Geräten bleibt man angemeldet |
| Finanzen | fragen nach 15 Minuten Pause noch einmal nach, abschaltbar |
| Nebenkosten | privater Baustein mit eigener Datenbank, läuft in derselben App mit derselben Anmeldung |
| Leser der Nebenkosten | persönlicher Link ohne Passwort, nur lesen, kein Weg ins Dashboard |
| Home Assistant | Drehscheibe für Energie, Müllabfuhr, Kalender, Einkaufsliste und Benachrichtigungen |
| Kalender | Google bleibt; Fristen kommen ohne Beträge in einen gemeinsamen Zusatzkalender |
| Dokumente | Paperless-ngx mit festen Regeln, Beträge und Fristen gelten erst nach Bestätigung |
| Design | hell und dunkel, folgt dem Gerät; Wochenleiste und Spalte je Person auf der Startseite |

## Reihenfolge

1. **Grundgerüst (gebaut):** Einrichtung, Anmeldung, Startseite, Links, Foto des Tages, Müllabfuhr, Steckstelle für Bausteine
2. **Astro und Energie (gebaut):** Bewertung der Nacht, beste Stunden, Mond, Objekte passend zum Teleskop, Wochenblick, Nachricht aufs Handy, eine Seite je Objekt mit eigenen Aufnahmen und Notizen; Kachel mit Sonne, Haus, Akku und Netz
3. **Haushalt (gebaut):** Aufgaben nach Termin oder nach frei angelegten Bereichen (Räume, Garten, Auto, Papierkram) mit Stand von frisch bis fällig, mehrere Aufgaben auf einmal eintragen, feste Wochentage, Monatsfenster, Checklisten, ohne Termin, überspringen, „Wie viel am Tag?“ je Person, Pause für Urlaub oder einen Bereich, Geräte mit Garantie, Einkaufsliste aus Home Assistant, Nachricht am Morgen, Wochenrückblick (geschafft, liegen geblieben, was kommt) mit freiwilliger Nachricht am Sonntag. Bewusst ohne Punkte und Ranglisten
4. **Lernen (gebaut):** Stufenplan je Thema mit geprüften Quellen, Lektionen, Projekten und Prüfungen, Karteikarten nach dem Vorbild von Anki, allein oder zu zweit, auf Wunsch Recherche und Texte vom Sprachmodell
5. **Dokumente (gebaut):** neue Post aus Paperless einordnen, Regeln, Fristen und Beträge bestätigen, Unterlagen je Bereich, Steuermappe
6. **Finanzen (gebaut):** was im Monat frei bleibt, Vorschau mit Rücklage, Budget, Verträge und Fristen, Sparziele, Kredit, Vermögen, Vorschläge aus dem Kontoauszug
7. **Hausprojekte (gebaut):** Ideen, Schritte mit Vorlagen, Angebote, Kosten, Lohnanteil für die Steuer, Gewährleistung, Investitionsplan über sechs Jahre. Für Großes dazu Angebotsvergleich, Zahlungsplan, Nachträge, Unterlagen aus Paperless und ein Tagebuch
8. **Suche (gebaut)** über alle Bereiche, dazu eine gemeinsame Liste „Zu tun“ auf der Startseite
9. **Essen (gebaut):** ein Gericht je Tag, Rezepte per Link, Text, Foto oder von Hand, in Kategorien und als PDF, Kochansicht mit Wecker, Einkauf auf die Liste in Home Assistant. Bewusst ohne Kalorien, Sterne und Vorratsverwaltung

Jede Stufe ist für sich nutzbar. Die nächste beginnt, wenn die vorige im Alltag benutzt wird.

## Die Nebenkosten als Baustein

Sie passen nur zu einem bestimmten Haus und liegen deshalb in einem eigenen, privaten Repo. Beim Bauen kommen sie als Baustein dazu (`app/bausteine.py`). Ohne ihn taucht der Bereich nirgends auf.

„Zuhause“ gibt dem Baustein nur Name und Menü der angemeldeten Person, nie die Sitzung. Wer nur die Nebenkosten ansehen darf, hat keinen Zugang in „Zuhause“, sondern einen Link in den Baustein. Dessen Cookie gilt nur unter `/nebenkosten`.

`app/symbole.py`, `tokens.css`, `rahmen.css` und die Schrift liegen in beiden Repos gleich. Wer eine davon ändert, ändert beide.

## Lernen

Der Lernstand gehört immer einer Person. Ein Thema kann gemeinsam sein: Plan, Lektionen und Quellen sind dann geteilt, Notizen, Karten im Stapel und eigene Karten nicht. Lernen hat eine eigene Kachel; unter „Zu tun“ kommt nur ein fertiger Plan, der auf die Freigabe wartet, oder eine Recherche, die nicht weiterkommt, und nur bei der Person, die sie bestellt hat. Name, Ziel und Zeit eines geteilten Themas ändert nur, wer es angelegt hat.

**Recherche** (`app/recherche.py`) in drei Schritten, jeder gesichert: Ein günstiges Modell sucht im Netz, `app/quellenpruefung.py` prüft jede Quelle selbst (Webseite erreichbar und Titel passend, YouTube über oEmbed, Bücher über die DNB), ein stärkeres Modell schreibt ohne Suche den Plan als JSON. Geprüft wird vor dem Planen, damit der Plan nur Bestätigtes nennen kann. Suchen geht nur mit OpenRouter; andere Anbieter schreiben Pläne ohne Quellen. Seiten, die automatische Abrufe ablehnen, fallen weg, das wird nicht umgangen.

**Kosten** (`app/ki.py`): Vor jeder Anfrage steht die Schätzung im Buch, danach der genannte Betrag. Preise kommen aus der Modellliste des Anbieters und stehen nie im Programm. Gescheitertes ohne Kosten zählt nicht zur Anfragengrenze; nach zehn Fehlschlägen in einer Stunde ist Pause. Welche Modellreihen die Einstellungen anbieten und empfehlen, steht nur in `app/modellwahl.py`; der Preis bei der Auswahl wird notiert, damit eine Änderung auffällt. Geldgrenze und Anfragengrenze gelten für Lernen und Rezepte zusammen. Bei OpenRouter verlangt das Dashboard zuerst Anbieter ohne Speicherung (`zdr`), sonst wenigstens solche, die keine Daten sammeln; für die Suchmaschine dahinter gilt das nicht.

**Karten** (`app/lernkarten.py`): Den Zeitplan rechnet FSRS (Paket `fsrs`) in ganzen Tagen und ohne Zufall, damit der Knopf genau den Termin nennt, der dann gilt. Zwei Abfragen derselben Karte kommen nie am selben Tag. Ist mehr als das Doppelte der Tagesmenge fällig, bleiben neue Karten weg, bis aufgeholt ist oder jemand „Trotzdem neue lernen“ tippt. Keine Serien, Punkte oder Ranglisten.

## Astro

`app/astro.py` rechnet ohne Netz, das Wetter kommt von Open-Meteo.

- **Freie Sicht:** Je Himmelsrichtung steht in den Einstellungen, bis wie viel Grad Haus und Bäume reichen, dazwischen gleichmäßig. Vorschläge, Zeitplan, Mond und Anlässe halten sich daran.
- **Zeitplan:** zwei oder drei Ziele nacheinander, jedes mindestens 90 Minuten. Der Gewinn zählt mit der Wurzel der Zeit, deshalb lohnt ein Wechsel, aber kein ständiger. Unter drei Stunden gibt es keinen Plan.
- **Wetter:** Hohe Wolken zählen zu 70 % (`SCHLEIER`, geschätzt), nie schlechter als die gemeldete Gesamtbewölkung. Tau aus Abstand zum Taupunkt und Wind.
- **Anlässe** (`app/himmel.py`): Finsternisse ein Jahr voraus, Begegnungen und Sternschnuppen sechs Wochen, nur was vom Standort zu sehen ist.
- **Bilder:** aus einem Immich-Album, das jemand auswählt. Das Objekt wird aus dem Dateinamen vermutet, bestätigt wird immer von Hand. Gespeichert wird nur die Kennung, durchgereicht werden nur Bilder aus dem Album oder aus einer Aufnahme.

## Dokumente

Alles bleibt in Paperless, „Zuhause“ merkt sich nur Nummer, Titel, Absender, Datum und was ein Mensch bestätigt hat. Beträge und Fristen findet `app/fundstellen.py` mit festen Mustern, sie sind Vorschläge mit Textstelle. Regeln schlagen Bereich und Steuerthema vor, abgelegt wird erst mit einem Tipp.

`suche.QUELLEN` durchsucht nur Titel und Absender des Eingeordneten, ohne Netz. Der Volltext läuft über Paperless und steht unter `/dokumente/suche?q=…`.

## Essen

Zutaten stehen als Text im Rezept, eine je Zeile. Gerechnet wird erst beim Anzeigen (`app/zutaten.py`). „Zuletzt gekocht“ ergibt sich aus dem Wochenplan. Das heutige Gericht hat eine eigene Kachel und steht deshalb nicht noch einmal unter „Zu tun“; in die Nachricht am Morgen kommt es auf Wunsch.

**Rezept holen** (`app/rezeptauftrag.py`): Zuerst liest das Dashboard, was die Seite maschinenlesbar mitliefert (JSON-LD, sonst Mikrodaten). Fehlt das, liest auf Knopfdruck das Sprachmodell den Text; Grenzen und Kosten teilt es sich mit dem Lernen. Gespeichert wird erst nach dem Prüfschritt. Mengen und Zutaten vom Modell werden dort mit dem Originaltext verglichen und sonst markiert, bei Fotos gibt es keinen Vergleich. Nicht gespeicherte Entwürfe verschwinden, sobald nach sieben Tagen wieder etwas geholt wird.

**Fremde Adressen** (`app/dienste/fremdseite.py`): nur http und https auf den üblichen Ports, nur öffentliche Adressen, verbunden wird genau mit der geprüften, jede Weiterleitung wird neu geprüft. Bilder gehen durch `app/bilder.py`, das alles außer dem Bild und seiner Ausrichtung entfernt.

**Sammlung** (`app/essen_kategorien.py`): Kategorien gehören dem Haushalt, die mitgelieferten sind nur ein Anfang. Je Kategorie ist eingestellt, ob der Wochenplan sie vorschlägt und ob die Mengen im Original bleiben (Backen). Vorschläge aus Name und Seite bestätigt immer ein Mensch. Die Menge ist eine Zahl plus Einheit; ohne Einheit sind es Portionen, nur die werden auf zwei umgerechnet. Kuchen und Desserts stehen zusätzlich zum Gericht im Plan (`essen_dazu`), damit der Einkauf und sein Schutz vor Doppeltem unverändert für sie gelten.

**Weitergeben** (`app/rezeptpdf.py`): Das PDF setzt der Server mit fpdf2, ohne Netz, mit Grenzen für Seiten und Zeit. Darin steht nur das Rezept, keine Namen, keine Adresse des Dashboards, kein „zuletzt gekocht“. Einen öffentlichen Link gibt es nicht. Die Schrift kennt nur westeuropäische Zeichen, anderes wird ersetzt. Vom Home-Bildschirm gestartet läuft alles über das Teilen-Menü, weil iOS ein PDF sonst ohne Weg zurück zeigt.

**Einkauf:** Je Woche und Zutat merkt sich das Dashboard, welcher Bedarf schon verschickt ist. Ein zweiter Tipp schickt nichts, ein neues Gericht nur, was noch fehlt. Steht der eigene Eintrag noch offen und unverändert auf der Liste, bekommt er stattdessen die Gesamtmenge (`app/nachkauf.py`). Erkannt wird er an der Kennung aus Home Assistant; was jemand von Hand eingetragen oder geändert hat, bleibt.

## Bedienung

**Leiste** (`menue()` in `app/web.py`): Am Handy stehen unten Start, zwei Bereiche nach Wahl der Person, der runde Knopf „Eintragen“ und „Alles“. Auf dem quer gehaltenen iPad stehen oben drei Bereiche, am PC alle. „Alles“ (`/mehr`) zeigt jeden Bereich mit seinem Stand und seinen Unterseiten (`UNTERSEITEN` in `app/routes/menue.py`); eine neue Unterseite gehört dorthin und in die Reiter des Bereichs.

**Eintragen** öffnet am Handy ein Blatt über der Leiste. Ausgabe und Einkauf gehen gleich darin, der Rest führt ins passende Formular. Ohne JavaScript ist es die Seite `/eintragen`.

**Startseite am Handy:** Jede Kachelvorlage bringt eine kurze Fassung mit (Makro `handykachel`). Hat sie nichts zu sagen, fällt sie weg. Die Astro-Kachel fehlt auf allen Geräten, wenn die Nacht unter der eingestellten Punktzahl bleibt (Vorgabe 40) oder die Vorhersage fehlt. Welche Kacheln erscheinen, wählt jede Person für sich.

**Einstellungen** sind eine Liste nach Gruppen, auch Verbindungen, Astro und Nachrichten stehen dort. Jeder Dienst hat seine eigene Seite. Ein gespeicherter Schlüssel wird nie angezeigt, aber als gespeichert benannt und lässt sich ersetzen.

## Startseite und Suche

Was noch nicht eingerichtet ist (Kalender, Sensoren, Standort, Paperless, Immich, Einkaufslisten), steht in einer Karte „Noch einzurichten“ statt als Hinweis in jeder Kachel. Verbindungen sieht dort nur, wer verwaltet.

Die Suche nimmt die Artikel der Einkaufslisten aus Home Assistant dazu: aus dem kurzen Speicher, sonst mit zwei Sekunden Geduld. Antwortet Home Assistant nicht, sucht der Rest ohne sie. Ein Baustein kann eigene Treffer beisteuern (`suche` in `app/bausteine.py`).

**Hinweise fürs Haus** (`app/hausmeldungen.py`): Müll steht draußen, Unwetterwarnung und Wartung nach Messwert lesen nur mit. Welche Werte aus Home Assistant zählen, wählt man unter Verbindungen aus, im Programm steht keine Kennung.

## Große Projekte

Vergleich, Zahlungsplan, Nachträge, Unterlagen und Tagebuch erscheinen auf der Projektseite erst, wenn es dafür etwas gibt. Ein Regal bleibt eine Schrittliste.

- **Eine Stelle rechnet:** `kosten` in `app/projekte.py` zählt das Geld eines Projekts zusammen, Investitionsplan und Finanzen lesen das Ergebnis. `tests/test_grossprojekt.py` spielt eine Heizung vom ersten Angebot bis zum Abschluss durch und vergleicht nach jedem Schritt Projekt, Plan, Finanzen und Steuer.
- **Auftrag:** angenommenes Angebot plus freigegebene Nachträge. Angefragte Nachträge und geschätzte Aufschläge für fehlende Leistungen zählen nur im teuren Fall. Die Schlussrechnung schließt den Auftrag, ein Rest zählt dann nicht mehr.
- **Nichts doppelt:** Eine Rechnung ersetzt ihre geplante Zahlung. Was keinem Auftrag zugeordnet ist, wird gegen den offenen Rest gerechnet, bis es jemand zuordnet oder als zusätzlich markiert.
- **Rücknahme:** Ohne Zuschlag ruhen die geplanten Zahlungen des Angebots und gelten wieder, sobald es ihn erneut bekommt.
- **Skonto und Einbehalt:** `betrag` ist immer das, was fließt. Der Einbehalt ist ein eigener Eintrag mit eigenem Termin, sein Lohn zählt im Jahr der Auszahlung.
- **Unterlagen:** Verweise auf Paperless, die Dateien bleiben dort. Das Schlagwort je Projekt ist aus, bis es jemand einschaltet; entfernt wird nur eines, das „Zuhause“ selbst gesetzt hat. Beträge aus dem Text sind Vorschläge.
- **Tagebuch:** Fotos liegen verkleinert und ohne Aufnahmeort in der Datenbank und damit in der Sicherung, höchstens 6 je Eintrag und 120 je Projekt.
- **Fristen** für Abnahme und Gewährleistung trägt ein Mensch ein, übliche Jahre sind nur ein Vorschlag.

## Investitionsplan

Jeder Betrag hat genau eine Heimat: Das Projekt besitzt Kosten, Förderung und Zahlungstermine, die Finanzen lesen sie nur. Gerechnet wird in `app/investition_rechnen.py` (rein, ohne Datenbank), verbunden in `app/investition.py`.

- **Heute frei** = Konten mit „zählt für Vorhaben“ − Notgroschen − Vorhandenes der übrigen Sparziele. Was seit dem letzten Kontostand bezahlt wurde oder angekommen ist, wird abgeglichen, bis ein neuer Stand eingetragen ist.
- **Alter Kontostand:** Ein Tag, an dem nichts passiert, ändert den Plan nicht. Die Jahre zählen deshalb auch die Monate zwischen Kontostand und heute, höchstens drei, geschätzt nach den Verträgen und so benannt. „Heute frei“ bleibt bei dem, was wirklich auf den Konten war, und ist ab einem Monat sichtbar veraltet, mit dem Weg „Stand eintragen“ daneben.
- **Sechs Jahre** ab heute. Dazu kommt die Rücklage der vollen Monate (steht der Kontostand im laufenden, bringt der nichts mehr), Förderung erst im Jahr der Auszahlung. Ein Minus geht ins nächste Jahr mit.
- **Kosten:** bezahlte und geplante Zahlungen stecken in der Schätzung und zählen nicht dazu. Sind alle Gewerke vergeben, gelten die Aufträge. Fertige und verworfene Vorhaben zählen nur noch mit offenen Rechnungen.
- **Finanzierung:** Der Kreditbetrag kommt im Jahr des Vorhabens, die Rate senkt die Rücklage ab dem Folgejahr. Ein eingetragener Kredit zum Vorhaben ersetzt sie.
- Die Reihenfolge bestimmen die Menschen, es gibt keine Punktzahl. Kosten sind ohne zweites Schloss sichtbar, alles aus den Finanzen erst danach.

Später: Folgekosten und Ersparnisse, unregelmäßige Einnahmen, Kredit direkt aus der Finanzierung anlegen.

## Zwischen den Bereichen

Nichts wird doppelt eingetippt: Ein eingeordnetes Dokument lässt sich als Rechnung oder Angebot in ein Projekt, als Gerät mit Garantie oder als Vertrag übernehmen (`?dokument=<Nummer>` an den Formularen, gefüllt aus `dokumente.uebernahme`). Hat ein Dokument eine Frist zum Zahlen und im Projekt eine Rechnung, erledigt „bezahlt“ auf der einen Seite auch die andere, und unter „Zu tun“ kommt es nur einmal (`Punkt.gleich`). Bei mehreren offenen Rechnungen zu einem Dokument entscheidet ein Mensch. Die Steuermappe nimmt die Lohnanteile der Projektrechnungen als Tabelle mit; was Paperless nicht als Datei liefert, steht darin als fehlend. Im Menü stehen die eigenen Bereiche vor den Bausteinen, weil unten am Handy nur vier Platz haben.

## Aus Stufe 1 noch offen

