"""Pipeline: el corte (functional.md §2). Único módulo que crea intenciones; ejecuta siempre vía `guardian`.

`run_cut` reparte lo cobrado y no repartido hasta la hora del corte en el orden del plan firmado. Mismo motor para el
calendario del plan (`schedule`) y para «Simular corte en N» (`demo`). Un fallo antes de registrar el corte deja
`outcome='error'` con el tipo de la excepción y los cobros siguen sin repartir; nunca un `except` mudo.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

from apoyo.agent import choose_option
from apoyo.config import Settings
from apoyo.cuts import next_cut_at, obligations_due_at, team_due_at
from apoyo.domain import MandateRules, Money, business_month, iso, month_bounds_utc, parse_iso
from apoyo.domain.ports import Notifier, NullNotifier
from apoyo.domain.types import Choice, FxRate, PlanMenu, PlannedMove
from apoyo.guardian import Guardian
from apoyo.ledger import Ledger
from apoyo.observer import Observer
from apoyo.planner import build_menu
from apoyo.prices import PriceFeed

log = logging.getLogger("apoyo.pipeline")


@dataclass
class CutReport:
    cut_run_id: str | None
    outcome: str
    error_code: str | None = None
    plan_id: str | None = None
    intent_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class CutPreview:
    """Lo que haría el corte si corriera ahora (no escribe)."""

    option_key: str
    moves: tuple[PlannedMove, ...]
    buffer_reserved: Money
    trimmed: bool


def _fx_dict(fx: FxRate | None) -> dict | None:
    if fx is None:
        return None
    return {"rate": str(fx.rate), "pair_code": fx.pair_code, "source": fx.source,
            "fetched_at": iso(fx.fetched_at) if fx.fetched_at else None}


def move_to_dict(m: PlannedMove) -> dict:
    return {"move_key": m.move_key, "kind": m.kind, "label": m.label, "pay": m.pay.to_dict(), "debit": m.debit.to_dict(),
            "fx": _fx_dict(m.fx), "beneficiary_id": m.beneficiary_id, "destination_id": m.destination_id,
            "purpose": m.purpose, "team": m.team}


def menu_to_options(menu: PlanMenu) -> list[dict]:
    return [{"option_key": o.option_key, "is_safe_default": o.is_safe_default,
             "moves": [move_to_dict(m) for m in o.moves], "shortfall": o.shortfall.to_dict(),
             "trim_reason": o.trim_reason, "support_wanted": o.support_wanted.to_dict()} for o in menu.options]


class Pipeline:
    def __init__(self, ledger: Ledger, observer: Observer, guardian: Guardian, prices: PriceFeed,
                 settings: Settings, clock: Callable[[], datetime], notifier: Notifier | None = None) -> None:
        self.ledger = ledger
        self.observer = observer
        self.guardian = guardian
        self.prices = prices
        self.settings = settings
        self._clock = clock
        self.notifier: Notifier = notifier or NullNotifier()

    # ------------------------------------------------------------------ el corte
    async def run_cut(self, space_id: str, scheduled_for: datetime, trigger: Literal["schedule", "demo"],
                      demo_request_id: str | None = None) -> CutReport:
        async with self.guardian.locks.get(space_id):
            existing = self.ledger.cut_run_at(space_id, scheduled_for)
            if existing is not None:
                return self._report_of(existing)                    # paso 0: un corte por instante
            report = await self._run_locked(space_id, scheduled_for, trigger, demo_request_id)
        await self._notify(space_id, report.cut_run_id)             # paso 10, ya fuera del lock
        return report

    async def _run_locked(self, space_id: str, scheduled_for: datetime, trigger: str,
                          demo_request_id: str | None) -> CutReport:
        started = self._clock()
        month = business_month(scheduled_for, self.ledger.space(space_id)["timezone"])
        try:
            return await self._cut(space_id, scheduled_for, trigger, demo_request_id, started, month)
        except Exception as exc:
            log.exception("cut_error space=%s type=%s", space_id, type(exc).__name__)
            mandate = self.ledger.latest_mandate(space_id)
            cut_id = self.ledger.insert_cut_run(
                space_id=space_id, scheduled_for=scheduled_for, trigger=trigger, demo_request_id=demo_request_id,
                mandate_version_id=mandate["id"] if mandate else None, outcome="error", base_minor=0,
                business_month=month, error_code=type(exc).__name__, started_at=started, recorded_at=self._clock())
            return CutReport(cut_id, "error", type(exc).__name__)

    def _record_empty(self, outcome: str, space_id: str, scheduled_for: datetime, trigger: str,
                      demo_request_id: str | None, mandate_id: str | None, started: datetime, month: str) -> CutReport:
        cut_id = self.ledger.insert_cut_run(
            space_id=space_id, scheduled_for=scheduled_for, trigger=trigger, demo_request_id=demo_request_id,
            mandate_version_id=mandate_id, outcome=outcome, base_minor=0, business_month=month, error_code=None,
            started_at=started, recorded_at=self._clock())
        return CutReport(cut_id, outcome)

    async def _cut(self, space_id: str, scheduled_for: datetime, trigger: str, demo_request_id: str | None,
                   started: datetime, month: str) -> CutReport:
        L = self.ledger
        mandate_row = L.latest_mandate(space_id)
        mandate_id = mandate_row["id"] if mandate_row else None

        def empty(outcome: str) -> CutReport:
            return self._record_empty(outcome, space_id, scheduled_for, trigger, demo_request_id, mandate_id,
                                      started, month)

        if L.is_paused(space_id) or Path(self.settings.kill_switch_file).exists():      # 1. pausa
            return empty("paused")
        await self.observer.sync(space_id, fresh=True)                                  # 2. observar (belo real: sin caché)
        if mandate_row is None:                                                         # 3. mandato
            return empty("no_mandate")
        incomes = L.unplanned_incomes(space_id, until=scheduled_for)                    # 4. base
        if not incomes:
            return empty("no_income")
        base = sum(m["amount_minor"] for m in incomes)
        _, menu, choice = await self._plan(space_id, scheduled_for, mandate_row, incomes)   # 5. planificar
        chosen = next(o for o in menu.options if o.option_key == choice.option_key)

        now = self._clock()
        with L.tx():                                                                    # 6. registrar, en UNA transacción
            cut_id = L.insert_cut_run(
                space_id=space_id, scheduled_for=scheduled_for, trigger=trigger, demo_request_id=demo_request_id,
                mandate_version_id=mandate_id, outcome="planned", base_minor=base, business_month=month,
                error_code=None, started_at=started, recorded_at=now)
            for m in incomes:
                L.insert_cut_income(m["id"], cut_id, space_id)
            plan_id = L.insert_plan(
                space_id=space_id, cut_run_id=cut_id, mandate_version_id=mandate_id, base_minor=base,
                buffer_reserved=menu.buffer_reserved, options=menu_to_options(menu), chosen_key=choice.option_key,
                chosen_by=choice.chosen_by, reason_code=choice.reason_code, trim_reason=choice.trim_reason,
                llm_outcome=choice.llm_outcome, llm_error_type=choice.llm_error_type, now=now)
            intent_ids = [self._insert_intent(space_id, plan_id, mandate_id, month, move, now) for move in chosen.moves]

        report = CutReport(cut_id, "planned", None, plan_id, intent_ids)
        if self.observer.is_real(space_id):
            self._record_proposals(space_id, cut_id, intent_ids, month)                 # modo propuesta: nada se ejecuta
            return report
        await self._settle(space_id, intent_ids)                                        # 7-9
        return report

    def _record_proposals(self, space_id: str, cut_id: str, intent_ids: list[str], month: str) -> None:
        """Con datos reales de belo el vínculo es de solo lectura: el reparto queda como propuestas y no pasa por la
        evaluación ni por el ejecutor. Una propuesta vale hasta que termina el mes de negocio del corte."""
        real = self.observer.real
        assert real is not None
        valid_until = parse_iso(month_bounds_utc(month, self.ledger.space(space_id)["timezone"])[1])
        try:
            real.proposals.add_cut(space_id, cut_id, [(i, valid_until) for i in intent_ids], self._clock())
        except Exception as exc:
            # el corte ya está registrado: las intenciones quedan sin evaluar (nada las ejecuta) y el error se ve en el log
            log.exception("proposal_record_failed space=%s type=%s", space_id, type(exc).__name__)

    def _insert_intent(self, space_id: str, plan_id: str, mandate_id: str, month: str, move: PlannedMove,
                       now: datetime) -> str:
        L = self.ledger
        if move.kind == "savings_conversion":
            goal = L.own_goal_destination(space_id)
            dest_id = goal["id"] if goal else None
        else:
            current = L.current_destination(move.destination_id)       # el vigente: un reemplazo no exige firmar de nuevo
            dest_id = current["id"] if current else None
        fx, pay_usd = move.fx, move.pay.currency == "USD"
        return L.insert_intent(
            space_id=space_id, plan_id=plan_id, mandate_version_id=mandate_id, kind=move.kind,
            obligation_key=move.obligation_key, obligation_month=move.obligation_month,
            beneficiary_id=move.beneficiary_id, destination_id=dest_id, amount_minor=move.debit.amount_minor,
            currency="USD", pay_amount_minor=move.pay.amount_minor, pay_currency=move.pay.currency,
            fx_rate=None if fx is None or pay_usd else str(fx.rate),
            fx_source=None if fx is None or pay_usd else fx.source,
            fx_quote_id=None if fx is None else fx.quote_id, purpose=move.purpose, business_month=month,
            idempotency_key=f"{plan_id}:{move.move_key}", created_at=iso(now))

    async def _settle(self, space_id: str, intent_ids: list[str]) -> None:
        """Pasos 7-9: evaluar cada intención, ejecutar lo `auto` en el orden del plan y barrer lo caducado.

        Cada intención va aislada: la falla de una queda en el log con su tipo y no frena a las demás."""
        outcomes: dict[str, str] = {}
        for iid in intent_ids:
            try:
                outcomes[iid] = (await self.guardian.evaluate_initial(iid)).outcome
            except Exception as exc:
                log.exception("cut_evaluate_error intent=%s type=%s", iid, type(exc).__name__)
        for iid in intent_ids:
            if outcomes.get(iid) != "auto":
                continue
            try:
                await self.guardian.execute_intent(iid)
            except Exception as exc:
                log.exception("cut_execute_error intent=%s type=%s", iid, type(exc).__name__)
        try:
            await self.guardian.sweep_expired(space_id)
        except Exception as exc:
            log.exception("cut_sweep_error type=%s", type(exc).__name__)

    async def _notify(self, space_id: str, cut_run_id: str | None) -> None:
        if cut_run_id is None:
            return
        try:
            await self.notifier.cut_recorded(space_id, cut_run_id)
        except Exception as exc:     # los avisos nunca frenan nada
            log.warning("cut_notify_failed type=%s", type(exc).__name__)

    def _report_of(self, row) -> CutReport:
        plan = self.ledger.plan_for_cut(row["id"])
        return CutReport(row["id"], row["outcome"], row["error_code"], plan["id"] if plan else None,
                         self.ledger.plan_intent_ids(plan["id"]) if plan else [])

    def next_cut(self, space_id: str, now: datetime) -> tuple[datetime, Literal["schedule", "demo"]] | None:
        """El próximo corte: el menor entre el calendario del plan y la solicitud de demo vigente. None sin mandato."""
        mandate_row = self.ledger.latest_mandate(space_id)
        if mandate_row is None:
            return None
        rules = MandateRules.from_json(mandate_row["rules_json"])
        at, trigger = next_cut_at(rules.cut_schedule, self.ledger.space(space_id)["timezone"], now), "schedule"
        request = self.ledger.pending_demo_request(space_id)
        if request is not None and parse_iso(request["scheduled_for"]) <= at:
            at, trigger = parse_iso(request["scheduled_for"]), "demo"
        return at, trigger

    # ------------------------------------------------------------------ vista previa
    async def preview(self, space_id: str, now: datetime) -> CutPreview | None:
        """Pasos 2-5 con `scheduled_for = now`, sin escribir. None si no hay mandato o no hay cobros sin repartir."""
        L = self.ledger
        mandate_row = L.latest_mandate(space_id)
        if mandate_row is None:
            return None
        incomes = L.unplanned_incomes(space_id, until=now)
        if not incomes:
            return None
        _, menu, choice = await self._plan(space_id, now, mandate_row, incomes)
        chosen = next(o for o in menu.options if o.option_key == choice.option_key)
        return CutPreview(chosen.option_key, chosen.moves, Money(menu.buffer_reserved, "USD"),
                          choice.reason_code == "SUPPORT_TRIMMED")

    # ------------------------------------------------------------------ planificación compartida
    async def _fx_table(self, mandate: MandateRules) -> dict[str, FxRate | None]:
        currencies = ({o.pay_currency for o in mandate.obligations} | {s.pay_currency for s in mandate.support}
                      | {t.pay_currency for t in mandate.team})
        currencies.discard("USD")
        table: dict[str, FxRate | None] = {}
        for cur in currencies:
            res = await self.prices.usd_rate(cur, self._clock())
            table[cur] = FxRate(res.rate, res.source, res.pair_code, res.quote_id, res.fetched_at) \
                if res.status == "ok" and res.rate and res.source else None
        return table

    async def _plan(self, space_id: str, scheduled_for: datetime, mandate_row,
                    incomes) -> tuple[MandateRules, PlanMenu, Choice]:
        L, now = self.ledger, self._clock()
        rules = MandateRules.from_json(mandate_row["rules_json"])
        tz = L.space(space_id)["timezone"]
        month = business_month(scheduled_for, tz)
        base = sum(m["amount_minor"] for m in incomes)
        balance = await self.guardian.read_balance(space_id)
        state = L.planner_state(
            space_id, month, now, balance=balance, income_month=L.planned_base_month(space_id, month) + base,
            unplanned_income_total=sum(m["amount_minor"] for m in L.unplanned_incomes(space_id)), mandate=rules)
        first_month = business_month(parse_iso(L.first_mandate(space_id)["signed_at"]), tz)
        due = obligations_due_at(rules, tz, scheduled_for, first_month, L.covered_obligations(space_id, now))
        team = team_due_at(rules, [(m["counterparty"], m["description"]) for m in incomes])
        menu = build_menu(rules, Money(base, "USD"), state, await self._fx_table(rules), due, team)
        return rules, menu, choose_option(menu)
