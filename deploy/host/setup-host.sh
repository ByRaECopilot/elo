#!/usr/bin/env bash
# Instala en el HOST (como root) respaldo diario + chequeo de salud + usuario de despliegue.
# Uso (en el servidor):  DEMO_DOMAIN=<dominio> [ALERT_CHAT_ID=<id>] [DEPLOY_PUBKEY="ssh-ed25519 ..."] bash setup-host.sh
# Si falta ALERT_CHAT_ID, se toma del vinculo de Telegram (rol owner; prefiere el espacio kind=owner, si no el mas reciente).
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "ejecuta como root" >&2; exit 2; }
: "${DEMO_DOMAIN:?define DEMO_DOMAIN}"; HERE="$(cd "$(dirname "$0")" && pwd)"; DIR=/opt/elo
install -m 755 "$HERE/elo-backup.sh" "$HERE/elo-restore-test.sh" "$HERE/elo-healthcheck.sh" /usr/local/sbin/
install -d -m 700 /etc/elo /opt/elo-backups /var/lib/elo-ops
if [ -z "${ALERT_CHAT_ID:-}" ]; then
  ALERT_CHAT_ID="$(python3 - "$(docker volume inspect elo_apoyo-data --format '{{.Mountpoint}}')/apoyo.sqlite" <<'PY'
import sqlite3, sys
c = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
r = c.execute("select l.chat_id from telegram_links l join spaces s on s.id=l.space_id where l.role='owner' order by (s.kind='owner') desc, l.linked_at desc limit 1").fetchone()
print(r[0] if r else "")
PY
)"
fi
[ -n "$ALERT_CHAT_ID" ] || { echo "sin ALERT_CHAT_ID: el dueño debe vincular Telegram o pasarlo por variable" >&2; exit 1; }
( umask 077; printf 'HEALTH_URL=https://%s/api/v1/health\nALERT_CHAT_ID=%s\n' "$DEMO_DOMAIN" "$ALERT_CHAT_ID" > /etc/elo/ops.env )
unit() { # nombre descripcion exec calendario
cat > "/etc/systemd/system/$1.service" <<U
[Unit]
Description=$2
[Service]
Type=oneshot
ExecStart=$3
U
cat > "/etc/systemd/system/$1.timer" <<U
[Unit]
Description=$2
[Timer]
$4
Persistent=true
[Install]
WantedBy=timers.target
U
}
unit elo-backup "Elo: respaldo diario" /usr/local/sbin/elo-backup.sh "OnCalendar=*-*-* 03:30:00"
unit elo-healthcheck "Elo: chequeo de salud" /usr/local/sbin/elo-healthcheck.sh "OnBootSec=2min
OnUnitActiveSec=5min"
if [ -n "${DEPLOY_PUBKEY:-}" ]; then
  id elo-deploy >/dev/null 2>&1 || useradd -m -s /bin/bash -G docker elo-deploy
  usermod -aG docker elo-deploy
  install -d -m 700 -o elo-deploy -g elo-deploy /home/elo-deploy/.ssh
  grep -qxF "$DEPLOY_PUBKEY" /home/elo-deploy/.ssh/authorized_keys 2>/dev/null || echo "$DEPLOY_PUBKEY" >> /home/elo-deploy/.ssh/authorized_keys
  chown elo-deploy:elo-deploy /home/elo-deploy/.ssh/authorized_keys; chmod 600 /home/elo-deploy/.ssh/authorized_keys
  chown -R elo-deploy:elo-deploy "$DIR"   # solo /opt/elo; /opt/dtegov y demas quedan intactos
  chmod 600 "$DIR/.env"
fi
systemctl daemon-reload
systemctl enable --now elo-backup.timer elo-healthcheck.timer
systemctl list-timers 'elo-*' --no-pager
