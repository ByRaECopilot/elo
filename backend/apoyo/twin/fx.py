"""Costo de cambiar en el pool de Curve (token/USDT0 en Arbitrum), solo lectura.

Es el costo de la ida en el pool (dólares -> moneda local), con un monto de referencia fijo. NO es el costo de cambiar dentro de
belo (ese sale del bid/ask de belo) ni el costo de mover el ahorro a Twin, que además incluye el retiro de belo y el gas de
Arbitrum.

`get_dy(i, j, dx)` es la cotización del pool: cuánto sale de `j` por `dx` de `i`. El orden de las monedas NO se supone:
se lee con `coins(i)` y debe ser exactamente el token y USDT0 de la tabla; los decimales se leen de cada moneda.
Los metadatos de un pool no cambian y se leen una vez; la cotización se guarda 5 min, una por token."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from apoyo.domain.twin import fx_cost_pct

from . import abi
from .flight import SingleFlight
from .prices import MidPrices
from .registry import USDT0, TwinMarket
from .rpc import ArbitrumRpc, TwinUnavailable


@dataclass(frozen=True)
class PoolMeta:
    usdt_index: int
    token_index: int
    usdt_decimals: int
    token_decimals: int


@dataclass(frozen=True)
class FxQuote:
    token: str
    amount_in: Decimal             # USDT0 entregados
    amount_out: Decimal            # token que el pool daría
    mid_out_per_in: Decimal        # el precio mid de belo con el que se compara
    cost_pct: Decimal              # costo frente al mid; puede ser <= 0 si el pool paga más que el mid


class FxReader:
    def __init__(self, rpc: ArbitrumRpc, prices: MidPrices, clock: Callable[[], datetime], cache_s: int,
                 reference_minor: int) -> None:
        self._rpc, self._prices, self._clock, self._ttl = rpc, prices, clock, cache_s
        self._reference_minor = reference_minor
        self._meta: dict[str, PoolMeta] = {}
        self._quotes: dict[str, tuple[float, FxQuote]] = {}
        self._flight = SingleFlight()

    async def _pool_meta(self, m: TwinMarket) -> PoolMeta:
        if m.token not in self._meta:
            self._meta[m.token] = await self._flight.run(("meta", m.token), lambda: self._read_meta(m))
        return self._meta[m.token]

    async def _read_meta(self, m: TwinMarket) -> PoolMeta:
        c0, c1 = await self._rpc.call_many([(m.pool, abi.COINS + abi.word(0)), (m.pool, abi.COINS + abi.word(1))])
        if c0 is None or c1 is None:
            raise TwinUnavailable("el pool no responde coins()")
        coins = (abi.address(c0), abi.address(c1))
        if sorted(coins) != sorted((m.token_address, USDT0)):
            raise TwinUnavailable("el pool no es token/USDT0")          # no se cotiza un pool distinto al de la tabla
        t_idx = coins.index(m.token_address)
        dec = await self._rpc.call_many([(coins[0], abi.DECIMALS), (coins[1], abi.DECIMALS)])
        if dec[0] is None or dec[1] is None:
            raise TwinUnavailable("no se pudieron leer los decimales")
        decimals = (abi.uint(dec[0]), abi.uint(dec[1]))
        if max(decimals) > 36:
            raise TwinUnavailable("decimales inverosímiles")
        return PoolMeta(1 - t_idx, t_idx, decimals[1 - t_idx], decimals[t_idx])

    async def quote(self, m: TwinMarket) -> FxQuote:
        """Cotiza cambiar el monto de referencia (USDT0 -> token). Lanza `TwinUnavailable`."""
        now = self._clock().timestamp()
        hit = self._quotes.get(m.token)
        if hit is not None and now - hit[0] < self._ttl:
            return hit[1]
        try:
            quote = await self._quote(m)
        except (ValueError, ArithmeticError) as exc:
            raise TwinUnavailable(f"lectura ilegible: {type(exc).__name__}") from exc
        self._quotes[m.token] = (now, quote)
        return quote

    async def _quote(self, m: TwinMarket) -> FxQuote:
        mid = await self._prices.mid(m.price_pair)
        meta = await self._pool_meta(m)
        usd = Decimal(self._reference_minor) / 100
        dx = int((usd * Decimal(10) ** meta.usdt_decimals).to_integral_value(rounding="ROUND_DOWN"))
        if dx <= 0:
            raise TwinUnavailable("monto demasiado pequeño")
        raw = await self._rpc.call(m.pool, abi.GET_DY + abi.word(meta.usdt_index) + abi.word(meta.token_index) + abi.word(dx))
        amount_out = Decimal(abi.uint(raw)) / Decimal(10) ** meta.token_decimals
        amount_in = Decimal(dx) / Decimal(10) ** meta.usdt_decimals
        return FxQuote(m.token, amount_in, amount_out, mid, fx_cost_pct(amount_in, amount_out, mid))
