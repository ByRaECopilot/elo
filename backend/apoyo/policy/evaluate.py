from __future__ import annotations

from datetime import datetime

from apoyo.domain import MandateRules, floor_bps
from apoyo.domain import types as t
from apoyo.domain.texts import RULE_TEXT  # noqa: F401
from apoyo.domain.types import (
    ApprovalView,
    DestinationView,
    IntentView,
    PolicyInvariantError,
    PolicyState,
    Stage,
    Verdict,
)

_RANK = {"auto": 0, "needs_approval": 1, "blocked": 2}


def evaluate(
    intent: IntentView,
    state: PolicyState,
    mandate: MandateRules,
    approval: ApprovalView | None,
    stage: Stage,
    now: datetime,
) -> Verdict:
    """Evalúa TODAS las reglas y devuelve el peor resultado (blocked > needs_approval > auto).

    `primary_code` es el primer código del peor nivel. Los montos comparados son el débito en USD.
    Un `needs_approval` queda satisfecho solo con una aprobación `approved` tomada antes de caducar.
    """
    hits: list[tuple[str, str]] = []  # (código, nivel)

    def hit(code: str, level: str = "blocked") -> None:
        hits.append((code, level))

    debit = intent.amount_minor
    fx_missing = intent.fx_rate is None and intent.pay_currency != "USD"
    third = intent.is_support
    dest = intent.destination

    if state.kill_switch:
        hit(t.KILL)
    if state.paused:
        hit(t.PAUSED)
    if (
        intent.pay_amount_minor <= 0
        or (debit <= 0 and not fx_missing)
        or intent.currency != "USD"
    ):
        hit(t.INVALID_AMOUNT)
    if dest is None or dest.space_id != intent.space_id:
        hit(t.UNREGISTERED_DESTINATION)
    if dest is not None and dest.replaced:
        hit(t.DESTINATION_REPLACED)
    # El apoyo solo sale a una cuenta confirmada: cualquier otro estado, conocido o no, se bloquea (fail-closed).
    if third and dest is not None and dest.verification == "held":
        hit(t.DESTINATION_HELD)
    elif third and dest is not None and dest.verification != "verified":
        hit(t.DESTINATION_NOT_VERIFIED)
    if (
        intent.kind == "own_payment"
        and intent.obligation_key is not None
        and (intent.obligation_key, intent.obligation_month) in state.covered_obligations
    ):
        hit(t.OBLIGATION_ALREADY_COVERED)
    if (third or intent.is_order) and debit > mandate.per_move_cap_minor:
        hit(t.OVER_PER_MOVE_CAP)
    # el tope mensual es del apoyo familiar: lo que se le debe a un colaborador por su trabajo no lo gasta (ni lo recorta);
    # un pedido de la persona sí lo gasta y lo respeta
    if third and not intent.is_team and             state.committed_third_party + debit > floor_bps(state.income_month, mandate.support_cap_income_bps):
        hit(t.OVER_MONTHLY_SUPPORT_CAP)
    if state.balance is None:
        hit(t.BALANCE_UNKNOWN)
    else:
        free = state.balance - state.reserved
        if intent.kind == "own_payment" and debit > free:
            hit(t.INSUFFICIENT_BALANCE)
        if (third or intent.kind == "savings_conversion") and debit > free - state.pending_obligations:
            hit(t.INSUFFICIENT_AFTER_OBLIGATIONS)
    if fx_missing:
        hit(t.FX_QUOTE_UNAVAILABLE)
    if third and debit > mandate.approval_threshold_minor:
        hit(t.NEEDS_APPROVAL_ABOVE_THRESHOLD, "needs_approval")
    if intent.is_order:
        hit(t.NEEDS_APPROVAL_ORDER, "needs_approval")      # un pedido ad hoc pide OK aunque esté bajo el umbral

    approved = (
        stage == "pre_execution"
        and approval is not None
        and approval.decision == "approved"
        and approval.decided_at is not None
        and approval.decided_at <= approval.expires_at
    )
    if approved:
        hits = [(c, lvl) for c, lvl in hits if lvl != "needs_approval"]

    if not hits:
        return Verdict("auto", t.WITHIN_MANDATE, (t.WITHIN_MANDATE,))
    worst = max((lvl for _, lvl in hits), key=_RANK.__getitem__)
    primary = next(c for c, lvl in hits if lvl == worst)
    return Verdict(worst, primary, tuple(c for c, _ in hits))  # type: ignore[arg-type]
