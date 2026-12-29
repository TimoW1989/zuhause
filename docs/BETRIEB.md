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

1. In der DNS-Verwaltung `zuhause.<Domain>` und `nebenkosten.<Domain>` als A-Eintrag auf die Heimnetz-Adresse des Servers zeigen lassen, ohne Proxy. Löst der Router die Namen nicht auf, dort eine Ausnahme vom DNS-Rebind-Schutz eintragen.
2. `cp https.env.example https.env && chmod 600 https.env`, Domain und Token eintragen.
3. In `.env` `HTTPS=1` setzen. Danach geht die Anmeldung nur noch über die HTTPS-Adresse.
4. `docker compose --profile https up -d --build`

## Mit der Nebenkosten-App verbinden

In deren `.env` beide Werte setzen und sie neu starten:

```
ZUHAUSE_URL=https://zuhause.example.org
ZUHAUSE_SCHLUESSEL=<openssl rand -hex 32>
```

Denselben Schlüssel in „Zuhause“ unter Einstellungen, Verbindungen eintragen. Persönliche Links zum Ansehen gelten unverändert weiter, auch unter der bisherigen Adresse.

## Aktualisieren

```bash
git pull && docker compose --profile https up -d --build
```

## Sichern

`data/` enthält alles. Während die App läuft, eine saubere Kopie ziehen:

```bash
docker compose exec zuhause python -c "import sqlite3; sqlite3.connect('data/zuhause.sqlite3').execute(\"VACUUM INTO 'data/sicherung.sqlite3'\")"
```

`SECRET_KEY` getrennt aufbewahren: Ohne ihn lassen sich die gespeicherten Schlüssel nicht mehr lesen und müssen neu eingetragen werden.

## Passwort vergessen

```bash
docker compose exec zuhause python -m app.personen "Name"
```
