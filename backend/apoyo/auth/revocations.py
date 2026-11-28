"""Sesiones revocadas (`session_revocations.sqlite`): el cierre de sesión y el reinicio de la demo las invalidan en el
servidor, sin esperar a que la cookie caduque.

Vive en su propio archivo porque el registro principal está protegido por huella de esquema: agregarle una tabla
obligaría a recrearlo. Es solo de inserción (nadie actualiza una fila revocada); las filas más viejas que la vida de
una sesión ya no pueden coincidir con ninguna cookie válida y se podan al abrir. La clave es el `sha256` del token, el
mismo valor que el registro guarda como id de sesión: el token en claro nunca llega aquí.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta

from apoyo.domain import iso
from apoyo.domain.sqlite_lock import LockedConnection

_SCHEMA = """
CREATE TABLE IF NOT EXISTS session_revocations (
  sid_hash TEXT NOT NULL PRIMARY KEY,
  revoked_at TEXT NOT NULL
) STRICT;
"""


class SessionRevocations:
    def __init__(self, path: str = ":memory:") -> None:
        if path != ":memory:":
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
        raw = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        raw.row_factory = sqlite3.Row
        self._conn = LockedConnection(raw)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)

    def revoke(self, sid_hash: str, now: datetime) -> None:
        self._conn.execute("INSERT OR IGNORE INTO session_revocations(sid_hash, revoked_at) VALUES(?,?)",
                           (sid_hash, iso(now)))

    def is_revoked(self, sid_hash: str) -> bool:
        return self._conn.execute("SELECT 1 FROM session_revocations WHERE sid_hash=?",
                                  (sid_hash,)).fetchone() is not None

    def prune(self, now: datetime, session_ttl: timedelta) -> None:
        """Quita lo revocado hace más que la vida de una sesión (más un margen): esa cookie ya caducó sola."""
        self._conn.execute("DELETE FROM session_revocations WHERE revoked_at < ?",
                           (iso(now - session_ttl - timedelta(hours=1)),))
