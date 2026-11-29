"""«Asistente activo»: el interruptor por espacio que deja al corte EJECUTAR (en vez de proponer) con belo real.

Apagado por defecto. Vive en su propio archivo (`assistant.sqlite`) porque el registro está protegido por huella de esquema
y esto no es una regla del plan: encenderlo no obliga a firmar de nuevo. `assistant_events` es append-only: cada cambio y
cada aceptación escrita queda con el texto que la persona tecleó, el monto y la sesión; el estado vigente es el último
evento de encendido o apagado del espacio.

La aceptación es una guarda mecánica: el texto debe ser «Acepto transferir XXX USDT a otras cuentas» con el monto que
calcula el servidor. Es la misma frase y la misma comparación (`guardian.normalize_acceptance`) que exige aprobar una
transferencia real. Lo comparan `accept_text_for` y `text_matches`; ni la pantalla ni quien llame al API la saltan.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime

from apoyo.domain import iso
from apoyo.guardian import normalize_acceptance
from apoyo.domain.purge import purge_rows
from apoyo.domain.sqlite_lock import LockedConnection

_SCHEMA = """
CREATE TABLE IF NOT EXISTS assistant_events (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('enabled','disabled','run_now_accepted')),
  accept_text TEXT,
  total_minor INTEGER CHECK (total_minor IS NULL OR total_minor >= 0),
  session_id TEXT,
  at TEXT NOT NULL,
  CHECK ((kind = 'disabled') = (accept_text IS NULL))
) STRICT;
CREATE INDEX IF NOT EXISTS ix_assistant_events_space ON assistant_events(space_id, at);
CREATE TRIGGER IF NOT EXISTS assistant_events_no_update BEFORE UPDATE ON assistant_events
BEGIN SELECT RAISE(ABORT, 'assistant_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS assistant_events_no_delete BEFORE DELETE ON assistant_events
BEGIN SELECT RAISE(ABORT, 'assistant_events is append-only'); END;
"""

CURRENCY = "USD"            # la moneda de los montos del API (unidades mínimas de USD)
TEXT_CURRENCY = "USDT"      # cómo se nombra en la frase que la persona escribe: lo que belo transfiere


def amount_text(minor: int) -> str:
    """`16572` -> «165.72»: punto decimal, dos decimales y sin separador de miles (lo que la persona copia tal cual)."""
    return f"{minor // 100}.{minor % 100:02d}"


def accept_text_for(total_minor: int) -> str:
    return f"Acepto transferir {amount_text(total_minor)} {TEXT_CURRENCY} a otras cuentas"


def text_matches(given: str | None, total_minor: int) -> bool:
    """Mayúsculas y espacios de más no cuentan; el monto y la moneda sí."""
    return bool(given) and normalize_acceptance(given) == normalize_acceptance(accept_text_for(total_minor))


class AssistantService:
    def __init__(self, path: str = ":memory:") -> None:
        if path != ":memory:":
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
        raw = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        raw.row_factory = sqlite3.Row
        self._conn = LockedConnection(raw)
        self._conn.executescript(_SCHEMA)

    def is_active(self, space_id: str) -> bool:
        row = self._conn.execute(
            "SELECT kind FROM assistant_events WHERE space_id=? AND kind IN ('enabled','disabled') "
            "ORDER BY at DESC, rowid DESC LIMIT 1", (space_id,)).fetchone()
        return row is not None and row["kind"] == "enabled"

    def _add(self, space_id: str, kind: str, accept_text: str | None, total_minor: int | None, session_id: str | None,
             now: datetime) -> None:
        from apoyo.ledger import new_id
        self._conn.execute("INSERT INTO assistant_events(id,space_id,kind,accept_text,total_minor,session_id,at) "
                           "VALUES(?,?,?,?,?,?,?)", (new_id(), space_id, kind, accept_text, total_minor, session_id, iso(now)))

    def enable(self, space_id: str, accept_text: str, total_minor: int, session_id: str | None, now: datetime) -> None:
        self._add(space_id, "enabled", accept_text, total_minor, session_id, now)

    def disable(self, space_id: str, session_id: str | None, now: datetime) -> None:
        self._add(space_id, "disabled", None, None, session_id, now)

    def record_run_now(self, space_id: str, accept_text: str, total_minor: int, session_id: str | None,
                       now: datetime) -> None:
        self._add(space_id, "run_now_accepted", accept_text, total_minor, session_id, now)

    def events(self, space_id: str) -> list[sqlite3.Row]:
        return self._conn.execute("SELECT * FROM assistant_events WHERE space_id=? ORDER BY at, rowid",
                                  (space_id,)).fetchall()

    def purge_space(self, space_id: str) -> dict[str, int]:
        """Borrado de cuenta: los eventos del asistente (append-only) del espacio."""
        return purge_rows(self._conn, [("assistant_events", "space_id=?", (space_id,))])
