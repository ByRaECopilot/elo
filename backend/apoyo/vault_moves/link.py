"""Vínculo de escritura: token cifrado con `BELO_WRITE_TOKEN_KEY` en `belo_moves.sqlite`, solo con scopes de alcancías.

El token se importa por el puente de operador (no existe flujo web que lo cree), no se renueva (sin `offline_access`) y
nunca sale de este paquete. Un scope de más lo rechaza `import_write_link` y deja `scope_rejected` en `link_events`.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

from apoyo.belo_write.cipher import WriteCipherError, WriteTokenCipher
from apoyo.domain import iso, parse_iso

from .policy import scope_allowed
from .store import MovesStore

MIN_TTL = timedelta(seconds=60)
EXPIRY_MARGIN = timedelta(seconds=30)


class LinkImportError(Exception):
    """Mensaje fijo y seguro para el operador (nunca lleva tokens ni eco de la entrada)."""


class WriteLink:
    def __init__(self, store: MovesStore, cipher: WriteTokenCipher, clock: Callable[[], datetime]) -> None:
        self._store, self._cipher, self._clock = store, cipher, clock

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


def import_write_link(store: MovesStore, cipher: WriteTokenCipher, space_id: str, payload: dict, now: datetime) -> None:
    """`payload`: `{access_token, expires_in | expires_at, scope}`. Solo se guarda el access token: un refresh token que
    venga en la entrada se descarta."""
    token = payload.get("access_token")
    scope = payload.get("scope")
    if not isinstance(token, str) or not token.strip():
        raise LinkImportError("entrada inválida: falta access_token")
    if not isinstance(scope, str) or not scope.strip():
        raise LinkImportError("entrada inválida: falta scope")
    if not scope_allowed(scope):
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
