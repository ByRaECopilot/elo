"""Archivo propio del aviso de faltante (`shortfall.sqlite`): fechas de cobro esperadas y avisos ya enviados.

Vive aparte del registro porque este está protegido por huella de esquema: agregarle tablas obligaría a recrearlo.
Todo `STRICT` y en inglés; las fechas son `YYYY-MM-DD` del día local de la persona.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import date, datetime

from apoyo.domain import ExpectedCollection, iso
from apoyo.domain.purge import purge_rows
from apoyo.domain.sqlite_lock import LockedConnection

_SCHEMA = """
CREATE TABLE IF NOT EXISTS expected_collection (
  space_id TEXT NOT NULL,
  label TEXT NOT NULL,
  expected_on TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (space_id, label)
) STRICT;
CREATE TABLE IF NOT EXISTS shortfall_notice_sent (
  space_id TEXT NOT NULL,
  notice_key TEXT NOT NULL,
  sent_at TEXT NOT NULL,
  PRIMARY KEY (space_id, notice_key)
) STRICT;
"""


class ShortfallStore:
    def __init__(self, path: str = ":memory:") -> None:
        if path != ":memory:":
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
        raw = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        raw.row_factory = sqlite3.Row
        self._conn = LockedConnection(raw)
        self._conn.executescript(_SCHEMA)

    # ------------------------------------------------------------------ cobros esperados
    def expected(self, space_id: str) -> list[ExpectedCollection]:
        rows = self._conn.execute("SELECT label, expected_on FROM expected_collection WHERE space_id=? "
                                  "ORDER BY expected_on, label", (space_id,)).fetchall()
        return [ExpectedCollection(r["label"], date.fromisoformat(r["expected_on"])) for r in rows]

    def set_expected(self, space_id: str, label: str, expected_on: date, now: datetime) -> None:
        """Un cobro esperado por (espacio, nombre): fijar otra fecha lo MUEVE, no suma otro."""
        self._conn.execute("INSERT INTO expected_collection VALUES(?,?,?,?) ON CONFLICT(space_id, label) "
                           "DO UPDATE SET expected_on=excluded.expected_on, updated_at=excluded.updated_at",
                           (space_id, label, expected_on.isoformat(), iso(now)))

    # ------------------------------------------------------------------ avisos enviados
    def was_sent(self, space_id: str, notice_key: str) -> bool:
        return self._conn.execute("SELECT 1 FROM shortfall_notice_sent WHERE space_id=? AND notice_key=?",
                                  (space_id, notice_key)).fetchone() is not None

    def mark_sent(self, space_id: str, notice_key: str, now: datetime) -> None:
        self._conn.execute("INSERT OR IGNORE INTO shortfall_notice_sent VALUES(?,?,?)", (space_id, notice_key, iso(now)))

    def purge_space(self, space_id: str) -> dict[str, int]:
        """Borrado de cuenta: los cobros esperados y los avisos ya enviados del espacio."""
        s = (space_id,)
        return purge_rows(self._conn, [("expected_collection", "space_id=?", s),
                                       ("shortfall_notice_sent", "space_id=?", s)])
