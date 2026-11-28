"""Qué espacios demo se están usando: el scheduler solo recorre los que tuvieron una petición con sesión reciente.

Es memoria del proceso a propósito: tras un reinicio nadie figura activo hasta su siguiente petición (la web consulta
el estado a cada rato), y un espacio creado sin que nadie lo use nunca entra al recorrido.
"""

from __future__ import annotations

from datetime import datetime


class SessionActivity:
    def __init__(self) -> None:
        self._last: dict[str, datetime] = {}

    def touch(self, space_id: str, now: datetime) -> None:
        self._last[space_id] = now

    def recent(self, since: datetime) -> list[str]:
        """Los espacios con uso desde `since`; de paso olvida los demás."""
        stale = [sid for sid, at in self._last.items() if at < since]
        for sid in stale:
            del self._last[sid]
        return list(self._last)
