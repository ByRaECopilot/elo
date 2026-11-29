"""Rendimiento de referencia de un vault de Twin («<token> Prime», Morpho Vault V2 en Arbitrum), solo lectura.

No hay indexador ni API de Morpho para estos vaults (no están listados), así que se calcula desde la cadena, con la fórmula
publicada de Morpho: el vault presta a través de un adaptador en mercados de Morpho Blue; cada mercado paga
`(e^(tasa·segundos) − 1) × utilización × (1 − comisión)` y el vault rinde lo que prestó sobre lo que tiene depositado
(`apoyo.domain.twin.vault_apy`). Lo que esté sin prestar no rinde, y se dice. Si el vault no tiene la forma esperada
(otra versión, otro adaptador), no se calcula nada: `TwinUnavailable`, nunca un número inventado.

La «forma» del vault (adaptadores, ids de mercado y sus parámetros) casi no cambia: se lee una vez y se guarda una hora
(la lista de mercados puede crecer cuando el vault empieza a prestar en uno nuevo). Lo que cambia (depósitos, comisiones,
estado y tasa de cada mercado) se lee en dos lotes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from apoyo.domain.twin import WAD, MarketSlice, VaultApy, vault_apy

from . import abi
from .registry import TwinMarket
from .rpc import ArbitrumRpc, TwinUnavailable

MAX_ADAPTERS = 2
MAX_MARKETS = 8
SHAPE_TTL_S = 3600
VIRTUAL_ASSETS = 1               # Morpho Blue convierte acciones con 1 activo y 10^6 acciones virtuales
VIRTUAL_SHARES = 10 ** 6


def _need(items: list[str | None]) -> list[str]:
    if any(i is None for i in items):
        raise TwinUnavailable("el vault no tiene la forma esperada (una lectura revirtió)")
    return [i for i in items if i is not None]


@dataclass(frozen=True)
class MarketRef:
    adapter: str
    morpho: str
    market_id: str            # bytes32 «0x…»
    params: str               # idToMarketParams: inmutable para ese id
    irm: str                  # modelo de tasa del mercado; 0x0 = mercado sin tasa (idle)


@dataclass(frozen=True)
class VaultShape:
    markets: tuple[MarketRef, ...]
    read_at: float


class VaultYieldReader:
    def __init__(self, rpc: ArbitrumRpc, clock: Callable[[], datetime]) -> None:
        self._rpc, self._clock = rpc, clock
        self._shapes: dict[str, VaultShape] = {}

    async def read(self, m: TwinMarket) -> VaultApy:
        try:
            return await self._read(m)
        except (ValueError, ArithmeticError, IndexError) as exc:
            self._shapes.pop(m.token, None)               # si algo no cuadra, la próxima vez se vuelve a leer la forma
            raise TwinUnavailable(f"lectura ilegible: {type(exc).__name__}") from exc
        except TwinUnavailable:
            self._shapes.pop(m.token, None)
            raise

    async def _shape(self, m: TwinMarket) -> VaultShape:
        now = self._clock().timestamp()
        hit = self._shapes.get(m.token)
        if hit is not None and now - hit.read_at < SHAPE_TTL_S:
            return hit
        rpc, vault = self._rpc, m.vault
        (n_raw,) = _need(await rpc.call_many([(vault, abi.ADAPTERS_LENGTH)]))
        n_adapters = abi.uint(n_raw)
        if not 1 <= n_adapters <= MAX_ADAPTERS:
            raise TwinUnavailable("cantidad de adaptadores no soportada")
        adapters = [abi.address(a) for a in _need(await rpc.call_many(
            [(vault, abi.ADAPTERS + abi.word(i)) for i in range(n_adapters)]))]
        heads = _need(await rpc.call_many([(a, call) for a in adapters
                                            for call in (abi.ADAPTER_MORPHO, abi.MARKET_IDS_LENGTH)]))
        morphos = {a: abi.address(heads[2 * k]) for k, a in enumerate(adapters)}
        id_calls: list[tuple[str, str]] = []
        for k, a in enumerate(adapters):
            count = abi.uint(heads[2 * k + 1])
            if count > MAX_MARKETS:
                raise TwinUnavailable("demasiados mercados")
            id_calls += [(a, abi.MARKET_IDS + abi.word(i)) for i in range(count)]
        ids = [(a, mid) for (a, _), mid in zip(id_calls, _need(await rpc.call_many(id_calls)), strict=True)]
        params = _need(await rpc.call_many([(morphos[a], abi.ID_TO_MARKET_PARAMS + mid[2:]) for a, mid in ids])) if ids else []
        refs = tuple(MarketRef(a, morphos[a], mid, p, abi.address(p, 3)) for (a, mid), p in zip(ids, params, strict=True))
        shape = VaultShape(refs, now)
        self._shapes[m.token] = shape
        return shape

    async def _read(self, m: TwinMarket) -> VaultApy:
        rpc, vault = self._rpc, m.vault
        shape = await self._shape(m)
        calls: list[tuple[str, str]] = [(vault, abi.TOTAL_ASSETS), (vault, abi.PERFORMANCE_FEE),
                                        (vault, abi.MANAGEMENT_FEE), (vault, abi.MAX_RATE)]
        for r in shape.markets:
            calls += [(r.morpho, abi.MARKET + r.market_id[2:]),
                      (r.morpho, abi.POSITION + r.market_id[2:] + abi.addr_word(r.adapter))]
        got = _need(await rpc.call_many(calls))
        total = Decimal(abi.uint(got[0])) / Decimal(10) ** 18
        perf, mgmt, max_rate = abi.wad(abi.uint(got[1])), abi.wad(abi.uint(got[2])), abi.wad(abi.uint(got[3]))

        states = [(r, [abi.uint(got[4 + 2 * k], w) for w in range(6)], abi.uint(got[5 + 2 * k], 0))
                  for k, r in enumerate(shape.markets)]
        rate_calls = [(r.irm, abi.BORROW_RATE_VIEW + r.params[2:2 + 320] + "".join(abi.word(x) for x in mw))
                      for r, mw, _ in states if int(r.irm, 16)]        # sin IRM (mercado «idle») no hay tasa: rinde 0
        rates = iter(_need(await rpc.call_many(rate_calls)) if rate_calls else [])

        slices: list[MarketSlice] = []
        for r, mw, shares in states:
            rate_raw = next(rates) if int(r.irm, 16) else None
            supply_assets, supply_shares, borrow_assets, fee = mw[0], mw[1], mw[2], mw[5]
            assets = Decimal(shares * (supply_assets + VIRTUAL_ASSETS) // (supply_shares + VIRTUAL_SHARES)) / Decimal(10) ** 18
            if rate_raw is None or assets <= 0:
                continue
            rate = Decimal(abi.uint(rate_raw)) / WAD
            util = Decimal(borrow_assets) / Decimal(supply_assets) if supply_assets else Decimal(0)
            slices.append(MarketSlice(assets, rate, min(util, Decimal(1)), Decimal(fee) / WAD))
        return vault_apy(total, slices, perf, mgmt, max_rate)
