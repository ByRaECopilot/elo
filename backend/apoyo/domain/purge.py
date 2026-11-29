"""Borrado de las filas de UN espacio en una base sqlite, aun si sus tablas son append-only por triggers.

Las tablas de negocio abortan todo `DELETE` (`<tabla>_no_delete`). Borrar una cuenta es la única excepción deliberada:
dentro de UNA transacción se guardan esos triggers, se quitan, se borra y se recrean con su SQL original. Si algo
falla, `ROLLBACK` deshace también el DDL (SQLite lo hace transaccional): nunca queda una tabla sin su candado ni a medio
borrar. Antes de cerrar se comprueban las FKs de toda la base: si quedara una fila apuntando a lo borrado, el borrado entero se revierte.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence

from apoyo.domain.sqlite_lock import LockedConnection

Delete = tuple[str, str, tuple]      # (tabla, condición WHERE, parámetros): el SQL lo escribe el módulo dueño, nunca la entrada


def purge_rows(conn: LockedConnection, deletes: Sequence[Delete], *, in_tx: bool = False) -> dict[str, int]:
    """Ejecuta los `DELETE` en orden y devuelve cuántas filas salieron de cada tabla (solo las que perdieron alguna).

    `in_tx=True`: el llamador ya abrió la transacción (p. ej. `Ledger.tx()`); aquí no se abre ni se cierra otra.
    """
    tables = sorted({t for t, _, _ in deletes})
    counts: dict[str, int] = {}

    def run() -> None:
        saved = [(r["name"], r["sql"]) for r in conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='trigger' AND name LIKE '%\\_no\\_delete' ESCAPE '\\' "
            f"AND tbl_name IN ({','.join('?' * len(tables))})", tuple(tables)).fetchall()]
        conn.execute("PRAGMA defer_foreign_keys=ON")
        for name, _ in saved:
            conn.execute(f'DROP TRIGGER "{name}"')
        for table, where, params in deletes:
            n = conn.execute(f'DELETE FROM "{table}" WHERE {where}', params).rowcount
            if n:
                counts[table] = counts.get(table, 0) + n
        for _, sql in saved:
            conn.execute(sql)
        # Se comprueba aquí y no en el COMMIT: un COMMIT que falla por una FK diferida deja la transacción abierta.
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise sqlite3.IntegrityError("FOREIGN KEY constraint failed")

    with conn.lock:
        if in_tx:
            run()
            return counts
        conn.execute("BEGIN IMMEDIATE")
        try:
            run()
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    return counts
