#!/usr/bin/env bash
# Prueba de restauracion: extrae un respaldo (el mas reciente o $1) en un tmp y abre cada base.
# Uso: bash elo-restore-test.sh [archivo.tar.gz]     Restauracion real: ver spec/operations/deploy-hetzner.md
set -euo pipefail
OUT="${BACKUP_DIR:-/opt/elo-backups}"
FILE="${1:-$(ls -1t "$OUT"/elo-data-*.tar.gz | head -1)}"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
tar -xzf "$FILE" -C "$T"
python3 - "$T" <<'PY'
import sqlite3, sys, glob, os
for p in sorted(glob.glob(sys.argv[1] + "/*.sqlite")):
    c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    n = [r[0] for r in c.execute("select name from sqlite_master where type='table'")]
    print(os.path.basename(p), "integrity=", c.execute("PRAGMA integrity_check").fetchone()[0], "tablas=", len(n))
PY
echo "RESTAURACION OK: $FILE"
