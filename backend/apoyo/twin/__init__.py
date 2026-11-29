"""Adaptador «twin»: lee de la red lo que cuesta cambiar de moneda y lo que rinde el vault de Twin. SOLO LECTURA.

Declara `read_fx_quote` y `read_vault_yields` y NADA más: no escribe, no transfiere, no guarda llaves y no envía
transacciones (solo `eth_call`). Con el adaptador apagado (`TWIN_ENABLED=0`) no declara nada: fail-closed.

Qué expone, y de dónde sale cada cifra:
- `belo_fx_cost`: lo que cuesta cambiar DENTRO de belo, del bid/ask de su API pública de precios (la bolsa se mueve en belo).
- `pool_quote` / `reference`: lo que cuesta cambiar en el pool de Curve y lo que rinde el vault de Morpho (para comparar el
  ahorro con Twin, que exige salir de belo).

Todo lo que expone «nunca lanza»: ante cualquier falla devuelve None y quien llama usa su texto de respaldo. Una lectura entera
tiene tope de tiempo, las simultáneas comparten una sola consulta y una falla enfría esa lectura 60 s.
Los pools (Curve) y los vaults (Morpho) son de terceros; lo que se muestra es una referencia, no una promesa.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from decimal import Decimal
from typing import TypeVar

from apoyo.config import Settings
from apoyo.domain.capabilities import CapabilitySet, WalletCapabilities
from apoyo.domain.twin import TwinReference, VaultApy, belo_spread_cost_pct, twin_token_for

from .flight import SingleFlight
from .fx import FxQuote, FxReader
from .prices import MidPrices
from .registry import TWIN_MARKETS, TwinMarket
from .rpc import ArbitrumRpc, PostJson, TwinUnavailable
from .yields import VaultYieldReader

log = logging.getLogger("apoyo.twin")

TWIN_CAPABILITIES: CapabilitySet = frozenset({WalletCapabilities.READ_FX_QUOTE, WalletCapabilities.READ_VAULT_YIELDS})

__all__ = ["TWIN_CAPABILITIES", "TwinReader", "TwinUnavailable", "build_twin"]

COOLDOWN_S = 60                  # tras una falla, esa lectura no vuelve a la red durante este lapso
T = TypeVar("T")


async def _none() -> None:
    return None


class TwinReader:
    def __init__(self, settings: Settings, clock: Callable[[], datetime], post: PostJson | None = None,
                 http_get: Callable[[str, float], Awaitable] | None = None) -> None:
        self._clock = clock
        self._enabled = settings.twin_enabled
        self._ttl = settings.twin_cache_s
        self._deadline = settings.twin_timeout_s * 2          # tope de una lectura entera (varios lotes seguidos)
        rpc = ArbitrumRpc(settings.arbitrum_rpc_url, settings.twin_timeout_s, settings.twin_max_calls_per_hour, clock, post)
        self._prices = MidPrices(settings.price_url, settings.twin_timeout_s, settings.twin_cache_s, clock, http_get)
        self._fx = FxReader(rpc, self._prices, clock, settings.twin_cache_s, settings.twin_reference_usd_minor)
        self._yields = VaultYieldReader(rpc, clock)
        self._vault_cache: dict[str, tuple[float, VaultApy]] = {}
        self._cooldown: dict[tuple, float] = {}
        self._flight = SingleFlight()

    # ------------------------------------------------------------------ contrato de capacidades
    def capabilities(self, space_id: str = "") -> CapabilitySet:
        return TWIN_CAPABILITIES if self._enabled else frozenset()

    def _market(self, currency: str | None) -> TwinMarket | None:
        if not self._enabled:
            return None
        token = twin_token_for(currency)
        return TWIN_MARKETS.get(token) if token else None

    async def _guarded(self, key: tuple, make: Callable[[], Awaitable[T]]) -> T | None:
        """Una lectura con tope de tiempo que nunca lanza y que comparte la consulta con quien la pida a la vez. Ante cualquier
        falla devuelve None y esa lectura espera `COOLDOWN_S` antes de volver a la red."""
        now = self._clock().timestamp()
        if self._cooldown.get(key, 0) > now:
            return None
        return await self._flight.run(key, lambda: self._attempt(key, make))

    async def _attempt(self, key: tuple, make: Callable[[], Awaitable[T]]) -> T | None:
        try:
            return await asyncio.wait_for(make(), self._deadline)
        except TimeoutError:
            log.info("twin_timeout key=%s", key[0])
        except TwinUnavailable as exc:
            log.info("twin_unavailable key=%s reason=%s", key[0], exc)
        except Exception:  # noqa: BLE001  nada de aquí puede romper a quien pregunta
            log.exception("twin_failed key=%s", key[0])
        self._cooldown[key] = self._clock().timestamp() + COOLDOWN_S
        return None

    # ------------------------------------------------------------------ costo de cambiar dentro de belo
    async def belo_fx_cost(self, currency: str | None, direction: str) -> Decimal | None:
        """Lo que cuesta cambiar dentro de belo, en %, frente al mid de su precio público: `buy` = dólares -> moneda local,
        `sell` = moneda local -> dólares. None si no hay Twin para esa moneda, está apagado o no se pudo leer."""
        m = self._market(currency)
        if m is None or WalletCapabilities.READ_FX_QUOTE not in self.capabilities():
            return None

        async def read() -> Decimal:
            bid, ask = await self._prices.book(m.price_pair)
            try:
                return belo_spread_cost_pct(bid, ask, direction)
            except ValueError as exc:
                raise TwinUnavailable("libro de precios inválido") from exc

        return await self._guarded(("belo_fx", m.token, direction), read)

    # ------------------------------------------------------------------ Twin: pool de Curve y vault de Morpho
    async def pool_quote(self, currency: str | None) -> FxQuote | None:
        """La cotización del pool de Curve para el monto de referencia (el costo puede ser <= 0); None si no se pudo leer."""
        m = self._market(currency)
        if m is None or WalletCapabilities.READ_FX_QUOTE not in self.capabilities():
            return None
        return await self._guarded(("pool", m.token), lambda: self._fx.quote(m))

    async def _vault(self, m: TwinMarket) -> VaultApy | None:
        now = self._clock().timestamp()
        hit = self._vault_cache.get(m.token)
        if hit is not None and now - hit[0] < self._ttl:
            return hit[1]
        got = await self._guarded(("vault", m.token), lambda: self._yields.read(m))
        if got is not None:
            self._vault_cache[m.token] = (now, got)
        return got

    async def reference(self, currency: str | None) -> TwinReference | None:
        """Costo del cambio en el pool y rendimiento del vault para la moneda; None si no hay Twin para esa moneda, está
        apagado o ninguna de las dos lecturas funcionó. Cada dato puede faltar por separado."""
        m = self._market(currency)
        if m is None:
            return None
        vault, quote = await asyncio.gather(
            self._vault(m) if WalletCapabilities.READ_VAULT_YIELDS in self.capabilities() else _none(),
            self.pool_quote(currency))
        if vault is None and quote is None:
            return None
        return TwinReference(m.token, m.currency, self._clock(), None if quote is None else quote.cost_pct, vault)


def build_twin(settings: Settings, clock: Callable[[], datetime], post: PostJson | None = None,
               http_get: Callable[[str, float], Awaitable] | None = None) -> TwinReader | None:
    """El lector de Twin, o None con `TWIN_ENABLED=0` (nada que declarar, nada que consultar)."""
    return TwinReader(settings, clock, post, http_get) if settings.twin_enabled else None
