#!/usr/bin/env bash
# Chequeo de salud de Elo cada 5 min (timer). Avisa por Telegram al caer (2 fallos seguidos) y al volver.
# Config (archivo /etc/elo/ops.env, modo 600, o entorno):
#   HEALTH_URL        (def https://$DEMO_DOMAIN/api/v1/health)   ELO_ENV=/opt/elo/.env (TELEGRAM_BOT_TOKEN)
#   ALERT_CHAT_ID     chat de Telegram del dueño
#   STATE_DIR=/var/lib/elo-ops    FAILS_BEFORE_ALERT=2
# Uso: elo-healthcheck.sh [--test]   (--test envia un mensaje que dice "prueba" y sale)
set -uo pipefail
_H="${HEALTH_URL:-}"; _A="${ALERT_CHAT_ID:-}"  # el entorno gana sobre el archivo (pruebas)
[ -f /etc/elo/ops.env ] && . /etc/elo/ops.env
HEALTH_URL="${_H:-${HEALTH_URL:-}}"; ALERT_CHAT_ID="${_A:-${ALERT_CHAT_ID:-}}"
ELO_ENV="${ELO_ENV:-/opt/elo/.env}"; STATE_DIR="${STATE_DIR:-/var/lib/elo-ops}"; N="${FAILS_BEFORE_ALERT:-2}"
HEALTH_URL="${HEALTH_URL:?define HEALTH_URL en /etc/elo/ops.env}"; : "${ALERT_CHAT_ID:?define ALERT_CHAT_ID}"
mkdir -p "$STATE_DIR"; umask 077
TOKEN="$(grep -s '^TELEGRAM_BOT_TOKEN=' "$ELO_ENV" | cut -d= -f2- | tr -d '\r\n"')"
notify() {  # el token va por --config/stdin, no por argv visible en ps
  printf 'url = "https://api.telegram.org/bot%s/sendMessage"\n' "$TOKEN" | curl -s -m 15 -o /dev/null -K - \
    --data-urlencode "chat_id=$ALERT_CHAT_ID" --data-urlencode "text=$1" -w '%{http_code}'
}
if [ "${1:-}" = "--test" ]; then echo "telegram http=$(notify 'Elo: prueba de aviso de caida (mensaje de prueba, no es una caida real).')"; exit 0; fi
F="$STATE_DIR/fails"; D="$STATE_DIR/down"; fails="$(cat "$F" 2>/dev/null || echo 0)"
if [ "$(curl -s -m 10 -o /dev/null -w '%{http_code}' "$HEALTH_URL")" = "200" ]; then
  echo 0 > "$F"
  if [ -f "$D" ]; then notify "Elo VOLVIO: $HEALTH_URL responde 200 (caida desde $(cat "$D"))." >/dev/null; rm -f "$D"; fi
else
  fails=$((fails+1)); echo "$fails" > "$F"
  if [ "$fails" -ge "$N" ] && [ ! -f "$D" ]; then date -u +%FT%TZ > "$D"; notify "Elo CAIDO: $HEALTH_URL fallo $fails veces seguidas." >/dev/null; fi
fi
