"""Archivo propio del onboarding (`onboarding.sqlite`): un borrador por espacio, con revisión.

Vive aparte del registro porque este está protegido por huella de esquema: agregarle tablas obligaría a recrearlo.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from apoyo.domain import iso
from apoyo.domain.purge import purge_rows
from apoyo.domain.sqlite_lock import LockedConnection

from .model import OnboardingDraft

_SCHEMA = """
CREATE TABLE IF NOT EXISTS onboarding_drafts (
  space_id TEXT PRIMARY KEY,
  revision INTEGER NOT NULL CHECK (revision >= 1),
  draft_json TEXT NOT NULL,
  intro_seen_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
) STRICT;
"""


class RevisionConflict(Exception):
    """Otra pestaña guardó antes: la `base_revision` ya no es la vigente."""


@dataclass(frozen=True)
class StoredOnboarding:
    revision: int
    draft: OnboardingDraft
    intro_seen_at: str | None


class OnboardingStore:
    def __init__(self, path: str = ":memory:") -> None:
        if path != ":memory:":
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
        raw = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        raw.row_factory = sqlite3.Row
        self._conn = LockedConnection(raw)
        self._conn.executescript(_SCHEMA)

    def get(self, space_id: str) -> StoredOnboarding | None:
        row = self._conn.execute("SELECT * FROM onboarding_drafts WHERE space_id=?", (space_id,)).fetchone()
        return self._from_row(row) if row else None

    def put(self, space_id: str, base_revision: int, draft: OnboardingDraft, intro_seen: bool,
            now: datetime) -> StoredOnboarding:
        """Guarda el borrador entero y sube la revisión en 1. `intro_seen` solo enciende la marca: nunca la borra."""
        with self._conn.lock:        # leer la revisión y escribir es un solo paso: dos pestañas no pisan la misma
            cur = self.get(space_id)
            if (cur.revision if cur else 0) != base_revision:
                raise RevisionConflict
            stamp = iso(now)
            seen_at = cur.intro_seen_at if cur else None
            if intro_seen and seen_at is None:
                seen_at = stamp
            text = draft.model_dump_json()
            if cur is None:
                self._conn.execute("INSERT INTO onboarding_drafts VALUES(?,?,?,?,?,?)",
                                   (space_id, 1, text, seen_at, stamp, stamp))
            else:
                self._conn.execute("UPDATE onboarding_drafts SET revision=?, draft_json=?, intro_seen_at=?, updated_at=? "
                                   "WHERE space_id=?", (cur.revision + 1, text, seen_at, stamp, space_id))
            return self.get(space_id)  # type: ignore[return-value]

    def purge_space(self, space_id: str) -> dict[str, int]:
        """Borrado de cuenta: el borrador del plan del espacio."""
        return purge_rows(self._conn, [("onboarding_drafts", "space_id=?", (space_id,))])

    @staticmethod
    def _from_row(row: sqlite3.Row) -> StoredOnboarding:
        return StoredOnboarding(row["revision"], OnboardingDraft.model_validate_json(row["draft_json"]),
                                row["intro_seen_at"])
