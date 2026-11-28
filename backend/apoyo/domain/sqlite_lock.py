"""Conexión sqlite compartida entre hilos, con acceso serializado (la usan el registro y el proveedor simulado)."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator


class Snapshot:
    """Resultado de una consulta ya leído por completo bajo el candado: se puede recorrer sin tocar la conexión."""

    __slots__ = ("_rows", "_i", "rowcount", "lastrowid")

    def __init__(self, rows: list[sqlite3.Row], rowcount: int, lastrowid: int | None) -> None:
        self._rows, self._i, self.rowcount, self.lastrowid = rows, 0, rowcount, lastrowid

    def fetchone(self) -> sqlite3.Row | None:
        if self._i >= len(self._rows):
            return None
        self._i += 1
        return self._rows[self._i - 1]

    def fetchall(self) -> list[sqlite3.Row]:
        rest, self._i = self._rows[self._i:], len(self._rows)
        return rest

    def __iter__(self) -> Iterator[sqlite3.Row]:
        return iter(self.fetchall())


class LockedConnection:
    """Serializa TODO acceso a la única conexión sqlite (endpoints en threadpool + scheduler + bot).

    `sqlite3` con `check_same_thread=False` no protege el cursor compartido: sin candado aparecían
    `InterfaceError: bad parameter or other API misuse`. El candado es reentrante para que `tx()` lo retenga
    durante toda la transacción (y las consultas anidadas dentro de ella no se bloqueen a sí mismas).
    Las consultas se leen completas bajo el candado: nadie recorre un cursor ajeno fuera de él.
    """

    def __init__(self, raw: sqlite3.Connection) -> None:
        self._raw = raw
        self.lock = threading.RLock()

    def execute(self, sql: str, params=()) -> Snapshot:
        with self.lock:
            cur = self._raw.execute(sql, params)
            rows = cur.fetchall() if cur.description is not None else []
            return Snapshot(rows, cur.rowcount, cur.lastrowid)

    def executescript(self, script: str) -> None:
        with self.lock:
            self._raw.executescript(script)

    def close(self) -> None:
        with self.lock:
            self._raw.close()
