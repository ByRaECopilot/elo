"""El permiso de escritura de belo concedido desde la web: guarda el token cifrado en el vínculo de escritura (el mismo que llena
el puente de la PC), con la MISMA validación de permisos que `import-write`, y lo revoca. Implementa `WriteAccess`.

Nunca toca el vínculo de lectura. Ningún token sale de aquí: ni al estado, ni a un mensaje de error, ni al log.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from apoyo.config import OPEN_TOKEN, Settings, orders_space_of
from apoyo.domain.ports import WriteScopeRejected

from .link import LinkImportError, WriteLink, import_write_link

BASE_SCOPE = ("account:read", "transactions:read")
TRANSFERS_SCOPE = ("transfers:read", "transfers:initiate")
SWAPS_SCOPE = ("swaps:execute",)


class WriteLinkAccess:
    def __init__(self, link: WriteLink, settings: Settings, clock: Callable[[], datetime]) -> None:
        self._link, self._settings, self._clock = link, settings, clock

    def _wanted(self, space_id: str) -> tuple[bool, bool]:
        """(transferencias, cambios) encendidos PARA ESTE espacio: la bandera y el espacio habilitado de cada uno (un id
        fijo, o vacío/`*` = cualquier espacio)."""
        s = self._settings
        return (s.orders_transfer_enabled and orders_space_of(s.orders_transfer_space_id) in (OPEN_TOKEN, space_id),
                s.orders_swap_enabled and orders_space_of(s.orders_swap_space_id) in (OPEN_TOKEN, space_id))

    def wanted_scope(self, space_id: str) -> str:
        transfers, swaps = self._wanted(space_id)
        if not (transfers or swaps):
            return ""
        return " ".join(BASE_SCOPE + (TRANSFERS_SCOPE if transfers else ()) + (SWAPS_SCOPE if swaps else ()))

    def status(self, space_id: str) -> dict:
        transfers, swaps = self._wanted(space_id)
        scope = self._link.scope(space_id)
        return {"enabled": {"transfers": transfers, "swaps": swaps}, "linked": scope is not None,
                "expired": scope is not None and self._link.expired(space_id), "scope": scope or ""}

    def save(self, space_id: str, tokens: dict) -> None:
        """Valida los permisos concedidos contra lo que está encendido (rechaza `pix:write`, `offline_access` y todo lo que
        sobre, y exige el permiso que habilita cada función) y guarda solo el access token, cifrado."""
        transfers, swaps = self._wanted(space_id)
        if not (transfers or swaps):
            raise WriteScopeRejected("nada encendido para este espacio")
        payload = {"access_token": tokens.get("access_token"), "expires_at": tokens.get("expires_at"),
                   "scope": tokens.get("scope")}                     # el refresh token, si vino, no entra
        try:
            import_write_link(self._link._store, self._link._cipher, space_id, payload, self._clock(),
                              transfers=transfers, swaps=swaps)
        except LinkImportError:
            raise WriteScopeRejected("permisos distintos de los pedidos") from None

    def revoke(self, space_id: str) -> bool:
        had = self._link.present(space_id)
        self._link._store.delete_link(space_id, self._clock())
        return had
