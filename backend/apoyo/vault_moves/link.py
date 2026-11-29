"""Vínculo de escritura: token cifrado con `BELO_WRITE_TOKEN_KEY` en `belo_moves.sqlite`.

El token se importa por el puente de operador (no existe flujo web que lo cree), no se renueva (sin `offline_access`) y
nunca sale de este paquete. Por defecto solo admite scopes de alcancías: un scope de más lo rechaza `import_write_link` y
deja `scope_rejected` en `link_events`. Con `discovery=True` (puente `--discovery`) admite los scopes reales que belo
concedió tras la pantalla de consentimiento (pagos con Pix, convertir, enviar transferencias), solo con forma válida;
ese vínculo no habilita mover a una alcancía (`scope_allowed` sigue exigiendo `vaults:write`).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime, timedelta

from apoyo.belo_write.cipher import WriteCipherError, WriteTokenCipher
from apoyo.domain import iso, parse_iso

from .policy import scope_allowed
from .store import MovesStore

SCOPE_NAME_RE = re.compile(r"^[A-Za-z0-9:._-]{1,64}$")
MAX_DISCOVERY_SCOPES = 24
# Mínimo privilegio de las órdenes con transferencia: nada de Pix ni de swap en este vínculo.
TRANSFER_SCOPES = frozenset({"account:read", "transactions:read", "transfers:read", "transfers:initiate"})
# Y el de los cambios de moneda: nada de transferencias ni de Pix en un vínculo que solo pide cambiar. Combinados (transfers +
# swaps) se admite la unión y nada más.
SWAP_SCOPES = frozenset({"account:read", "transactions:read", "swaps:execute"})
MIN_TTL = timedelta(seconds=60)
EXPIRY_MARGIN = timedelta(seconds=30)


class LinkImportError(Exception):
    """Mensaje fijo y seguro para el operador (nunca lleva tokens ni eco de la entrada)."""


class WriteLink:
    def __init__(self, store: MovesStore, cipher: WriteTokenCipher, clock: Callable[[], datetime]) -> None:
        self._store, self._cipher, self._clock = store, cipher, clock

    @property
    def store(self):
        return self._store

    def present(self, space_id: str) -> bool:
        return self._store.link(space_id) is not None

    def scope(self, space_id: str) -> str | None:
        row = self._store.link(space_id)
        return row["scope"] if row else None

    def expired(self, space_id: str) -> bool:
        """Ilegible cuenta como vencido: sin certeza de que el token sirva, no hay escritura."""
        row = self._store.link(space_id)
        if row is None:
            return True
        try:
            expires = parse_iso(self._cipher.decrypt(row["tokens_enc"])["expires_at"])
        except (WriteCipherError, KeyError, ValueError, TypeError):
            return True
        return expires - EXPIRY_MARGIN <= self._clock()

    async def access_token(self, space_id: str) -> str:
        if self.expired(space_id):
            raise LookupError("sin vínculo de escritura vigente")
        return str(self._cipher.decrypt(self._store.link(space_id)["tokens_enc"])["access_token"])


def discovery_scope_ok(scope: str) -> bool:
    """Forma válida de los scopes que belo concedió: nombres simples y no más de un máximo razonable."""
    names = scope.split()
    return 0 < len(names) <= MAX_DISCOVERY_SCOPES and all(SCOPE_NAME_RE.match(n) for n in names)


def transfers_scope_ok(scope: str, transfers: bool = True, swaps: bool = False) -> bool:
    """Solo los permisos de las órdenes pedidas (transferencias y/o cambios) y con el que habilita cada una
    (`transfers:initiate`, `swaps:execute`). Pix (`pix:write`) y todo lo demás quedan fuera."""
    granted = set(scope.split())
    allowed = (TRANSFER_SCOPES if transfers else frozenset()) | (SWAP_SCOPES if swaps else frozenset())
    needed = ({"transfers:initiate"} if transfers else set()) | ({"swaps:execute"} if swaps else set())
    return bool(allowed) and needed <= granted and granted <= allowed


def import_write_link(store: MovesStore, cipher: WriteTokenCipher, space_id: str, payload: dict, now: datetime,
                      discovery: bool = False, transfers: bool = False, swaps: bool = False) -> None:
    """`payload`: `{access_token, expires_in | expires_at, scope}`. Solo se guarda el access token: un refresh token que
    venga en la entrada se descarta. `discovery=True` acepta los scopes reales concedidos por belo (ver el docstring del
    módulo); `transfers=True` solo admite los permisos mínimos de las órdenes con transferencia; sin ninguno de los dos,
    solo los de alcancías. Pix (`pix:write`) y swap (`swaps:execute`) solo entran con `discovery`."""
    if discovery and (transfers or swaps):
        raise LinkImportError("entrada inválida: discovery excluye a transfers y swaps")
    token = payload.get("access_token")
    scope = payload.get("scope")
    if not isinstance(token, str) or not token.strip():
        raise LinkImportError("entrada inválida: falta access_token")
    if not isinstance(scope, str) or not scope.strip():
        raise LinkImportError("entrada inválida: falta scope")
    if discovery:
        if not discovery_scope_ok(scope):
            raise LinkImportError("scope inválido: nombres simples separados por espacios")
    elif transfers or swaps:
        if not transfers_scope_ok(scope, transfers, swaps):
            with store.tx():
                store.add_link_event(space_id, "scope_rejected", scope[:200], now)
            raise LinkImportError("scope rechazado: el vínculo de órdenes solo admite account:read, transactions:read, "
                                  "transfers:read y transfers:initiate (--transfers) y swaps:execute (--swaps), sin Pix")
    elif not scope_allowed(scope):
        with store.tx():
            store.add_link_event(space_id, "scope_rejected", scope[:200], now)
        raise LinkImportError("scope rechazado: el vínculo de escritura solo admite vaults:read y vaults:write")
    if payload.get("expires_at") is not None:
        try:
            expires_at = iso(parse_iso(str(payload["expires_at"])))
        except ValueError:
            raise LinkImportError("entrada inválida: expires_at no es un instante ISO") from None
    else:
        try:
            ttl = timedelta(seconds=int(payload["expires_in"]))
        except (KeyError, TypeError, ValueError):
            raise LinkImportError("entrada inválida: falta expires_in o expires_at") from None
        expires_at = iso(now + max(ttl, MIN_TTL))
    blob = cipher.encrypt({"access_token": token.strip(), "expires_at": expires_at})
    store.save_link(space_id, blob, " ".join(sorted(set(scope.split()))), now)
