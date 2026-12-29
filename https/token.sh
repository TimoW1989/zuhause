#!/bin/bash
# Fragt den Cloudflare-Token verdeckt ab, prüft ihn und legt ihn in https.env ab.
set -euo pipefail
cd "$(dirname "$0")/.."
domain=$(sed -n 's/^DOMAIN=//p' https.env)
[ -n "$domain" ] || { echo "In https.env fehlt DOMAIN."; exit 1; }
read -rsp "Cloudflare-Token für $domain (Eingabe bleibt unsichtbar): " token
echo
[[ "$token" =~ ^[A-Za-z0-9_-]{20,}$ ]] || { echo "Das sieht nicht nach einem Token aus."; exit 1; }
# Über die Standardeingabe, damit der Token in keiner Prozessliste steht
antwort=$(printf 'header = "Authorization: Bearer %s"\n' "$token" |
  curl -sS -m 20 -K - "https://api.cloudflare.com/client/v4/zones?name=$domain")
grep -q "\"name\":\"$domain\"" <<<"$antwort" || {
  echo "Cloudflare lehnt den Token ab, oder er gilt nicht für $domain. Nichts gespeichert."
  exit 1
}
umask 077
neu=$(mktemp ./https.env.XXXXXX)
grep -v '^CLOUDFLARE_API_TOKEN=' https.env >"$neu"
printf 'CLOUDFLARE_API_TOKEN=%s\n' "$token" >>"$neu"
mv "$neu" https.env
echo "Der Token passt und ist gespeichert."
