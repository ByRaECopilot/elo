"""Textos de la bolsa de Elo (reporte de la mañana, tarjeta del Panel, Actividad): español neutro con tuteo, «belo» en
minúscula. Nada promete rendimiento: la estimación va rotulada y la línea de riesgo viaja en todo lo que se mueve o se
propone mover. Las comisiones no se inventan: entre alcancías de la misma moneda belo no publica ninguna, y entre
monedas distintas el costo del cambio sale del precio público de belo (compra contra venta) y, si no se pudo leer o no es
positivo, se dice que lo muestra belo antes de confirmar."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from apoyo.domain import BagDecision, Money, Vault
from apoyo.explain import YIELD_CAVEAT, belo_fx_cost_sentence, rate_text

PROFILE_ADJ = {"conservative": "conservador", "moderate": "moderado", "aggressive": "arriesgado"}
PROFILE_TITLE = {"conservative": "Conservador", "moderate": "Moderado", "aggressive": "Arriesgado"}

RISK_LINE = "Es rendimiento variable de un protocolo externo; puede bajar o perderse."
SAME_CURRENCY_FEE = "belo no publica comisión por mover entre alcancías de la misma moneda."
OTHER_CURRENCY_FEE = "belo te muestra el costo del cambio antes de confirmar."


def fx_cost_text(cost_pct: Decimal | None) -> str:
    """La frase del costo del cambio, o la de siempre si no hay un costo positivo que decir."""
    return belo_fx_cost_sentence(cost_pct) or OTHER_CURRENCY_FEE


AWAITING_CODE = "Esperando tu código en belo"
CONFIRM_IN_BELO = "Confírmalo en belo con tu código: Elo no mueve nada de tu cuenta."


def points(gain: Decimal) -> str:
    """1,01 · 1 · 0,50: puntos porcentuales con dos decimales cuando no son enteros."""
    shown = gain.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    whole, frac = divmod(int(shown * 100), 100)
    return str(whole) if frac == 0 else f"{whole},{frac:02d}"


def points_text(gain: Decimal) -> str:
    shown = points(gain)
    return f"{shown} {'punto' if shown == '1' else 'puntos'}"


def profile_summary(profile: str, min_dollars: Decimal, min_other: Decimal | None) -> str:
    """Lo que hace cada perfil, en una frase para la pantalla del plan."""
    if profile == "conservative":
        return (f"Solo entre alcancías en dólares y solo si la mejora es de {points_text(min_dollars)} o más. "
                "Mueve poco y no cambia de moneda.")
    if profile == "moderate":
        return (f"Solo entre alcancías en dólares; mueve con una mejora de {points_text(min_dollars)} o más. "
                "No cambia de moneda.")
    other = points_text(min_other) if min_other is not None else "un margen alto"
    return (f"En dólares mueve desde {points_text(min_dollars)}. Puede ir a otra moneda solo si la mejora es de {other} "
            "o más, y entonces te avisa del riesgo de tipo de cambio.")


def _vault(v: Vault) -> str:
    detail = ", ".join(x for x in (v.currency, rate_text(v.rate_pct) if v.rate_pct is not None else None) if x)
    return f"«{v.name}» ({detail})"


def _extra(d: BagDecision) -> str:
    est = d.extra_monthly_minor
    if est is None:
        return ""
    amount = "menos de USD 0,01" if est == 0 else f"~{Money(est, 'USD').display}"
    cave = YIELD_CAVEAT if not d.fx_risk else "estimado, sin contar el tipo de cambio; la tasa es variable y puede bajar"
    return f" Rendiría {amount} más al mes ({cave})."


def _fee_and_risk(d: BagDecision) -> str:
    if d.same_currency:
        fee = SAME_CURRENCY_FEE
    else:
        fee = fx_cost_text(d.fx_cost_pct)
    out = f" {fee}"
    if d.fx_risk:
        out += (f" Ojo con el riesgo de tipo de cambio: {_vault(d.target) if d.target else 'el destino'} está en otra "
                "moneda y lo que ganes en tasa puede perderse si el tipo de cambio se mueve en tu contra.")
    return out + f" {RISK_LINE}"


def executed(d: BagDecision, profile: str) -> str:
    """Lo que Elo hizo esta noche (solo en la demo: el dinero es simulado)."""
    assert d.moves and d.source and d.target and d.gain_pct is not None
    return (f"Esta noche moví {Money(d.amount_minor, 'USD').display} de {_vault(d.source)} a {_vault(d.target)}: "
            f"por tu perfil {PROFILE_ADJ[profile]}, la mejora de {points_text(d.gain_pct)} lo justificaba."
            f"{_extra(d)}{_fee_and_risk(d)}")


def proposed(d: BagDecision, profile: str) -> str:
    """Lo que Elo propone en una cuenta con belo real: nada se mueve hasta que la persona lo confirme en belo."""
    assert d.moves and d.source and d.target and d.gain_pct is not None
    return (f"Te propongo mover {Money(d.amount_minor, 'USD').display} de {_vault(d.source)} a {_vault(d.target)}: "
            f"por tu perfil {PROFILE_ADJ[profile]}, la mejora de {points_text(d.gain_pct)} lo justificaría."
            f"{_extra(d)}{_fee_and_risk(d)} {CONFIRM_IN_BELO}")


def nothing(d: BagDecision, profile: str) -> str:
    """Una noche sin movimiento: se ve en el Panel, no se avisa por Telegram."""
    adj = PROFILE_ADJ.get(profile, profile)
    here = f"«{d.source.name}»" if d.source else "tu alcancía"
    if d.reason == "best_here":
        return f"Esta noche no moví nada: tu bolsa ya está en {here}, la que mejor rinde para tu perfil {adj}."
    if d.reason == "below_threshold" and d.target and d.gain_pct is not None and d.threshold_pct is not None:
        costed = (f", contando el costo del cambio (~{rate_text(d.fx_cost_pct)})"
                  if d.fx_cost_pct is not None and d.fx_cost_pct > 0 else "")
        return (f"Esta noche no moví nada: «{d.target.name}» rinde {points_text(d.gain_pct)} más que {here}, pero tu "
                f"perfil {adj} pide {points_text(d.threshold_pct)} o más para moverla{costed}.")
    if d.reason == "unknown_location":
        return "Esta noche no moví nada: no sé en qué alcancía está tu bolsa. Dímelo en tu plan y la reviso."
    if d.reason == "location_rate_unknown":
        return f"Esta noche no moví nada: no pude leer la tasa de {here}, así que no comparé."
    if d.reason == "empty":
        return f"Esta noche no moví nada: {here} no tiene saldo para mover."
    if d.reason == "off_profile":
        return f"Esta noche no moví nada: tu perfil {adj} no mueve la bolsa fuera de los dólares."
    if d.reason == "no_vaults":
        return "Esta noche no moví nada: no encontré alcancías en tu cuenta."
    return "Esta noche no moví nada."


NO_DATA = "Esta noche no moví nada: no pude leer tus alcancías de belo."
NO_PERMISSION = ("Esta noche no moví nada: para revisar tus alcancías y sus tasas necesito el permiso de lectura de "
                 "alcancías en belo.")
