#!/usr/bin/env bash
# Respaldo diario de los datos de Elo (volumen apoyo-data: apoyo.sqlite, sim_belo.sqlite, belo_link.sqlite).
# Usa la API online backup de SQLite (python3 stdlib): consistente con la app en marcha, nunca copia en caliente.
# Config por entorno (defaults seguros): ELO_VOLUME=elo_apoyo-data  BACKUP_DIR=/opt/elo-backups  RETENTION_DAYS=14
# NOTA: belo_link.sqlite guarda tokens CIFRADOS; sin BELO_TOKEN_KEY (en el .env de produccion) no se leen.
set -euo pipefail
umask 077
VOLUME="${ELO_VOLUME:-elo_apoyo-data}"; OUT="${BACKUP_DIR:-/opt/elo-backups}"; KEEP="${RETENTION_DAYS:-14}"
SRC="$(docker volume inspect "$VOLUME" --format '{{.Mountpoint}}')"
[ -d "$SRC" ] || { echo "volumen $VOLUME sin mountpoint" >&2; exit 1; }
mkdir -p "$OUT"; chmod 700 "$OUT"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"; WORK="$(mktemp -d "$OUT/.work.XXXXXX")"; trap 'rm -rf "$WORK"' EXIT
python3 - "$SRC" "$WORK" <<'PY'
import sqlite3, sys, glob, os
src, dst = sys.argv[1:3]
dbs = sorted(glob.glob(os.path.join(src, "*.sqlite")))
if not dbs: sys.exit("no hay *.sqlite en el volumen")
for p in dbs:
    s = sqlite3.connect(f"file:{p}?mode=ro", uri=True); d = sqlite3.connect(os.path.join(dst, os.path.basename(p)))
    s.backup(d)
    ok = d.execute("PRAGMA integrity_check").fetchone()[0]
    d.close(); s.close()
    if ok != "ok": sys.exit(f"integrity_check fallo en {p}: {ok}")
    print("respaldado", os.path.basename(p))
PY
FILE="$OUT/elo-data-$STAMP.tar.gz"
tar -czf "$FILE" -C "$WORK" .
chmod 600 "$FILE"
find "$OUT" -maxdepth 1 -name 'elo-data-*.tar.gz' -mtime +"$KEEP" -delete
echo "OK $FILE ($(stat -c %s "$FILE") bytes)"
