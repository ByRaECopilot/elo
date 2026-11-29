"""Twin Stablecoins, lado puro: cuentas en Decimal sin red ni reloj. Solo mide y compara; nunca mueve nada.

- Costo de un cambio DENTRO de belo: lo que separa su precio de compra y de venta (bid/ask de la API pública) del mid.
- Costo de cambiar en el pool de Curve (fuera de belo): lo que la cotización del pool pierde frente al mid de belo. Es solo
  una parte de mover el ahorro a Twin: faltan el retiro de belo y el gas de Arbitrum, que Elo no calcula.
- Rendimiento de un vault de Morpho (V2) de Twin: lo que pagan los mercados donde el vault presta, ponderado por lo que
  tiene prestado y diluido por lo que está sin prestar, menos las comisiones del vault. Es el rendimiento DE HOY de un
  protocolo de terceros: variable, no garantizado, no una promesa.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, localcontext

SECONDS_PER_YEAR = 31_536_000
WAD = Decimal(10) ** 18
# Tope de verosimilitud: una tasa anual (en %) mayor a esto es un dato roto de la fuente, no una tasa. Lo que se pasa es «sin dato».
MAX_RATE_PCT = Decimal(1000)
LENT_TOLERANCE = Decimal("1.1")        # lo prestado puede superar un poco al total guardado (intereses aún sin sumar)
MIN_COST_PCT = Decimal(-100)          # un pool que pagara más del doble del mid es un dato roto

# Moneda local (código ISO que lee belo) -> token de Twin (1:1 con esa moneda). Fuente: página oficial de Twin.
TWIN_TOKEN_BY_CURRENCY: dict[str, str] = {
    "ARS": "ARGt", "BRL": "BRAt", "COP": "COLt", "PEN": "PERt", "MXN": "MEXt", "CLP": "CHLt", "BOB": "BOLt",
}


_BY_CODE = {**TWIN_TOKEN_BY_CURRENCY, **{t.upper(): t for t in TWIN_TOKEN_BY_CURRENCY.values()}}


def twin_token_for(currency: str | None) -> str | None:
    """El token de Twin de una moneda local, dada por su código ISO («PEN») o por el ticker del token («PERt»)."""
    return _BY_CODE.get((currency or "").strip().upper())


def fx_cost_pct(amount_in: Decimal, amount_out: Decimal, mid_out_per_in: Decimal) -> Decimal:
    """Costo implícito en %: `(1 - recibido / (entregado × mid)) × 100`. Positivo = la red da menos que el mid.
    Lanza ValueError con montos o precio que no sean positivos o con un resultado inverosímil."""
    if amount_in <= 0 or amount_out < 0 or mid_out_per_in <= 0:
        raise ValueError("montos o precio inválidos")
    cost = (1 - amount_out / (amount_in * mid_out_per_in)) * 100
    if cost < MIN_COST_PCT:
        raise ValueError("costo inverosímil")
    return cost


def belo_spread_cost_pct(bid: Decimal, ask: Decimal, direction: str) -> Decimal:
    """Costo de cambiar dentro de belo, frente al mid del par `USDT/<moneda>` (cuántas unidades de la moneda por 1 USDT).
    `buy` = dólares -> moneda local: belo paga el bid, `(1 − bid/mid) × 100`. `sell` = moneda local -> dólares: belo cobra el
    ask, `(1 − mid/ask) × 100`. Nunca es negativo. Lanza ValueError con un libro inválido."""
    if bid <= 0 or ask < bid or direction not in ("buy", "sell"):
        raise ValueError("libro de precios inválido")
    mid = (bid + ask) / 2
    return (1 - bid / mid) * 100 if direction == "buy" else (1 - mid / ask) * 100


@dataclass(frozen=True)
class MarketSlice:
    """Un mercado de Morpho Blue donde el vault tiene dinero prestado."""

    assets: Decimal              # lo que el vault tiene prestado ahí, en unidades del token
    borrow_rate_per_s: Decimal   # tasa de préstamo por segundo (WAD ya dividido: 1e-9 ≈ 3 % anual)
    utilization: Decimal         # 0..1
    market_fee: Decimal          # comisión del mercado (fracción 0..1)


def market_supply_apy(m: MarketSlice) -> Decimal:
    """APY de quien presta en el mercado: `(e^(tasa·segundos) − 1) × utilización × (1 − comisión)`."""
    with localcontext() as ctx:
        ctx.prec = 40
        borrow_apy = (m.borrow_rate_per_s * SECONDS_PER_YEAR).exp() - 1
        return borrow_apy * m.utilization * (1 - m.market_fee)


@dataclass(frozen=True)
class VaultApy:
    vault_apy_pct: Decimal               # lo que rinde el vault HOY sobre todo lo depositado (neto de comisiones y tope)
    market_apy_pct: Decimal | None       # lo que pagan los mercados donde sí presta (None si no presta nada)
    lent_share_pct: Decimal              # % de lo depositado que está prestado (el resto no rinde)

    def __post_init__(self) -> None:
        """Lo inverosímil no existe: un rendimiento fuera de rango es un dato roto de la fuente y se rechaza aquí."""
        values = [self.vault_apy_pct, self.lent_share_pct] + ([] if self.market_apy_pct is None else [self.market_apy_pct])
        if not all(v.is_finite() and 0 <= v <= MAX_RATE_PCT for v in values) or self.lent_share_pct > 100:
            raise ValueError("rendimiento inverosímil")


def vault_apy(total_assets: Decimal, markets: list[MarketSlice], performance_fee: Decimal,
              management_fee_per_s: Decimal, max_rate_per_s: Decimal) -> VaultApy:
    """Rendimiento de referencia de un vault V2: Σ(prestado × APY del mercado) / total depositado, menos la comisión de
    desempeño y la de gestión, con el tope `maxRate` del vault. Sin total depositado no hay rendimiento que calcular."""
    if total_assets <= 0:
        raise ValueError("el vault no tiene depósitos")
    lent = sum((m.assets for m in markets), Decimal(0))
    if lent > total_assets * LENT_TOLERANCE:
        raise ValueError("el vault presta más de lo que dice tener")        # los intereses sin cobrar explican poco, no esto
    earning = sum((m.assets * market_supply_apy(m) for m in markets), Decimal(0))
    gross = earning / total_assets
    net = gross * (1 - performance_fee) - management_fee_per_s * SECONDS_PER_YEAR
    net = min(max(net, Decimal(0)), max_rate_per_s * SECONDS_PER_YEAR)
    market = None if lent <= 0 else earning / lent
    return VaultApy(net * 100, None if market is None else market * 100, min(lent / total_assets, Decimal(1)) * 100)


@dataclass(frozen=True)
class TwinReference:
    """Lo que Elo lee de Twin para una moneda local, en el momento `read_at`. Cada dato puede faltar por separado."""

    token: str
    currency: str
    read_at: datetime
    pool_cost_pct: Decimal | None = None        # costo de cambiar USD -> token en el pool de Curve (puede ser <= 0); None = no se leyó
    vault: VaultApy | None = None


@dataclass(frozen=True)
class TwinContext:
    """Twin está consultado para una propuesta de ahorro. `reference` es None cuando la consulta no dio nada: el texto lo dice
    y la recomendación sigue siendo la de siempre. Que no haya contexto (None) significa que Twin no aplica a esa cuenta."""

    reference: TwinReference | None
