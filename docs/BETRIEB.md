# Betrieb

## Aufspielen

```bash
git clone https://github.com/TimoW1989/zuhause.git && cd zuhause
mkdir -p data
printf 'SECRET_KEY=%s\nHTTPS=\n' "$(openssl rand -hex 32)" > .env && chmod 600 .env
docker compose up -d --build
docker compose logs zuhause | grep Einmalcode
```

Danach `http://<Server>:8400` öffnen und dem [Assistenten](EINRICHTUNG.md) folgen. `data/` gehört dem Benutzer 1000, unter dem die App läuft.

## HTTPS

Ohne offene Ports: Caddy weist die Domain über einen DNS-Eintrag nach. Die Vorlage nutzt Cloudflare.

1. In der DNS-Verwaltung einen A-Eintrag `*` auf die Heimnetz-Adresse des Servers anlegen, ohne Proxy. Im Router die Domain vom DNS-Rebind-Schutz ausnehmen.
2. `cp https.env.example https.env && chmod 600 https.env` und `DOMAIN` eintragen. Den Token fragt `bash https/token.sh` verdeckt ab und prüft ihn.
3. In `.env` `HTTPS=1` und `BIND=127.0.0.1` setzen. Danach geht es nur noch über `https://zuhause.<Domain>`.
4. `docker compose --profile https up -d --build`

Alle Namen teilen sich ein Sammelzertifikat, in den öffentlichen Zertifikatslisten steht deshalb nur `*.<Domain>`.

### Weitere Dienste

Auch andere Dienste im Heimnetz bekommen so einen Namen mit Zertifikat: `https/weitere/beispiel.caddy.example` als `<name>.caddy` kopieren, Name und Ziel anpassen, `docker compose --profile https restart https`. Diese Dateien bleiben auf dem Server. Jeder Dienst braucht weiter seine eigene Anmeldung, „Zuhause“ schützt ihn nicht mit.

- **Home Assistant:** unter Einstellungen, System, Netzwerk, HTTP-Server „X-Forwarded-For vertrauen“ einschalten und die Adresse des Servers als vertrauenswürdigen Proxy eintragen.
- **Paperless-ngx:** `PAPERLESS_URL` auf den neuen Namen setzen, die alte Adresse bei Bedarf in `PAPERLESS_CSRF_TRUSTED_ORIGINS`.
- **Immich:** nichts nötig.

## Bausteine

Ein Baustein ist ein eigenes Python-Paket, das mit in „Zuhause“ läuft, unter eigener Adresse und mit derselben Anmeldung. So kann ein Teil privat bleiben, der nur zu einem Haushalt passt. Was er liefern muss, steht in `app/bausteine.py`, ein kleines Beispiel in `tests/beispiel/`.

1. Ein eigenes Abbild bauen, das auf `zuhause:latest` aufsetzt, das Paket nach `/app` legt und `BAUSTEINE=<Paketname>` setzt.
2. Es in `docker-compose.override.yml` als `image` des Dienstes `zuhause` eintragen. Diese Datei bleibt auf dem Server.
3. Den neuen Bereich unter Einstellungen, Bereiche einschalten.

Der Baustein legt seine Daten in `data/<Paketname>/` ab.

## Aktualisieren

```bash
git pull && docker compose --profile https up -d --build
```

## Sichern

„Zuhause“ kopiert seine Datenbank einmal am Tag nach `data/sicherung/`, im laufenden Betrieb und geprüft. Es bleiben:

- `tag-<Datum>.sqlite3`: die letzten sieben Tage
- `vor-<Datum>-stand-<Nummer>.sqlite3`: die letzten drei Kopien direkt vor einer Aktualisierung, die Tabellen ändert

Klappt eine Kopie nicht, steht der Grund im Protokoll (`docker compose logs zuhause`). Lässt sich vor einer Aktualisierung keine anlegen, startet die App nicht und ändert nichts.

Die Kopien liegen auf derselben Platte. Gegen einen Ausfall hilft nur, `data/` zusätzlich auf ein anderes Gerät zu sichern. Dafür am besten die Dateien aus `data/sicherung/` nehmen: `zuhause.sqlite3` allein kann im Betrieb unvollständig sein.

Bausteine legen ihre Daten in `data/<Paketname>/` ab und sind in diesen Kopien nicht enthalten.

`SECRET_KEY` getrennt aufbewahren: Ohne ihn lassen sich die gespeicherten Schlüssel nicht mehr lesen und müssen neu eingetragen werden.

### Zurücksichern

```bash
docker compose stop zuhause
mkdir -p data/beiseite && mv data/zuhause.sqlite3* data/beiseite/
cp data/sicherung/tag-<Datum>.sqlite3 data/zuhause.sqlite3
docker compose start zuhause
```

`mv` nimmt auch `-wal` und `-shm` mit, die nicht zur Kopie passen. `data/zuhause.sqlite3` muss danach dem Benutzer 1000 gehören. Eine ältere Kopie bringt die App beim Start selbst auf den neuen Stand. Umgekehrt startet eine ältere App nicht mit einer neueren Datenbank: Wer zu ihr zurück will, nimmt die Kopie `vor-…` von der Aktualisierung.

## Passwort vergessen

```bash
docker compose exec zuhause python -m app.personen "Name"
```

## Beispiel für n8n

`docs/beispiele/n8n-neue-versionen.json` stellt jeden Sonntag neue Versionen von Immich, Paperless, Home Assistant und n8n zusammen. Verschickt wird nichts; wer eine Nachricht möchte, hängt am Ende einen Home-Assistant-Knoten an. In n8n einen neuen Ablauf anlegen und über „Import from File“ laden. Es braucht keine Zugangsdaten. Geplante Läufe gibt es erst, wenn der Ablauf eingeschaltet ist. Der erste zeigt alles als neu, danach nur noch Änderungen; Läufe von Hand merken sich nichts.
