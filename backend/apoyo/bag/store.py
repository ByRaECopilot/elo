"""Archivo propio de la bolsa de Elo (`bag.sqlite`): lo que hizo cada noche, a quién se le avisó y dónde está la bolsa.

Vive aparte del registro porque este está protegido por huella de esquema: agregarle tablas obligaría a recrearlo.
`bag_runs` es append-only (triggers que abortan UPDATE y DELETE) y tiene a lo más UNA fila por espacio y por noche: es el
tope de «un movimiento por día». El aviso de la mañana vive en `bag_reports` (una fila por noche reportada) y lo mutable
(pausa, dónde está la bolsa) en `bag_state`. Todo `STRICT` y en inglés; las noches son `YYYY-MM-DD` del día local.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from apoyo.domain import iso
from apoyo.domain.purge import purge_rows
from apoyo.domain.sqlite_lock import LockedConnection

_SCHEMA = """
CREATE TABLE IF NOT EXISTS bag_runs (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL,
  night TEXT NOT NULL,
  ran_at TEXT NOT NULL,
  mode TEXT NOT NULL CHECK (mode IN ('executed','proposed','none','no_data')),
  reason TEXT NOT NULL,
  profile TEXT NOT NULL CHECK (profile IN ('conservative','moderate','aggressive')),
  bag_minor INTEGER NOT NULL CHECK (bag_minor > 0),
  amount_minor INTEGER NOT NULL CHECK (amount_minor >= 0),
  from_name TEXT, from_currency TEXT, from_rate TEXT,
  to_name TEXT, to_currency TEXT, to_rate TEXT,
  gain_pct TEXT,
  extra_monthly_minor INTEGER,
  fx_risk INTEGER NOT NULL CHECK (fx_risk IN (0,1)),
  same_currency INTEGER NOT NULL CHECK (same_currency IN (0,1)),
  simulated INTEGER NOT NULL CHECK (simulated IN (0,1)),
  text TEXT NOT NULL,
  UNIQUE (space_id, night),
  CHECK ((mode IN ('executed','proposed')) = (amount_minor > 0))
) STRICT;
CREATE TRIGGER IF NOT EXISTS bag_runs_no_update BEFORE UPDATE ON bag_runs
BEGIN SELECT RAISE(ABORT, 'bag_runs is append-only'); END;
CREATE TRIGGER IF NOT EXISTS bag_runs_no_delete BEFORE DELETE ON bag_runs
BEGIN SELECT RAISE(ABORT, 'bag_runs is append-only'); END;
CREATE TABLE IF NOT EXISTS bag_reports (
  run_id TEXT PRIMARY KEY REFERENCES bag_runs(id),
  status TEXT NOT NULL CHECK (status IN ('sent','expired','repeated')),
  reported_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS bag_state (
  space_id TEXT PRIMARY KEY,
  paused INTEGER NOT NULL CHECK (paused IN (0,1)),
  location TEXT,
  updated_at TEXT NOT NULL
) STRICT;
"""

_COLS = ("id", "space_id", "night", "ran_at", "mode", "reason", "profile", "bag_minor", "amount_minor", "from_name",
         "from_currency", "from_rate", "to_name", "to_currency", "to_rate", "gain_pct", "extra_monthly_minor",
         "fx_risk", "same_currency", "simulated", "text")
_COLUMNS = ", ".join(_COLS)
_PLACEHOLDERS = ",".join("?" * len(_COLS))


@dataclass(frozen=True)
class RunRecord:
    id: str
    space_id: str
    night: str
    ran_at: str
    mode: str
    reason: str
    profile: str
    bag_minor: int
    amount_minor: int
    from_name: str | None
    from_currency: str | None
    from_rate: str | None
    to_name: str | None
    to_currency: str | None
    to_rate: str | None
    gain_pct: str | None
    extra_monthly_minor: int | None
    fx_risk: bool
    same_currency: bool
    simulated: bool
    text: str

    @property
    def move_key(self) -> str:
        """Qué se movió o se propone mover: dos noches con la misma clave son la misma propuesta."""
        return f"{self.from_name}|{self.to_name}|{self.amount_minor}"


def _record(r: sqlite3.Row) -> RunRecord:
    values = {c: r[c] for c in _COLS}
    for flag in ("fx_risk", "same_currency", "simulated"):
        values[flag] = bool(values[flag])
    return RunRecord(**values)


class BagStore:
    def __init__(self, path: str = ":memory:") -> None:
        if path != ":memory:":
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
        raw = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        raw.row_factory = sqlite3.Row
        self._conn = LockedConnection(raw)
        self._conn.executescript(_SCHEMA)

    # ------------------------------------------------------------------ las noches
    def add_run(self, run: RunRecord) -> bool:
        """Anota la noche. False si ya había una para ese espacio y esa noche (no se mueve dos veces el mismo día)."""
        values = [getattr(run, c) for c in _COLS]
        values = [int(v) if isinstance(v, bool) else v for v in values]
        cur = self._conn.execute(f"INSERT OR IGNORE INTO bag_runs({_COLUMNS}) VALUES({_PLACEHOLDERS})", values)
        return cur.rowcount == 1

    def run_for(self, space_id: str, night: str) -> RunRecord | None:
        row = self._conn.execute(f"SELECT {_COLUMNS} FROM bag_runs WHERE space_id=? AND night=?",
                                 (space_id, night)).fetchone()
        return _record(row) if row else None

    def latest(self, space_id: str) -> RunRecord | None:
        row = self._conn.execute(f"SELECT {_COLUMNS} FROM bag_runs WHERE space_id=? ORDER BY night DESC LIMIT 1",
                                 (space_id,)).fetchone()
        return _record(row) if row else None

    def recent(self, space_id: str, limit: int = 10) -> list[RunRecord]:
        rows = self._conn.execute(f"SELECT {_COLUMNS} FROM bag_runs WHERE space_id=? ORDER BY night DESC LIMIT ?",
                                  (space_id, limit)).fetchall()
        return [_record(r) for r in rows]

    def executed(self, space_id: str) -> list[RunRecord]:
        rows = self._conn.execute(f"SELECT {_COLUMNS} FROM bag_runs WHERE space_id=? AND mode='executed' "
                                  "ORDER BY night", (space_id,)).fetchall()
        return [_record(r) for r in rows]

    # ------------------------------------------------------------------ avisos
    def unreported(self, space_id: str) -> list[RunRecord]:
        """Noches con algo que contar (se movió o se propone mover) y sin aviso resuelto, de la más vieja a la nueva."""
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM bag_runs WHERE space_id=? AND mode IN ('executed','proposed') AND NOT EXISTS "
            "(SELECT 1 FROM bag_reports r WHERE r.run_id=bag_runs.id) ORDER BY night", (space_id,)).fetchall()
        return [_record(r) for r in rows]

    def last_proposal_sent(self, space_id: str) -> RunRecord | None:
        cols = ", ".join(f"u.{c}" for c in _COLS)
        row = self._conn.execute(
            f"SELECT {cols} FROM bag_runs u JOIN bag_reports r ON r.run_id=u.id "
            "WHERE u.space_id=? AND u.mode='proposed' AND r.status='sent' ORDER BY u.night DESC LIMIT 1",
            (space_id,)).fetchone()
        return _record(row) if row else None

    def mark_reported(self, run_id: str, status: str, now: datetime) -> None:
        self._conn.execute("INSERT OR IGNORE INTO bag_reports VALUES(?,?,?)", (run_id, status, iso(now)))

    def report_status(self, run_id: str) -> str | None:
        row = self._conn.execute("SELECT status FROM bag_reports WHERE run_id=?", (run_id,)).fetchone()
        return row["status"] if row else None

    # ------------------------------------------------------------------ estado
    def paused(self, space_id: str) -> bool:
        row = self._conn.execute("SELECT paused FROM bag_state WHERE space_id=?", (space_id,)).fetchone()
        return bool(row["paused"]) if row else False

    def location(self, space_id: str) -> str | None:
        row = self._conn.execute("SELECT location FROM bag_state WHERE space_id=?", (space_id,)).fetchone()
        return row["location"] if row else None

    def set_paused(self, space_id: str, paused: bool, now: datetime) -> None:
        self._conn.execute("INSERT INTO bag_state VALUES(?,?,NULL,?) ON CONFLICT(space_id) DO UPDATE SET "
                           "paused=excluded.paused, updated_at=excluded.updated_at", (space_id, int(paused), iso(now)))

    def set_location(self, space_id: str, name: str | None, now: datetime) -> None:
        self._conn.execute("INSERT INTO bag_state VALUES(?,0,?,?) ON CONFLICT(space_id) DO UPDATE SET "
                           "location=excluded.location, updated_at=excluded.updated_at", (space_id, name, iso(now)))

    def purge_space(self, space_id: str) -> dict[str, int]:
        """Borrado de cuenta: las corridas de la bolsa (append-only), sus reportes y el estado del espacio."""
        s = (space_id,)
        return purge_rows(self._conn, [
            ("bag_reports", "run_id IN (SELECT id FROM bag_runs WHERE space_id=?)", s),
            ("bag_runs", "space_id=?", s), ("bag_state", "space_id=?", s)])
