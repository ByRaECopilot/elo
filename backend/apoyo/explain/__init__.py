"""Frases de explicación (functional.md §9): plantillas deterministas sobre campos ya calculados por el código.

El modelo no interviene: lo que se muestra es la plantilla, y los tests comparan texto exacto.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel

from apoyo.domain import CutSchedule, TwinReference, MandateRules, MonthEndCut, MonthlyDayCut, Money, SavingAdvice, WeeklyCut
from apoyo.domain.texts import RULE_TEXT
from apoyo.domain.timeutil import MONTH_NAMES_ES


class ExplanationFields(BaseModel):
    template_id: str
    amount_local: str
    amount_usd: str
    counterpart: str
    method: str | None = None
    purpose: str | None = None
    beneficiary: str | None = None
    reason: str = ""
    rule_code: str = ""
    rule_text: str = ""
    expires_local: str | None = None
    window: str | None = None            # «15 min»
    goal_progress: str | None = None
    fx_note: str | None = None
    saving_advice: str | None = None     # `saving_advice_text` ya armado


PROPOSAL_NOTE = "Elo propone; todavía no mueve dinero en tu belo."
ADVICE_NOTE = "Elo propone; no mueve dinero."
CONNECT_TEXT = "Conecta tu belo para que te diga en qué alcancía rinde más tu ahorro."
YIELD_CAVEAT = "estimado; la tasa es variable y puede bajar"
TEAM_SAVINGS_NOTE = "Lo pagué por belo, sin pasar por una transferencia bancaria."


def _opt(prefix: str, value: str | None, suffix: str = "") -> str:
    return f"{prefix}{value}{suffix}" if value else ""


def _differs(amount_usd: str, amount_local: str, fx_note: str | None) -> str | None:
    """El equivalente en USD solo se dice si el pago no es ya en dólares."""
    return None if amount_usd == amount_local else f"{amount_usd}{fx_note or ''}"


def render(f: ExplanationFields) -> str:
    t = f.template_id
    if t == "own_payment.executed":
        return f"Pagué {f.amount_local} ({f.amount_usd}) de {f.counterpart}{_opt(' ', f.method)}: {f.reason}. {f.rule_text}"
    if t == "support.executed":
        return (f"Envié {f.amount_local} ({f.amount_usd}{f.fx_note or ''}) a {f.beneficiary}"
                f"{_opt(' para ', f.purpose)}{_opt(' ', f.method)}. {f.rule_text}")
    if t == "support.pending_approval":
        return (f"Preparé {f.amount_local} ({f.amount_usd}) para {f.beneficiary}{_opt(' (', f.purpose, ')')}. "
                f"{f.rule_text} Queda reservado; si no respondes antes de las {f.expires_local}, no se envía.")
    if t.startswith("order."):
        to = f.beneficiary or f.counterpart
        what = f"{f.amount_local}{_opt(' (', _differs(f.amount_usd, f.amount_local, f.fx_note), ')')} a {to}{_opt(' para ', f.purpose)}"
        if t == "order.pending_approval":
            return (f"Armé el pago que pediste: {what}. Nada sale sin tu OK; si no respondes antes de las "
                    f"{f.expires_local}, no se envía.")
        if t == "order.executed":
            return f"Pagué {what}, como pediste y aprobaste tú."
        if t == "order.proposed":
            return f"Propongo pagar {what}, como pediste. {PROPOSAL_NOTE}"
    if t == "team.executed":
        return (f"Pagué {f.amount_local}{_opt(' (', _differs(f.amount_usd, f.amount_local, f.fx_note), ')')} a "
                f"{f.beneficiary} por el {f.purpose}. {TEAM_SAVINGS_NOTE} {f.rule_text}")
    if t == "team.pending_approval":
        return (f"Preparé {f.amount_local}{_opt(' (', _differs(f.amount_usd, f.amount_local, None), ')')} para "
                f"{f.beneficiary}{_opt(' (', f.purpose, ')')}. {f.rule_text} Queda reservado; si no respondes antes de "
                f"las {f.expires_local}, no se envía.")
    if t == "team.proposed":
        return (f"Propongo pagar {f.amount_local}{_opt(' (', _differs(f.amount_usd, f.amount_local, f.fx_note), ')')} a "
                f"{f.beneficiary} por el {f.purpose}. {PROPOSAL_NOTE}")
    if t == "savings.executed":
        return (f"Aparté {f.amount_usd} en dólares digitales en {f.counterpart}{_opt(' (', f.goal_progress, ')')}. "
                f"El rendimiento es variable y puede bajar: no está garantizado.{_opt(' ', f.saving_advice)}")
    if t == "own_payment.proposed":
        return f"Propongo pagar {f.amount_local} ({f.amount_usd}) a {f.counterpart}: {f.reason}. {PROPOSAL_NOTE}"
    if t == "support.proposed":
        return (f"Propongo enviar {f.amount_local} ({f.amount_usd}{f.fx_note or ''}) a {f.beneficiary}"
                f"{_opt(' para ', f.purpose)}. {PROPOSAL_NOTE}")
    if t == "savings.proposed":
        return (f"Propongo apartar {f.amount_usd} en dólares digitales en {f.counterpart}"
                f"{_opt(' (', f.goal_progress, ')')}. El rendimiento es variable y puede bajar: no está garantizado. "
                f"{_opt('', f.saving_advice, ' ')}{PROPOSAL_NOTE}")
    if t == "any.proposal_expired":
        return f"La propuesta de {f.amount_local} para {f.counterpart} venció con el mes. No se movió nada en tu belo."
    if t == "any.blocked":
        return f"Frené {f.amount_local} ({f.amount_usd}) hacia {f.counterpart}: {f.rule_text}"
    if t == "any.unknown":
        return f"Aún no sé si salió {f.amount_local} hacia {f.counterpart}; lo cuento como gastado hasta confirmarlo."
    if t == "any.failed":
        return f"No salió {f.amount_local} hacia {f.counterpart}: Belo lo rechazó. No se descontó nada."
    if t == "any.rejected":
        return f"No envié {f.amount_local} a {f.counterpart}: elegiste «No enviar». La reserva quedó libre."
    if t == "any.expired":
        return f"No envié {f.amount_local} a {f.counterpart}: pasó el plazo de {f.window} sin tu OK. La reserva quedó libre."
    if t == "any.queued":
        return f"Preparé {f.amount_local} ({f.amount_usd}) hacia {f.counterpart}. {f.rule_text}"
    raise ValueError(f"plantilla desconocida: {t}")


def rate_text(rate_pct: Decimal) -> str:
    """3,33 % · 3 % · 3,50 %: dos decimales cuando no es entera; la cuenta usa la tasa exacta, esto solo la muestra."""
    shown = rate_pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    whole, frac = divmod(int(shown * 100), 100)
    return f"{whole} %" if frac == 0 else f"{whole},{frac:02d} %"


def _positive(cost_pct: Decimal | None) -> Decimal | None:
    """El costo redondeado a centésimas si es mayor que cero; si no, None. Un costo que no es positivo no se muestra como cifra:
    ni «0 %» ni «menos de 0,01 %», porque eso sugeriría un cambio gratis."""
    if cost_pct is None:
        return None
    shown = cost_pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return shown if shown > 0 else None


def belo_fx_cost_sentence(cost_pct: Decimal | None) -> str | None:
    """«Cambiar te costaría ~2,46 % hoy (…)»: lo que separa el precio de compra y de venta de belo (su API pública de precios)
    del precio medio, para un cambio DENTRO de belo. None si no hay un costo positivo: quien llama usa su texto de respaldo."""
    shown = _positive(cost_pct)
    if shown is None:
        return None
    return (f"Cambiar te costaría ~{rate_text(shown)} hoy (precio público de belo, compra contra venta; "
            "belo te muestra el costo final antes de confirmar).")


POOL_COSTS_MISSING = "No calculo cuánto costaría moverlo: faltan el cambio, el retiro de belo y el gas de Arbitrum."


def pool_cost_sentence(cost_pct: Decimal | None) -> str:
    """El costo de cambiar en el pool de Curve (fuera de belo), que es solo una parte de mover el ahorro a Twin: no incluye el
    retiro de belo ni el gas de Arbitrum. Sin un costo positivo no da cifra y dice qué falta."""
    shown = _positive(cost_pct)
    if shown is None:
        return POOL_COSTS_MISSING
    return (f"Cambiar en el pool de Curve costaría ~{rate_text(shown)} hoy (cotización de referencia en la red, solo la ida), "
            "sin contar el retiro de belo ni el gas de Arbitrum.")


def _small_pct(value: Decimal) -> str:
    return "menos de 0,01 %" if value < Decimal("0.01") else f"~{rate_text(value)}"


TWIN_DOWN = "No pude consultar Twin ahora, así que esta propuesta es solo con tus alcancías de belo."


def twin_comparison_text(advice: SavingAdvice) -> str:
    """Lo que dice Elo de Twin al lado de la propuesta de belo. Es una referencia de un protocolo de terceros (variable,
    sin garantía), no una recomendación: la propuesta no cambia y mover el ahorro exige salir de belo, a decisión de la
    persona. Sin lectura de Twin lo dice y no inventa ninguna cifra."""
    if advice.twin is None or advice.vault is None:
        return ""
    ref: TwinReference | None = advice.twin.reference
    if ref is None or ref.vault is None:
        return TWIN_DOWN
    v = advice.vault
    versus = f" frente a {rate_text(v.rate_pct)} en tu alcancía «{v.name}» de belo" if v.rate_pct is not None else ""
    text = f"En Twin ({ref.token}) el vault rinde hoy {_small_pct(ref.vault.vault_apy_pct)}{versus}"
    if ref.vault.lent_share_pct < 50:
        lent = ("hoy casi nada está prestado" if ref.vault.market_apy_pct is None
                else f"solo {_small_pct(ref.vault.lent_share_pct)} de lo depositado está prestado; donde se presta, "
                     f"paga {_small_pct(ref.vault.market_apy_pct)}")
        text += f" ({lent})"
    text += (f". Es DeFi de terceros: el rendimiento es variable, no está garantizado y puede bajar o perderse, y está en "
             f"{ref.token}, no en dólares.")
    return text + f" {pool_cost_sentence(ref.pool_cost_pct)} Para moverlo hace falta salir de belo: tú decides."


def saving_advice_text(advice: SavingAdvice, *, note: bool = True) -> str:
    """Dónde propone Elo poner el ahorro y por qué, en una frase; la estimación va rotulada como tal. Nunca promete
    rendimiento. Con `note` cierra diciendo que Elo propone y no mueve dinero (quien ya lo dice, lo pide en False).
    La moneda de la alcancía es la que lee belo."""
    amount = Money(advice.amount_minor, "USD").display
    v = advice.vault
    tail = f" {ADVICE_NOTE}" if note else ""
    if advice.kind == "connect":
        return CONNECT_TEXT
    if v is None:
        return f"No tienes una alcancía en dólares en belo: te propongo crear una y poner ahí {amount}.{tail}"
    detail = ", ".join(x for x in (v.currency, f"{rate_text(v.rate_pct)} anual" if v.rate_pct is not None else None) if x)
    if advice.kind == "goal":
        why = "es la de tu meta y está en dólares, como tu ahorro"
    elif advice.compared > 1:
        why = "tiene la tasa más alta de tus alcancías en dólares"
    else:
        why = "es tu alcancía en dólares, como tu ahorro"
    text = f"Te propongo poner {amount} en tu alcancía «{v.name}» ({detail}): {why}."
    est = advice.monthly_estimate_minor
    if est is None:
        text += " No pude leer su tasa, así que no estimo el rendimiento."
    elif est == 0 and advice.amount_minor > 0 and v.rate_pct:
        text += f" Rendiría menos de USD 0,01 al mes ({YIELD_CAVEAT})."
    else:
        text += f" Rendiría ~{Money(est, 'USD').display} al mes ({YIELD_CAVEAT})."
    b = advice.better
    if b is not None and b.rate_pct is not None:
        bdetail = ", ".join(y for y in (b.currency, rate_text(b.rate_pct)) if y)
        text += f" «{b.name}» rinde más ({bdetail}), pero no es la de tu meta: si prefieres rendimiento, cámbialo tú."
    twin = twin_comparison_text(advice)
    return text + (f" {twin}" if twin else "") + tail


def pct_text(bps: int) -> str:
    whole, rest = divmod(bps, 100)
    return f"{whole} %" if rest == 0 else f"{whole},{rest:02d} %"


def rule_text(code: str, mandate: MandateRules) -> str:
    return RULE_TEXT[code].format(
        cap=Money(mandate.per_move_cap_minor, "USD").display,
        cap_pct=pct_text(mandate.support_cap_income_bps),
        threshold=Money(mandate.approval_threshold_minor, "USD").display,
    )


_PURPOSE_PHRASES = {"luz y gas": "la luz y el gas", "cuota de la facultad": "la cuota de la facultad"}


def purpose_phrase(purpose: str) -> str:
    return _PURPOSE_PHRASES.get(purpose.strip().lower(), purpose)


def _join_es(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " y " + items[-1]


def support_purposes(support_items: list[tuple[str, str]]) -> str:
    """support_items = [(propósito, beneficiario)] → «la luz y el gas de Graciela y la cuota de la facultad de Tomás»."""
    return _join_es([f"{purpose_phrase(p)} de {b}" for p, b in support_items])


def month_name(month: str) -> str:
    return MONTH_NAMES_ES[int(month[5:7]) - 1]


def month_simple(*, month: str, came_in: str, own: str, support: str, support_items: list[tuple[str, str]],
                 saved: str, buffer: str, pending_ok: str | None, to_split: str | None, free_label: str,
                 free: str, expenses: str | None = None, expense_items: list[tuple[str, str]] | None = None,
                 proposal: bool = False, team: str | None = None) -> str:
    """`month.simple`: expenses, pending_ok y to_split solo aparecen cuando son mayores que cero (se pasan como None si
    no). `expense_items` son (categoría, monto) de mayor a menor. Con `proposal` (datos reales de belo) pagos, apoyo y
    ahorro son lo que Elo propone, no lo que hizo. `team` (lo pagado a tu equipo) solo aparece cuando es mayor que cero."""
    purposes = f" ({support_purposes(support_items)})" if support_items else ""
    if proposal:
        crew = f"pagar {team} a tu equipo, " if team else ""
        text = (f"En {month_name(month)} entraron {came_in} a tu belo. Elo propone pagar {own} de lo tuyo, {crew}apoyar con "
                f"{support}, guardar {saved} y dejar {buffer} de reserva; todavía no mueve dinero en tu belo.")
    else:
        crew = f"pagaste {team} a tu equipo, " if team else ""
        text = (f"En {month_name(month)} entraron {came_in}. Pagaste {own} de lo tuyo, {crew}apoyaste con {support}{purposes}, "
                f"guardaste {saved} y dejaste {buffer} de reserva.")
    if expenses:
        detail = f" ({_join_es([f'{label} {amount}' for label, amount in expense_items])})" if expense_items else ""
        text += f" Pagaste {expenses} con belo{detail}."
    if pending_ok:
        text += f" Esperan tu OK: {pending_ok}."
    if to_split:
        text += f" Falta repartir: {to_split}."
    return f"{text} {free_label}: {free}."


def period_text(*, next_local: str | None, collected: str, collections: int) -> str:
    """Próximo corte y lo cobrado en el período (el bot lo manda con `/corte`)."""
    if next_local is None:
        return "Falta tu firma en el plan: sin ella no hay cortes."
    if collections == 0:
        return f"Próximo corte: {next_local}. Todavía no hay cobros por repartir."
    plural = "cobro" if collections == 1 else "cobros"
    return (f"Próximo corte: {next_local}. Llevas {collected} en {collections} {plural} por repartir; "
            "no muevo nada hasta el corte.")


_BUCKET_ES = {"obligations": "tus pagos propios", "team": "tu equipo", "support": "tu apoyo", "buffer": "tu reserva",
              "savings": "tu ahorro"}


def trim_text(trim_reason: str, *, cap: str, buckets_before: list[str]) -> str:
    """Por qué se recortó el apoyo: `support_cap` (el tope del mes) o `not_enough` (lo de antes en tu orden)."""
    if trim_reason == "support_cap":
        return f"para no pasar tu tope de apoyo del mes ({cap})"
    if buckets_before:
        return f"para no tocar lo que pusiste antes en tu orden ({_join_es([_BUCKET_ES[b] for b in buckets_before])})"
    return "porque lo cobrado no alcanzó"


def cut_text(*, outcome: str, cut_local: str, base: str | None = None, own: str | None = None,
             support: str | None = None, buffer: str | None = None, saved: str | None = None,
             pending_text: str | None = None, support_sent: str | None = None, support_wanted: str | None = None,
             trim: str | None = None, proposal: bool = False, team: str | None = None) -> str:
    """Plantillas `cut.*`. `trim` (el `trim_text` ya armado) agrega `cut.trimmed` a `cut.planned`. `proposal` es el
    corte sobre datos reales de belo: reparte lo mismo pero solo como propuesta (`cut.proposed`). `team` (lo que se paga
    a tu equipo) solo se dice cuando ese corte pagó algo: sin él la frase es la de siempre."""
    crew = f"tu equipo {team}, " if team else ""
    if outcome == "planned" and proposal:
        text = (f"Corte del {cut_local}: con {base} que cobraste en el período propongo pagos propios {own}, "
                f"{crew}apoyo {support}, reserva {buffer} y ahorro {saved}.")
        if trim:
            text += (f" No alcanza para todo el apoyo: propongo {support_sent} de {support_wanted}, en la misma "
                     f"proporción para cada uno, {trim}.")
        return f"{text} {PROPOSAL_NOTE}"
    if outcome == "planned":
        text = (f"Corte del {cut_local}: repartí {base} que cobraste en el período. Pagos propios {own}, "
                f"{crew}apoyo {support}, reserva {buffer}, ahorro {saved}.")
        if pending_text:
            text += f" Necesita tu OK: {pending_text}."
        if trim:
            text += (f" No alcanzó para todo el apoyo: envié {support_sent} de {support_wanted}, en la misma "
                     f"proporción para cada uno, {trim}.")
        return text
    if outcome == "no_income":
        return f"Corte del {cut_local}: no entraron cobros en este período. No moví nada."
    if outcome == "paused":
        return f"Corte del {cut_local}: tu agente estaba en pausa. No moví nada; lo cobrado pasa al próximo corte."
    if outcome == "no_mandate":
        return f"Corte del {cut_local}: falta tu firma en el plan. No moví nada."
    if outcome == "error":
        return f"Corte del {cut_local}: algo falló y no moví nada; lo cobrado pasa al próximo corte."
    raise ValueError(f"resultado de corte desconocido: {outcome}")


def _cut_rule_plain(rule: WeeklyCut | MonthlyDayCut | MonthEndCut) -> str:
    if isinstance(rule, WeeklyCut):
        day = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")[rule.weekday - 1]
        return f"cada {day} a las {rule.time}"
    if isinstance(rule, MonthlyDayCut):
        return f"el día {rule.day} de cada mes a las {rule.time}"
    return f"el último día de cada mes a las {rule.time}"


def cuts_plain(schedule: CutSchedule, tz: str) -> str:
    place = tz.split("/")[-1].replace("_", " ")
    return f"Cortes: {_join_es([_cut_rule_plain(r) for r in schedule.rules])} (hora de {place})."


def priority_plain(rules: MandateRules) -> list[str]:
    """El orden del plan para mostrar: «tu equipo» solo cuenta si el plan tiene colaboradores."""
    return [b for b in rules.priority_order if b != "team" or rules.team]


def rules_plain(rules: MandateRules, beneficiary_names: dict[str, str], tz: str = "America/Lima") -> list[str]:
    out: list[str] = [cuts_plain(rules.cut_schedule, tz)]
    for o in rules.obligations:
        out.append(f"Pago {o.label}: {Money(o.pay_amount_minor, o.pay_currency).display} el día {o.due_day} de cada mes; "
                   "sale en el último corte antes de esa fecha.")
    for s in rules.support:
        name = beneficiary_names.get(s.beneficiary_id, "tu beneficiario")
        out.append(f"Apoyo a {name} ({s.purpose}): {Money(s.pay_amount_minor, s.pay_currency).display} al mes, "
                   "repartido en tus cortes.")
    for tm in rules.team:
        name = beneficiary_names.get(tm.beneficiary_id, "tu colaborador")
        out.append(f"Equipo: a {name} le pago {Money(tm.pay_amount_minor, tm.pay_currency).display} cuando cobras "
                   f"«{tm.project}», antes del apoyo y en minutos por belo.")
    out.append(f"Todo el apoyo junto no pasa de {pct_text(rules.support_cap_income_bps)} de lo que cobras en el mes.")
    out.append(f"Reserva: {Money(rules.buffer_target_minor, 'USD').display} se quedan en tu cuenta.")
    sv = rules.savings
    out.append(f"Ahorro: {pct_text(sv.surplus_bps)} de lo que queda va a «{sv.goal_name}» "
               f"(meta {Money(sv.goal_target_minor, 'USD').display}) en dólares digitales; "
               "el rendimiento es variable y puede bajar.")
    out.append(f"Todo envío a terceros mayor a {Money(rules.approval_threshold_minor, 'USD').display} necesita tu OK; "
               f"ninguno pasa de {Money(rules.per_move_cap_minor, 'USD').display}.")
    out.append(f"Tienes {rules.approval_window_minutes} min para dar tu OK; si no respondes, no se envía.")
    out.append("Orden de prioridad: " + ", ".join(_BUCKET_ES[b].removeprefix("tus ").removeprefix("tu ")
                                                  for b in priority_plain(rules)) + ".")
    return out
