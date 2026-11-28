"""Frases de explicación (functional.md §9): plantillas deterministas sobre campos ya calculados por el código.

El modelo no interviene: lo que se muestra es la plantilla, y los tests comparan texto exacto.
"""

from __future__ import annotations

from pydantic import BaseModel

from apoyo.domain import CutSchedule, MandateRules, MonthEndCut, MonthlyDayCut, Money, WeeklyCut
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


PROPOSAL_NOTE = "Elo propone; todavía no mueve dinero en tu belo."
TEAM_SAVINGS_NOTE = "Por banco te habría costado comisión y días; por belo, minutos."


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
                "El rendimiento es variable y puede bajar: no está garantizado.")
    if t == "own_payment.proposed":
        return f"Propongo pagar {f.amount_local} ({f.amount_usd}) a {f.counterpart}: {f.reason}. {PROPOSAL_NOTE}"
    if t == "support.proposed":
        return (f"Propongo enviar {f.amount_local} ({f.amount_usd}{f.fx_note or ''}) a {f.beneficiary}"
                f"{_opt(' para ', f.purpose)}. {PROPOSAL_NOTE}")
    if t == "savings.proposed":
        return (f"Propongo apartar {f.amount_usd} en dólares digitales en {f.counterpart}"
                f"{_opt(' (', f.goal_progress, ')')}. El rendimiento es variable y puede bajar: no está garantizado. "
                f"{PROPOSAL_NOTE}")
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
