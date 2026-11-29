#!/usr/bin/env bash
# Despliegue de Elo en el servidor Hetzner (proyecto compose `elo` aislado en /opt/elo).
# Construye las imagenes EN ESTA PC y las sube por `docker save | ssh docker load` (el servidor no compila).
# Uso:  ELO_SSH_HOST=<usuario@host> SEC=<carpeta-de-secretos> bash deploy/deploy-hetzner.sh [dominio]
#       (host-ssh tambien puede pasarse como primer argumento; dominio por defecto: elo.raulvergara.com)
# Prerrequisitos: Docker local en marcha; clave SSH al host; secretos en $SEC (telegram.txt, deepseek.txt,
# firebase-web-config.txt). Genera y conserva session-salt.txt y telegram-webhook-secret.txt en $SEC.
# Ningun valor secreto se imprime. TELEGRAM_MODE se conserva del /opt/elo/.env existente (default: off).
set -euo pipefail
HOST="${1:-${ELO_SSH_HOST:-}}"; DOMAIN="${2:-elo.raulvergara.com}"
[ -n "$HOST" ] || { echo "Falta el host SSH. Uso: ELO_SSH_HOST=<usuario@host> SEC=<carpeta-de-secretos> bash deploy/deploy-hetzner.sh [host-ssh] [dominio]" >&2; exit 2; }
SEC="${SEC:?define SEC=<carpeta de secretos>}"; DIR=/opt/elo
cd "$(dirname "$0")/.."
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=10 "$HOST")
docker info >/dev/null 2>&1 || { echo "Docker local no responde: arranca Docker Desktop." >&2; exit 2; }

rd() { tr -d '\r\n \t' < "$SEC/$1"; }
F="$SEC/firebase-web-config.txt"
val() { grep -oE "$1\"?[[:space:]]*:[[:space:]]*\"[^\"]+\"" "$F" | grep -oE '"[^"]+"$' | tr -d '"'; }
for f in session-salt.txt telegram-webhook-secret.txt; do
  [ -s "$SEC/$f" ] || { openssl rand -hex 32 > "$SEC/$f"; }
done
MODE="$("${SSH[@]}" "grep -s '^TELEGRAM_MODE=' $DIR/.env | cut -d= -f2" || true)"; MODE="${MODE:-off}"

ENVF="$(mktemp)"  # no llamarla TMP: docker.exe la usa como directorio temporal; trap 'rm -f "$ENVF"' EXIT
{
  echo "DEMO_DOMAIN=$DOMAIN"
  echo "APP_ENV=prod"
  echo "PUBLIC_ORIGIN=https://$DOMAIN"
  echo "PUBLIC_BASE_URL=https://$DOMAIN"
  echo "SESSION_SALT=$(rd session-salt.txt)"
  echo "FIREBASE_PROJECT_ID=$(val projectId)"
  echo "VITE_FIREBASE_API_KEY=$(val apiKey)"
  echo "VITE_FIREBASE_AUTH_DOMAIN=$(val authDomain)"
  echo "VITE_FIREBASE_PROJECT_ID=$(val projectId)"
  echo "VITE_FIREBASE_APP_ID=$(val appId)"
  echo "LLM_ENABLED=1"; echo "LLM_MODEL=deepseek-chat"; echo "SCHEDULER_ENABLED=1"
  echo "DEEPSEEK_API_KEY=$(rd deepseek.txt)"
  echo "TELEGRAM_BOT_USERNAME=EloAgent_bot"
  echo "TELEGRAM_BOT_TOKEN=$(rd telegram.txt)"
  echo "TELEGRAM_WEBHOOK_SECRET=$(rd telegram-webhook-secret.txt)"
  echo "TELEGRAM_MODE=$MODE"
  echo "BELO_TOKEN_KEY=$(rd belo-token-key.txt)"
} > "$ENVF"
# Mover dinero real (ADR-0002): flag, espacio, topes, llave y herramientas viven SOLO en el .env del servidor; se conservan
# tal cual en cada despliegue (si no, un despliegue apagaria la funcion en silencio). Nada de esto se imprime.
"${SSH[@]}" "grep -E '^(VAULT_|BELO_WRITE_|APOYO_BELO_MOVES_|TWIN_ENABLED=|LOOPBACK_PASTE_|ORDERS_|BELO_CLIENT_)' $DIR/.env 2>/dev/null || true" >> "$ENVF"

echo "==> Build local (imagenes elo-backend / elo-frontend)"
COMPOSE_BAKE=false docker compose --env-file "$ENVF" build
echo "==> Subiendo imagenes"
# `docker save` a un pipe falla en Git Bash de Windows ("invalid output path"): se guarda a archivo y se transmite.
TAR="$ENVF.tar"; trap 'rm -f "$ENVF" "$TAR"' EXIT
docker save -o "$(cygpath -w "$TAR" 2>/dev/null || echo "$TAR")" elo-backend elo-frontend
gzip -c "$TAR" | "${SSH[@]}" "gunzip | docker load"
echo "==> Config en $DIR"
"${SSH[@]}" "mkdir -p $DIR && umask 077 && cat > $DIR/.env.new" < "$ENVF"
"${SSH[@]}" "cat > $DIR/docker-compose.yml" < docker-compose.yml
"${SSH[@]}" "cat > $DIR/Caddyfile" < Caddyfile
"${SSH[@]}" "cd $DIR && chmod 600 .env.new && mv .env.new .env && docker compose up -d --no-build --remove-orphans && docker compose ps"
