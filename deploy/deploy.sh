#!/usr/bin/env bash
# Despliegue idempotente de "Apoyo con propósito" en un servidor con SSH.
# Uso:   deploy/deploy.sh <host-ssh> <dominio> [ref-git]
# Env:   REPO_URL           (obligatoria solo en el primer deploy: URL git del repo de app/)
#        DEEPSEEK_KEY_FILE  (opcional: archivo LOCAL con la API key; se envía por stdin, jamás por argv ni log)
#        APP_DIR            (default /opt/apoyo)
# Prerrequisitos humanos: acceso SSH como root (o usuario con sudo sin password) y registro A
# <dominio> -> IP del servidor ya propagado (Caddy lo necesita para emitir el certificado).
set -euo pipefail

HOST="${1:?uso: deploy.sh <host-ssh> <dominio> [ref-git]}"
DOMAIN="${2:?uso: deploy.sh <host-ssh> <dominio> [ref-git]}"
REF="${3:-main}"
APP_DIR="${APP_DIR:-/opt/apoyo}"
REPO_URL="${REPO_URL:-}"

[[ "$DOMAIN" =~ ^[A-Za-z0-9.-]+$ ]] || { echo "Dominio inválido: $DOMAIN" >&2; exit 2; }
[[ "$REF" =~ ^[A-Za-z0-9._/-]+$ ]] || { echo "Ref inválida: $REF" >&2; exit 2; }
[[ -z "$REPO_URL" || "$REPO_URL" =~ ^[A-Za-z0-9@:/._~-]+$ ]] || { echo "REPO_URL inválida" >&2; exit 2; }

SSH=(ssh -o BatchMode=yes -o ConnectTimeout=10 "$HOST")

echo "==> DNS: $DOMAIN debe resolver a la IP del servidor"
SERVER_IP="$("${SSH[@]}" "curl -fsS https://api.ipify.org" 2>/dev/null || true)"
DNS_IP="$(getent hosts "$DOMAIN" 2>/dev/null | awk '{print $1; exit}' || true)"
if [[ -z "$DNS_IP" ]] && command -v nslookup >/dev/null; then
  DNS_IP="$(nslookup "$DOMAIN" 2>/dev/null | awk '/^Address/ && !/#/ {a=$2} END{print a}')"
fi
if [[ -n "$SERVER_IP" && "$DNS_IP" != "$SERVER_IP" ]]; then
  echo "AVISO: $DOMAIN resuelve a '${DNS_IP:-nada}' y el servidor es $SERVER_IP. Caddy no podrá emitir el certificado hasta que coincidan." >&2
  [[ "${FORCE:-0}" == "1" ]] || { echo "Aborto (FORCE=1 para continuar igualmente)." >&2; exit 3; }
fi

echo "==> Preparando servidor (Docker, firewall 22/80/443, código)"
"${SSH[@]}" bash -s -- "$APP_DIR" "$REPO_URL" "$REF" <<'REMOTE'
set -euo pipefail
APP_DIR="$1"; REPO_URL="$2"; REF="$3"
command -v docker >/dev/null || { curl -fsSL https://get.docker.com | sh; }
docker compose version >/dev/null
if command -v ufw >/dev/null; then
  ufw allow 22/tcp >/dev/null; ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null
  ufw status | grep -q inactive && ufw --force enable >/dev/null || true
fi
if [ ! -d "$APP_DIR/.git" ]; then
  [ -n "$REPO_URL" ] || { echo "Primer deploy: define REPO_URL" >&2; exit 4; }
  git clone "$REPO_URL" "$APP_DIR"
fi
cd "$APP_DIR"
git fetch --tags origin
git checkout "$REF"
git pull --ff-only origin "$REF" 2>/dev/null || true   # ref que es tag/sha: nada que avanzar
git rev-parse --short HEAD > .deployed-sha
REMOTE

echo "==> Secretos en el servidor ($APP_DIR/.env, modo 600, fuera del repo)"
# DEMO_DOMAIN se fija siempre; SESSION_SALT se genera UNA vez y se conserva (rotarla invalida sesiones).
"${SSH[@]}" bash -s -- "$APP_DIR" "$DOMAIN" <<'REMOTE'
set -euo pipefail
cd "$1"; touch .env; chmod 600 .env
setvar() { if grep -q "^$1=" .env; then sed -i "s|^$1=.*|$1=$2|" .env; else echo "$1=$2" >> .env; fi; }
setvar DEMO_DOMAIN "$2"
grep -q '^SESSION_SALT=.\+' .env || setvar SESSION_SALT "$(openssl rand -hex 32)"
REMOTE
if [[ -n "${DEEPSEEK_KEY_FILE:-}" ]]; then
  [[ -f "$DEEPSEEK_KEY_FILE" ]] || { echo "DEEPSEEK_KEY_FILE no existe" >&2; exit 5; }
  # La clave viaja por stdin; nunca aparece en argv, historial ni salida.
  "${SSH[@]}" "cd '$APP_DIR' && K=\$(tr -d '\r\n' ) && { grep -v '^DEEPSEEK_API_KEY=' .env > .env.new || true; printf 'DEEPSEEK_API_KEY=%s\n' \"\$K\" >> .env.new; chmod 600 .env.new; mv .env.new .env; }" < "$DEEPSEEK_KEY_FILE"
  echo "    DEEPSEEK_API_KEY actualizada"
else
  "${SSH[@]}" "grep -q '^DEEPSEEK_API_KEY=.\+' '$APP_DIR/.env'" && echo "    DEEPSEEK_API_KEY ya presente" \
    || echo "    AVISO: sin DEEPSEEK_API_KEY -> LLM deshabilitado (la app funciona igual)"
fi

echo "==> Build y arranque"
"${SSH[@]}" "cd '$APP_DIR' && docker compose up -d --build --remove-orphans && docker compose ps"

echo "==> Verificación https://$DOMAIN/api/health (hasta 3 min: emisión del certificado)"
for i in $(seq 1 36); do
  if BODY="$(curl -fsS --max-time 10 "https://$DOMAIN/api/health" 2>/dev/null)" && [[ "$BODY" == *'"status":"ok"'* ]]; then
    echo "OK: $BODY"
    echo "    sha desplegado: $("${SSH[@]}" "cat '$APP_DIR/.deployed-sha'")"
    exit 0
  fi
  sleep 5
done
echo "FALLO: no respondió ok. Diagnóstico:" >&2
"${SSH[@]}" "cd '$APP_DIR' && docker compose ps && docker compose logs --tail=40 caddy backend" >&2 || true
exit 1
