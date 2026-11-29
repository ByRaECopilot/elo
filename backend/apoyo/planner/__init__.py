"""Planificador puro (functional.md §3): sin E/S, sin reloj, sin float. Ordena los cubos del mandato sobre la base de un corte.

El LLM no ajusta montos: todo ajuste posible ya es una opción precalculada aquí.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from apoyo.domain import MandateRules, Money, ObligationRule, TeamRule, debit_for_pay, floor_bps, pay_for_debit
from apoyo.domain.team import TEAM_PURPOSE
from apoyo.domain.types import FxRate, PlanMenu, PlannedMove, PlannerState, PlanOption, UnfundedLine

FxTable = dict[str, FxRate | None]
DueObligations = list[tuple[ObligationRule, str]]    # (regla, mes 'YYYY-MM' que cubre) que tocan en este corte
_ONE = Decimal(1)
SHORTFALL_MODES = ("support_prorata", "support_by_priority", "support_hold")


def _rate_for(fx: FxTable, currency: str) -> FxRate | None:
    if currency == "USD":
        return FxRate(_ONE, "simulated_fixed")
    return fx.get(currency)


def _debit(pay_minor: int, currency: str, rate: FxRate | None) -> int:
    """Sin cotización el débito es desconocido (0): la política frena con FX_QUOTE_UNAVAILABLE."""
    return 0 if rate is None else debit_for_pay(pay_minor, currency, rate.rate)


def _support_needs(rules: MandateRules, state: PlannerState, fx: FxTable) -> list[tuple]:
    """(regla, tasa, débito pendiente) por beneficiario, en el orden del mandato."""
    needs = []
    for rule in rules.support:
        rate = _rate_for(fx, rule.pay_currency)
        full = _debit(rule.pay_amount_minor, rule.pay_currency, rate)
        committed = state.support_committed_by_beneficiary.get(rule.beneficiary_id, 0)
        if rate is not None and full - committed <= 0:
            continue
        needs.append((rule, rate, full if rate is None else full - committed, committed == 0))
    return needs


def _support_move(rule, rate: FxRate | None, debit: int, whole: bool, required: int | None = None) -> PlannedMove:
    if rate is None:
        pay, deb = rule.pay_amount_minor, 0
    elif whole:
        pay, deb = rule.pay_amount_minor, debit
    else:  # recorte: se paga lo que `debit` compra, hacia abajo; el débito se recalcula hacia arriba
        pay = min(pay_for_debit(debit, rule.pay_currency, rate.rate), rule.pay_amount_minor)
        deb = debit_for_pay(pay, rule.pay_currency, rate.rate)
    return PlannedMove(
        move_key=f"sup:{rule.beneficiary_id}",
        kind="support_transfer",
        label=f"Apoyo ({rule.purpose})",
        pay=Money(pay, rule.pay_currency),
        debit=Money(deb, "USD"),
        fx=rate,
        beneficiary_id=rule.beneficiary_id,
        destination_id=rule.destination_id,
        purpose=rule.purpose,
        required=Money(debit if required is None else required, "USD"),
    )


def _cut(rule, rate: FxRate | None, need: int, allowed: int) -> PlannedMove | None:
    """Sin tasa el movimiento se conserva con débito 0 (la política lo frena y queda a la vista)."""
    if rate is None:
        return _support_move(rule, None, 0, whole=False, required=0)
    if allowed <= 0:
        return None
    move = _support_move(rule, rate, min(need, allowed), whole=False, required=need)
    return move if move.debit.amount_minor > 0 and move.pay.amount_minor > 0 else None   # nunca un movimiento de 0


def _team_move(rule: TeamRule, rate: FxRate | None) -> PlannedMove:
    """El pago a un colaborador es completo (no se recorta): sin cotización el débito es 0 y la política lo frena."""
    return PlannedMove(
        move_key=f"team:{rule.beneficiary_id}:{rule.project.casefold()}", kind="support_transfer",
        label=f"Equipo ({TEAM_PURPOSE})", pay=Money(rule.pay_amount_minor, rule.pay_currency),
        debit=Money(_debit(rule.pay_amount_minor, rule.pay_currency, rate), "USD"), fx=rate,
        beneficiary_id=rule.beneficiary_id, destination_id=rule.destination_id, purpose=TEAM_PURPOSE, team=True,
        required=Money(_debit(rule.pay_amount_minor, rule.pay_currency, rate), "USD"))


def _walk(rules: MandateRules, income: Money, state: PlannerState, fx: FxTable, mode: str,
          due: DueObligations, due_team: Sequence[TeamRule]):
    """Recorre los cubos en el orden del mandato.

    Devuelve (movimientos, faltante_de_apoyo, reserva_apartada, motivo_del_recorte, apoyo_pedido, reserva_pedida, sin_fondos). El motivo se
    decide cuando llega el turno del apoyo: `support_cap` si el tope restante no supera lo que queda, si no
    `not_enough`. `apoyo_pedido` es lo que el mandato pide para el apoyo antes de recortar.
    """
    remaining = income.amount_minor
    cap_left = max(0, floor_bps(state.income_month, rules.support_cap_income_bps) - state.third_party_committed_month)
    moves: list[PlannedMove] = []
    shortfall = 0
    buffer_reserved = 0
    buffer_required = max(0, rules.buffer_target_minor - state.buffer_current)
    trim_reason = None
    support_wanted = 0
    unfunded: list[UnfundedLine] = []

    for bucket in rules.priority_order:
        if bucket == "obligations":
            for ob, month in due:
                rate = _rate_for(fx, ob.pay_currency)
                deb = _debit(ob.pay_amount_minor, ob.pay_currency, rate)
                moves.append(PlannedMove(
                    move_key=f"ob:{ob.key}:{month}", kind="own_payment", label=ob.label,
                    pay=Money(ob.pay_amount_minor, ob.pay_currency), debit=Money(deb, "USD"), fx=rate,
                    beneficiary_id=None, destination_id=ob.destination_id, obligation_key=ob.key,
                    obligation_month=month, required=Money(deb, "USD"),
                ))
                remaining = max(0, remaining - deb)
        elif bucket == "team":
            for team_rule in due_team:
                move = _team_move(team_rule, _rate_for(fx, team_rule.pay_currency))
                moves.append(move)
                remaining = max(0, remaining - move.debit.amount_minor)
        elif bucket == "support":
            needs = _support_needs(rules, state, fx)
            wanted = sum(n[2] for n in needs)
            support_wanted = wanted
            available = min(cap_left, remaining)
            if mode == "as_mandated" or wanted <= available:
                if wanted > available:
                    shortfall = wanted - available
                for rule, rate, need, whole in needs:
                    moves.append(_support_move(rule, rate, need, whole))
                taken = wanted if wanted <= available else available
            else:
                shortfall = wanted - available
                trim_reason = "support_cap" if cap_left <= remaining else "not_enough"
                if mode == "support_prorata":
                    chosen = [_cut(r, rt, n, (n * available) // wanted) for r, rt, n, _ in needs]
                elif mode == "support_by_priority":
                    chosen, left = [], available
                    for r, rt, n, _ in needs:
                        mv = _cut(r, rt, n, left)
                        chosen.append(mv)
                        left -= mv.debit.amount_minor if mv else 0
                else:  # support_hold
                    chosen = [None] * len(needs)
                moves.extend(m for m in chosen if m is not None)
                unfunded = [UnfundedLine(f"sup:{r.beneficiary_id}", f"Apoyo ({r.purpose})", Money(n, "USD"))
                            for (r, _, n, _), m in zip(needs, chosen) if m is None]
                taken = sum(m.debit.amount_minor for m in chosen if m is not None)
            remaining = max(0, remaining - taken)
        elif bucket == "buffer":
            buffer_reserved = min(buffer_required, remaining)
            remaining -= buffer_reserved
        elif bucket == "savings":
            amount = floor_bps(remaining, rules.savings.surplus_bps)
            if amount > 0:
                asset = rules.savings.target_asset
                moves.append(PlannedMove(
                    move_key=f"sav:{rules.savings.goal_name}", kind="savings_conversion",
                    label=f"Ahorro: {rules.savings.goal_name}",
                    pay=Money(pay_for_debit(amount, asset, _ONE), asset), debit=Money(amount, "USD"),
                    fx=FxRate(_ONE, "simulated_fixed"), beneficiary_id=None, destination_id=None,
                    purpose=rules.savings.goal_name, required=Money(amount, "USD"),
                ))
                remaining -= amount
    return moves, shortfall, buffer_reserved, trim_reason, support_wanted, buffer_required, tuple(unfunded)


def build_menu(rules: MandateRules, income: Money, state: PlannerState, fx: FxTable,
               due_obligations: DueObligations, due_team: Sequence[TeamRule] = ()) -> PlanMenu:
    """`income` es la base del corte; `due_obligations` los pagos propios que tocan en él (`cuts.obligations_due_at`) y
    `due_team` los pagos al equipo cuyo proyecto cobró (`cuts.team_due_at`).
    Con faltante de apoyo el menú trae tres recortes y la opción segura es `support_prorata`."""
    if income.currency != "USD":
        raise ValueError("el planificador calcula en USD")
    moves, shortfall, buf, _, wanted, buf_req, _ = _walk(rules, income, state, fx, "as_mandated", due_obligations, due_team)
    if shortfall == 0:
        return PlanMenu((PlanOption("as_mandated", False, tuple(moves), Money(0, "USD"), None, Money(wanted, "USD"),
                                    Money(buf, "USD")),), buf, income, buf_req)
    options = []
    for mode in SHORTFALL_MODES:
        mv, sf, buf, trim, wanted, buf_req, unf = _walk(rules, income, state, fx, mode, due_obligations, due_team)
        options.append(PlanOption(mode, mode == "support_prorata", tuple(mv), Money(sf, "USD"), trim,
                                  Money(wanted, "USD"), Money(buf, "USD"), unf))
    # La reserva es de CADA opción (el recorte deja un resto distinto): la del menú es la de la opción segura. Antes era la de
    # la última (`support_hold`, que no mueve el apoyo y deja todo para la reserva) y proyectaba dinero que ya iba al apoyo.
    safe = next(o for o in options if o.is_safe_default)
    return PlanMenu(tuple(options), safe.buffer_reserved.amount_minor, income, buf_req)
