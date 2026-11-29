"""Dónde poner el ahorro de un corte (y dónde debe estar la bolsa de Elo, al final): lógica pura, sin red ni registro. Solo propone; nunca mueve dinero.

Regla (en este orden):
1. La alcancía de la meta, si existe (mismo nombre que la meta) y está en dólares como el ahorro.
2. Si no, la de mayor tasa entre las alcancías en dólares (USD, USDT, USDC) con tasa legible. Desempate: mayor saldo,
   luego el nombre en orden alfabético sin acentos ni mayúsculas.
3. Sin ninguna alcancía en dólares, propone crear una.
Cuando gana la de la meta y otra alcancía en dólares rinde más (ambas con tasa legible), se anota como `better` para
decirlo como dato; nunca cambia la propuesta. Una cuenta sin belo conectado solo propone conectarlo (`connect_advice`).

La estimación mensual es `monto × tasa anual / 12` en Decimal, redondeada a centavos «hacia el más cercano». Sin tasa
legible no se estima. La tasa de belo es variable: el texto que se muestra lo dice, esto solo calcula.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, replace
from collections.abc import Mapping
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

from .twin import MAX_RATE_PCT, TwinContext

DOLLAR_CURRENCIES = ("USD", "USDT", "USDC")      # el ahorro está en dólares: solo estas comparten moneda con él

AdviceKind = Literal["goal", "best_rate", "create", "connect"]


@dataclass(frozen=True)
class Vault:
    name: str
    currency: str | None
    rate_pct: Decimal | None = None               # tasa anual en porcentaje: 3,33 % es Decimal("3.33")
    balance: Decimal | None = None


@dataclass(frozen=True)
class SavingAdvice:
    kind: AdviceKind
    amount_minor: int                              # USD, centavos: lo que se propone poner
    vault: Vault | None                            # None solo cuando se propone crear una
    monthly_estimate_minor: int | None             # None si la tasa no se pudo leer (o si se propone crear)
    compared: int = 0                              # alcancías en dólares que se compararon
    better: Vault | None = None                    # solo con `goal`: otra alcancía en dólares con tasa mayor, como dato
    twin: TwinContext | None = None                # lo leído de Twin para comparar; nunca cambia la propuesta


def parse_rate_pct(raw: object) -> Decimal | None:
    """«3.33%», «3,33 %», «3.33», 3.33 -> Decimal('3.33'). Lo que no sea un porcentaje razonable (>= 0) es None."""
    if raw is None or isinstance(raw, bool):
        return None
    text = str(raw).strip().removesuffix("%").strip().replace(",", ".")
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    return value if value.is_finite() and 0 <= value <= MAX_RATE_PCT else None


def monthly_estimate_minor(amount_minor: int, rate_pct: Decimal) -> int:
    """USD centavos que rendiría `amount_minor` en un mes con esa tasa anual: monto × tasa / 12, sin float."""
    return int((Decimal(amount_minor) * rate_pct / 1200).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _norm(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(c for c in folded if not unicodedata.combining(c)).split())


def _is_dollar(v: Vault) -> bool:
    return (v.currency or "").upper() in DOLLAR_CURRENCIES


def _rank(v: Vault) -> tuple[Decimal, Decimal, str]:
    """Orden de «mejor primero»: mayor tasa, luego mayor saldo, luego nombre."""
    return (-(v.rate_pct or Decimal(0)), -(v.balance or Decimal(0)), _norm(v.name))


def _with(kind: AdviceKind, amount_minor: int, vault: Vault, compared: int, better: Vault | None = None) -> SavingAdvice:
    estimate = None if vault.rate_pct is None else monthly_estimate_minor(amount_minor, vault.rate_pct)
    return SavingAdvice(kind, amount_minor, vault, estimate, compared, better)


def connect_advice(amount_minor: int) -> SavingAdvice | None:
    """Una cuenta sin belo conectado no tiene alcancías que comparar: solo se le dice que lo conecte."""
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int) or amount_minor <= 0:
        return None
    return SavingAdvice("connect", amount_minor, None, None)


def advise(vaults: list[Vault], amount_minor: int, goal_name: str | None = None) -> SavingAdvice | None:
    """La propuesta para `amount_minor` (USD centavos) o None si no hay nada que proponer (monto 0, o hay alcancías en
    dólares pero ninguna con tasa legible y ninguna es la de la meta)."""
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int) or amount_minor <= 0:
        return None
    dollars = [v for v in vaults if _is_dollar(v)]
    if goal_name:
        wanted = _norm(goal_name)
        for v in dollars:
            if _norm(v.name) == wanted:
                higher = [o for o in dollars if o is not v and o.rate_pct is not None and v.rate_pct is not None
                          and o.rate_pct > v.rate_pct]
                return _with("goal", amount_minor, v, len(dollars), min(higher, key=_rank) if higher else None)
    rated = [v for v in dollars if v.rate_pct is not None]
    if rated:
        best = min(rated, key=_rank)
        return _with("best_rate", amount_minor, best, len(rated))
    if dollars:
        return None
    return SavingAdvice("create", amount_minor, None, None, 0)


# ------------------------------------------------------------------------------------------------ la bolsa de Elo
# El agente nocturno decide dónde debe estar la bolsa con las mismas piezas de arriba (alcancías en dólares, tasas
# legibles, estimación mensual en Decimal), sumando el perfil de la persona. Sigue siendo lógica pura: no mueve nada.
Profile = Literal["conservative", "moderate", "aggressive"]
PROFILES: tuple[Profile, ...] = ("conservative", "moderate", "aggressive")


@dataclass(frozen=True)
class ProfilePolicy:
    """Cuánto debe mejorar la tasa (en puntos porcentuales) para que la bolsa se mueva."""

    min_gain_dollars: Decimal                      # entre alcancías en dólares (USD, USDT, USDC)
    min_gain_other_currency: Decimal | None        # a una alcancía en otra moneda; None = nunca sale de los dólares


PROFILE_POLICIES: dict[str, ProfilePolicy] = {
    "conservative": ProfilePolicy(Decimal("1"), None),
    "moderate": ProfilePolicy(Decimal("0.5"), None),
    # el umbral alto es a propósito: la tasa de otra moneda no se compara 1 a 1 con la de dólares (tipo de cambio)
    "aggressive": ProfilePolicy(Decimal("0.25"), Decimal("5")),
}

BagReason = Literal["move", "best_here", "below_threshold", "unknown_location", "location_rate_unknown", "empty",
                    "off_profile", "no_vaults"]


@dataclass(frozen=True)
class BagDecision:
    reason: BagReason
    moves: bool
    amount_minor: int = 0                          # USD, centavos: lo que se mueve (0 si no se mueve)
    source: Vault | None = None
    target: Vault | None = None                    # con `moves`; sin él, la mejor opción vista (si la hubo)
    gain_pct: Decimal | None = None                # puntos porcentuales de mejora (target - source)
    extra_monthly_minor: int | None = None         # lo que rendiría de más al mes, estimado
    fx_risk: bool = False                          # el destino está en otra moneda que los dólares
    same_currency: bool = False                    # origen y destino con la MISMA moneda (código idéntico)
    threshold_pct: Decimal | None = None           # lo que el perfil pedía para el mejor candidato (con el costo del cambio, si se leyó)
    fx_cost_pct: Decimal | None = None             # costo del cambio de moneda (referencia en la red); None = no se leyó


def find_vault(vaults: list[Vault], name: str | None) -> Vault | None:
    """La alcancía con ese nombre (sin distinguir mayúsculas ni acentos), o None."""
    if not name:
        return None
    wanted = _norm(name)
    return next((v for v in vaults if _norm(v.name) == wanted), None)


# Costo del cambio de moneda por tramo: (moneda, "to" = entrar a esa moneda | "from" = salir de ella) -> % que cuesta.
FxCosts = Mapping[tuple[str, str], Decimal]


def move_fx_cost(here: Vault, target: Vault, fx_costs: FxCosts | None) -> Decimal | None:
    """Lo que cuesta cambiar de moneda al mover de `here` a `target`: la suma de los tramos que salen de los dólares o
    entran a ellos. None si no hay cambio de moneda o si falta el costo de algún tramo (sin dato no se descuenta nada)."""
    if fx_costs is None or (here.currency or "").upper() == (target.currency or "").upper():
        return None
    legs: list[tuple[str, str]] = []
    if not _is_dollar(here):
        legs.append(((here.currency or "").upper(), "from"))
    if not _is_dollar(target):
        legs.append(((target.currency or "").upper(), "to"))
    if not legs or any(leg not in fx_costs for leg in legs):
        return None
    return sum((fx_costs[leg] for leg in legs), Decimal(0))


def decide_bag(vaults: list[Vault], here: Vault | None, bag_minor: int, profile: str,
               fx_costs: FxCosts | None = None) -> BagDecision:
    """¿Dónde debe estar la bolsa esta noche? `here` es la alcancía donde está hoy. Mueve como mucho `bag_minor` (nunca
    más que el saldo de la alcancía de origen, si se lee), solo a una alcancía con tasa legible, solo si la mejora alcanza
    el umbral del perfil, y nunca a la misma. Elige la de mayor tasa entre las que alcanzan su umbral.

    Con `fx_costs` (lo que cuesta cambiar de moneda, leído de la red) la mejora de un año debe cubrir ese costo ADEMÁS del
    umbral del perfil: se compara `mejora − costo` contra el umbral. Sin el dato del tramo, el criterio es el de siempre."""
    policy = PROFILE_POLICIES.get(profile)
    if policy is None or isinstance(bag_minor, bool) or not isinstance(bag_minor, int) or bag_minor <= 0:
        return BagDecision("off_profile", False)
    if not vaults:
        return BagDecision("no_vaults", False)
    if here is None:
        return BagDecision("unknown_location", False)
    if here.rate_pct is None:
        return BagDecision("location_rate_unknown", False, source=here)
    amount = bag_minor
    if here.balance is not None and _is_dollar(here):     # el saldo de otra moneda no se compara con dólares
        amount = min(amount, int((here.balance * 100).to_integral_value(rounding=ROUND_DOWN)))
    if amount <= 0:
        return BagDecision("empty", False, source=here)
    if not _is_dollar(here) and policy.min_gain_other_currency is None:
        return BagDecision("off_profile", False, source=here)      # su perfil no toca otras monedas, ni para salir de ellas
    best_seen: tuple[Vault, Decimal, Decimal, Decimal | None] | None = None
    eligible: list[tuple[Vault, Decimal, Decimal | None]] = []
    for v in vaults:
        if v is here or _norm(v.name) == _norm(here.name) or v.rate_pct is None:
            continue
        other = not _is_dollar(v)
        need = policy.min_gain_other_currency if other else policy.min_gain_dollars
        if need is None:
            continue
        gain = v.rate_pct - here.rate_pct
        cost = move_fx_cost(here, v, fx_costs)
        if best_seen is None or gain - (cost or 0) > best_seen[1] - (best_seen[3] or 0):
            best_seen = (v, gain, need, cost)
        if gain - (cost or 0) >= need:
            eligible.append((v, gain, cost))
    if not eligible:
        if best_seen is not None and best_seen[1] > 0:
            return BagDecision("below_threshold", False, source=here, target=best_seen[0], gain_pct=best_seen[1],
                               threshold_pct=best_seen[2] + (best_seen[3] or 0), fx_cost_pct=best_seen[3])
        return BagDecision("best_here", False, source=here)
    target, gain, cost = min(eligible, key=lambda t: _rank(t[0]))
    return BagDecision("move", True, amount, here, target, gain, monthly_estimate_minor(amount, gain),
                       fx_risk=not _is_dollar(target) or not _is_dollar(here),
                       same_currency=(here.currency or "").upper() == (target.currency or "").upper(),
                       fx_cost_pct=cost)


def with_twin(advice: SavingAdvice, twin: TwinContext | None) -> SavingAdvice:
    """La misma propuesta con lo leído de Twin al lado. Solo hay algo que comparar si propone una alcancía de belo; la
    alcancía propuesta, el monto y la estimación no cambian."""
    if twin is None or advice.vault is None:
        return advice
    return replace(advice, twin=twin)
