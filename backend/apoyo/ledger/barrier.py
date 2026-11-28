"""Barrera de versión del registro (database.md §0): decide por la huella del esquema, nunca migra en sitio."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from typing import Literal

from .schema import expected_fingerprint, is_empty_registry, schema_fingerprint

Verdict = Literal["created", "same", "recreated"]
_SIDE_FILES = ("", "-wal", "-shm")


class SchemaMismatch(RuntimeError):
    """El registro existente no coincide con el esquema v2."""


def registry_fingerprint(path: str) -> str | None:
    """Huella del registro en disco; None si el archivo no existe o no tiene tablas."""
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return None
    conn = sqlite3.connect(path)
    try:
        return None if is_empty_registry(conn) else schema_fingerprint(conn)
    finally:
        conn.close()


def _old_name(path: str, tag: str) -> str:
    base, ext = os.path.splitext(path)
    return f"{base}.old-{tag}{ext or '.sqlite'}"


def _move_aside(path: str, tag: str) -> None:
    target = _old_name(path, tag)
    for side in _SIDE_FILES:
        if os.path.exists(path + side):
            os.replace(path + side, target + side)


def check_registry(db_path: str, sim_db_path: str, *, allow_recreate: bool, now: datetime) -> Verdict:
    """Vacío o inexistente -> 'created'; huella igual -> 'same'; distinta -> con `allow_recreate` (dev) el registro y el
    del simulador pasan a `*.old-<huella8>-<timestamp>.sqlite` y se devuelve 'recreated'; sin él, `SchemaMismatch`."""
    found = registry_fingerprint(db_path)
    if found is None:
        return "created"
    if found == expected_fingerprint():
        return "same"
    if not allow_recreate:
        raise SchemaMismatch("el registro no coincide con el esquema v2: hay que recrearlo")
    tag = f"{found[:8]}-{now.strftime('%Y%m%dT%H%M%SZ')}"
    _move_aside(db_path, tag)
    _move_aside(sim_db_path, tag)
    return "recreated"
