"""Pipeline: el corte (functional.md §2). Único módulo que crea intenciones; ejecuta siempre vía `guardian`.

`run_cut` reparte lo cobrado y no repartido hasta la hora del corte en el orden del plan firmado. Mismo motor para el
calendario del plan (`schedule`) y para «Simular corte en N» (`demo`). Un fallo antes de registrar el corte deja
`outcome='error'` con el tipo de la excepción y los cobros siguen sin repartir; nunca un `except` mudo.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from apoyo.agent import choose_option
from apoyo.assistant import CURRENCY, accept_text_for, text_matches
from apoyo.config import Settings
from apoyo.cuts import next_cut_at, obligations_due_at, team_due_at
from apoyo.belo import ProposalStore
from apoyo.domain import (
    MandateRules,
    Money,
    business_month,
    capabilities_of,
    debit_for_pay,
    iso,
    month_bounds_utc,
    parse_iso,
    proposal_mode,
)
from apoyo.domain.orders import ORDER_DEDUPE_WINDOW, ORDER_MARK, OrderPlacement, OrderRequest, SwapRequest
from apoyo.domain.ports import Notifier, NullNotifier, TransferDesk, TransferRefused
from apoyo.domain.types import COUNTING_STATUSES, Choice, FxRate, PlanMenu, PlannedMove, PolicyInvariantError, PlanOption, UnfundedLine
from apoyo.guardian import Guardian
from apoyo.ledger import Ledger, new_id
from apoyo.observer import Observer
from apoyo.planner import build_menu
from apoyo.prices import PriceFeed

log = logging.getLogger("apoyo.pipeline")

MANUAL_CUTS_PER_DAY = 3                      # «Repartir ahora»: tope por espacio y por día local
MANUAL_MIN_GAP = timedelta(seconds=60)       # y un respiro entre uno y el siguiente
DEMO_CUT_NOT_FOR_REAL = "DEMO_CUT_NOT_FOR_REAL"  # corte de prueba en un espacio real con el asistente activo: no reparte
ACCEPT_STALE = "ACCEPT_STALE"                # el total aceptado por escrito quedó por debajo de lo que el corte repartiría


class ManualCutRefused(Exception):
    """Una guarda de «Repartir ahora» lo frenó antes de registrar nada. `code` es el código del contrato."""

    def __init__(self, code: str, message: str, status: int = 409, details: list[dict] | None = None) -> None:
        super().__init__(message)
        self.code, self.message, self.status, self.details = code, message, status, details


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
    buffer_required: Money
    unfunded: tuple[UnfundedLine, ...] = ()      # apoyos que quedaron en 0: se muestran, nunca se ejecutan
    alternatives: tuple[PlanOption, ...] = ()    # con faltante, las tres formas de repartir (para decirle a la persona qué pasaría con cada una)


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
             "trim_reason": o.trim_reason, "support_wanted": o.support_wanted.to_dict(),
             "buffer_reserved": o.buffer_reserved.to_dict()} for o in menu.options]


class Pipeline:
    def __init__(self, ledger: Ledger, observer: Observer, guardian: Guardian, prices: PriceFeed,
                 settings: Settings, clock: Callable[[], datetime], notifier: Notifier | None = None,
                 proposals: ProposalStore | None = None, transfers: TransferDesk | None = None,
                 assistant=None) -> None:
        self.ledger = ledger
        self._proposals = proposals
        self.transfers = transfers
        self.observer = observer
        self.guardian = guardian
        self.prices = prices
        self.settings = settings
        self._clock = clock
        self.notifier: Notifier = notifier or NullNotifier()
        self.assistant = assistant                # «Asistente activo» (apoyo.assistant); None = el corte real solo propone
        self._manual_inflight: set[str] = set()      # espacios con un «Repartir ahora» en marcha (un solo proceso)

    # ------------------------------------------------------------------ el corte
    async def run_cut(self, space_id: str, scheduled_for: datetime, trigger: Literal["schedule", "demo"],
                      demo_request_id: str | None = None, max_transfer_minor: int | None = None) -> CutReport:
        async with self.guardian.locks.get(space_id):
            existing = self.ledger.cut_run_at(space_id, scheduled_for)
            if existing is not None:
                return self._report_of(existing)                    # paso 0: un corte por instante
            report = await self._run_locked(space_id, scheduled_for, trigger, demo_request_id, max_transfer_minor)
        await self._notify(space_id, report.cut_run_id)             # paso 10, ya fuera del lock
        return report

    async def _run_locked(self, space_id: str, scheduled_for: datetime, trigger: str,
                          demo_request_id: str | None, max_transfer_minor: int | None = None) -> CutReport:
        started = self._clock()
        month = business_month(scheduled_for, self.ledger.space(space_id)["timezone"])
        try:
            return await self._cut(space_id, scheduled_for, trigger, demo_request_id, started, month, max_transfer_minor)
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
                   started: datetime, month: str, max_transfer_minor: int | None = None) -> CutReport:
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
        if trigger == "demo" and max_transfer_minor is None and self._real_space(space_id) and self._assisted(space_id):
            # con belo real y el asistente activo, un corte manual solo sale por «Repartir ahora» con su total aceptado:
            # una solicitud de corte de prueba (p. ej. guardada antes de vincular belo) se cierra sin repartir nada
            cut_id = L.insert_cut_run(
                space_id=space_id, scheduled_for=scheduled_for, trigger=trigger, demo_request_id=demo_request_id,
                mandate_version_id=mandate_id, outcome="error", base_minor=0, business_month=month,
                error_code=DEMO_CUT_NOT_FOR_REAL, started_at=started, recorded_at=self._clock())
            return CutReport(cut_id, "error", DEMO_CUT_NOT_FOR_REAL)
        _, menu, choice = await self._plan(space_id, scheduled_for, mandate_row, incomes)   # 5. planificar
        chosen = next(o for o in menu.options if o.option_key == choice.option_key)
        if max_transfer_minor is not None and self.transfer_total(space_id, chosen.moves) > max_transfer_minor:
            # el total que la persona aceptó por escrito ya no es lo que este corte repartiría (entró otro cobro mientras
            # confirmaba): no se registra ningún reparto ni se ejecuta nada; el instante queda cerrado con este código
            cut_id = L.insert_cut_run(
                space_id=space_id, scheduled_for=scheduled_for, trigger=trigger, demo_request_id=demo_request_id,
                mandate_version_id=mandate_id, outcome="error", base_minor=0, business_month=month,
                error_code=ACCEPT_STALE, started_at=started, recorded_at=self._clock())
            return CutReport(cut_id, "error", ACCEPT_STALE)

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
                buffer_reserved=chosen.buffer_reserved.amount_minor, options=menu_to_options(menu), chosen_key=choice.option_key,
                chosen_by=choice.chosen_by, reason_code=choice.reason_code, trim_reason=choice.trim_reason,
                llm_outcome=choice.llm_outcome, llm_error_type=choice.llm_error_type, now=now)
            intent_ids = [self._insert_intent(space_id, plan_id, mandate_id, month, move, now) for move in chosen.moves]

        report = CutReport(cut_id, "planned", None, plan_id, intent_ids)
        if self._cut_proposes(space_id):                                                # sin `transfer` o belo real sin asistente
            self._record_proposals(space_id, cut_id, intent_ids, month)                 # modo propuesta: nada se ejecuta
            return report
        if self._assisted(space_id):                                                    # belo real + «Asistente activo»
            await self._settle_assisted(space_id, cut_id, intent_ids, month)
            return report
        await self._settle(space_id, intent_ids)                                        # 7-9
        return report

    def _real_space(self, space_id: str) -> bool:
        return self.observer.real is not None and self.observer.real.active(space_id)

    def _assisted(self, space_id: str) -> bool:
        """Con datos reales de belo el corte EJECUTA solo si la persona encendió «Asistente activo» Y las transferencias
        están habilitadas para el espacio (bandera, vínculo de escritura vigente y permiso). Falta cualquiera: propone."""
        return (self._real_space(space_id) and self.assistant is not None and self.assistant.is_active(space_id)
                and self.transfers is not None and self.transfers.routes(space_id))

    def assisted(self, space_id: str) -> bool:
        """Público para la API: ¿este espacio ejecuta sus cortes (asistente activo + transferencias habilitadas)?"""
        return self._assisted(space_id)

    def _cut_proposes(self, space_id: str) -> bool:
        """El corte propone sin `transfer` y, con datos reales de belo, mientras no esté `_assisted`: la transferencia real
        solo sale de una orden puntual aprobada o de un corte con «Asistente activo»."""
        return (proposal_mode(capabilities_of(self.observer.reader, space_id))
                or (self._real_space(space_id) and not self._assisted(space_id)))

    async def _settle_assisted(self, space_id: str, cut_id: str, intent_ids: list[str], month: str) -> None:
        """El corte real con «Asistente activo»: cada movimiento pide su cotización a belo (`transfers.prepare`, que aplica las
        reglas duras: destino belo, USD, topes, kill switch). Lo cotizado se liga a su intención y pasa por el mismo
        guardián que cualquier corte (`_settle`: lo `auto` sale, lo que supere el tope de OK espera la decisión de la
        persona). Lo que belo no puede cotizar o la regla dura rechaza NO se ejecuta: queda como propuesta."""
        L, transfers = self.ledger, self.transfers
        executable: list[str] = []
        proposals: list[str] = []
        for iid in intent_ids:
            row = L.intent(iid)
            dest = L.destination(row["destination_id"]) if row["destination_id"] else None
            if transfers is None or dest is None or row["kind"] == "savings_conversion":
                proposals.append(iid)
                continue
            try:
                got = await transfers.prepare(space_id, kind=dest["kind"], address=dest["address_normalized"],
                                              amount_minor=row["pay_amount_minor"], currency=row["pay_currency"])
            except Exception as exc:     # una cotización que falla jamás ejecuta: queda como propuesta
                log.exception("cut_prepare_error intent=%s type=%s", iid, type(exc).__name__)
                proposals.append(iid)
                continue
            if isinstance(got, TransferRefused):
                proposals.append(iid)
                continue
            transfers.link(got.order_ref, iid, row["idempotency_key"])
            executable.append(iid)
        if proposals:
            self._record_proposals(space_id, cut_id, proposals, month)
        await self._settle(space_id, executable)

    def _record_proposals(self, space_id: str, cut_id: str, intent_ids: list[str], month: str) -> None:
        """Una billetera sin `transfer` (el vínculo de belo es de solo lectura) no ejecuta: el reparto queda como
        propuestas y no pasa por la evaluación ni por el ejecutor. Una propuesta vale hasta que termina el mes de
        negocio del corte."""
        store = self._proposals or (self.observer.real.proposals if self.observer.real is not None else None)
        if store is None:
            log.error("proposal_store_missing space=%s", space_id)      # sin dónde guardarlas, nada las ejecuta: quedan en cola
            return
        valid_until = parse_iso(month_bounds_utc(month, self.ledger.space(space_id)["timezone"])[1])
        try:
            store.add_cut(space_id, cut_id, [(i, valid_until) for i in intent_ids], self._clock())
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

    # ------------------------------------------------------------------ «Repartir ahora»
    async def run_now(self, space_id: str, session_id: str, accept_text: str | None = None) -> CutReport:
        """«Repartir ahora»: el MISMO corte de siempre (`run_cut`: guardián, topes, aprobaciones, órdenes belo) pero a
        pedido de la persona y con el instante de ahora. Solo una cuenta `owner` con plan firmado.

        Cada guarda es fail-closed y se evalúa antes de registrar nada: si alguna falla, `ManualCutRefused` y no queda
        ningún corte. El candado `_manual_inflight` se toma sin ningún `await` entre mirar y tomar: dos clics a la vez
        son un solo corte (el segundo recibe `CUT_IN_PROGRESS`)."""
        if space_id in self._manual_inflight:
            raise ManualCutRefused("CUT_IN_PROGRESS", "Ya hay un reparto en curso. Espera a que termine.")
        self._manual_inflight.add(space_id)
        try:
            return await self._run_now(space_id, session_id, accept_text)
        finally:
            self._manual_inflight.discard(space_id)

    async def _run_now(self, space_id: str, session_id: str, accept_text: str | None) -> CutReport:
        L = self.ledger
        space = L.space(space_id)
        if space["kind"] != "owner":
            raise ManualCutRefused("NOT_OWNER", "Repartir ahora es solo para tu cuenta real.", 403)
        if L.latest_mandate(space_id) is None:
            raise ManualCutRefused("NO_MANDATE", "Primero firma tu plan: el reparto se hace con él.")
        if Path(self.settings.kill_switch_file).exists():
            raise ManualCutRefused("KILL_SWITCH", "El operador detuvo todos los movimientos. No reparto ahora.")
        if L.is_paused(space_id):
            raise ManualCutRefused("AGENT_PAUSED", "Tu agente está en pausa. Reanúdalo para repartir.")
        if self.guardian.locks.get(space_id).locked():                       # un corte o una operación del espacio en curso
            raise ManualCutRefused("CUT_IN_PROGRESS", "Hay un reparto u operación en curso. Intenta en un momento.")
        now = self._clock()
        if any(status == "unknown" for status in L.intent_statuses(now, space_id=space_id).values()):
            raise ManualCutRefused("UNKNOWN_OUTCOME", "Hay un pago cuyo resultado no está confirmado. "
                                   "Revísalo antes de repartir otra vez.")
        tz = ZoneInfo(space["timezone"])
        day_start = now.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
        today = L.manual_cuts_between(space_id, day_start, day_start + timedelta(days=1))
        if len(today) >= MANUAL_CUTS_PER_DAY:
            raise ManualCutRefused("DAILY_LIMIT", f"Ya repartiste {MANUAL_CUTS_PER_DAY} veces hoy. Mañana podrás de nuevo.", 429)
        if today and now - parse_iso(today[-1]["scheduled_for"]) < MANUAL_MIN_GAP:
            raise ManualCutRefused("CUT_TOO_SOON", "Acabas de repartir. Espera un minuto antes de repartir otra vez.", 429)
        try:
            await self.observer.sync(space_id, fresh=True)
        except Exception as exc:
            log.exception("run_now_sync_failed space=%s type=%s", space_id, type(exc).__name__)
            raise ManualCutRefused("OBSERVE_FAILED", "No pude leer tus cobros ahora. Intenta de nuevo.", 503) from None
        if not L.unplanned_incomes(space_id, until=now):
            return CutReport(None, "no_income")                              # nada que repartir: no se registra ningún corte
        at = parse_iso(iso(now))                                             # el instante exacto que queda guardado
        accepted: int | None = None
        if self._assisted(space_id):                                         # dinero real: sin la aceptación escrita no sale nada
            accepted = await self._require_acceptance(space_id, session_id, accept_text, at, now)
        request_id = L.add_demo_cut_request(space_id=space_id, scheduled_for=at, session_id=session_id, now=now)
        report = await self.run_cut(space_id, at, "demo", request_id, accepted)     # el corte no reparte más de lo aceptado
        if report.error_code == ACCEPT_STALE:
            raise ManualCutRefused(ACCEPT_STALE, "El total cambió mientras confirmabas. Nada se movió: vuelve a abrir "
                                   "«Repartir ahora» y acepta el nuevo total.", 409)
        return report

    async def _require_acceptance(self, space_id: str, session_id: str, accept_text: str | None, at: datetime,
                                  now: datetime) -> int:
        """Con «Asistente activo» el reparto mueve dinero de verdad: la persona debe haber escrito «Acepto transferir XXX
        USDT a otras cuentas» con el total que este corte repartiría (el mismo que muestra la vista previa)."""
        preview = await self.preview(space_id, at)
        total = self.transfer_total(space_id, preview.moves) if preview is not None else 0
        if not text_matches(accept_text, total):
            raise ManualCutRefused(
                "ACCEPT_REQUIRED", "Para repartir con el asistente activo escribe el texto de aceptación tal cual.", 422,
                [{"path": "accept_text", "code": "ACCEPT_MISMATCH", "expected": accept_text_for(total),
                  "total": {"amount_minor": total, "currency": CURRENCY}}])
        self.assistant.record_run_now(space_id, accept_text or "", total, session_id, now)
        return total

    def moves_out(self, space_id: str, kind: str, pay_currency: str, destination_id: str | None) -> bool:
        """¿Este movimiento SALE por una transferencia de belo a otra cuenta? Solo si es en USD hacia un tag de belo: es lo
        único que `transfers.prepare` cotiza. Lo demás (soles, pesos, bancos, servicios, el ahorro a la meta propia) queda
        como propuesta y no cuenta en el total que la persona acepta por escrito."""
        if kind == "savings_conversion" or pay_currency != "USD":
            return False
        dest = self.ledger.current_destination(destination_id)
        return dest is not None and dest["kind"] == "belo_tag"

    def transfer_total(self, space_id: str, moves) -> int:
        """Lo que un corte transfiere de verdad a otras cuentas (USD, unidades mínimas), sin lo que queda como propuesta."""
        return sum(m.debit.amount_minor for m in moves
                   if self.moves_out(space_id, m.kind, m.pay.currency, m.destination_id))

    async def plan_month_total(self, space_id: str) -> int | None:
        """Lo que el plan firmado transfiere de verdad a otras cuentas en un mes completo (USD, unidades mínimas): pagos
        propios, apoyo y equipo que salen por `moves_out`. None sin plan, o si falta una cotización para saberlo."""
        mandate_row = self.ledger.latest_mandate(space_id)
        if mandate_row is None:
            return None
        rules = MandateRules.from_json(mandate_row["rules_json"])
        fx = await self._fx_table(rules)
        total = 0
        for pay_amount, currency, dest_id in ([(o.pay_amount_minor, o.pay_currency, o.destination_id) for o in rules.obligations]
                                              + [(s.pay_amount_minor, s.pay_currency, s.destination_id) for s in rules.support]
                                              + [(t.pay_amount_minor, t.pay_currency, t.destination_id) for t in rules.team]):
            if self.moves_out(space_id, "own_payment", currency, dest_id):      # solo USD: el débito es el mismo monto
                total += pay_amount
        return total

    def month_settled_by_manual_cut(self, space_id: str, now: datetime) -> bool:
        """¿Un «Repartir ahora» de este mes dejó el mes sin nada pendiente? Solo entonces el próximo corte que se muestra
        pasa al mes siguiente. Pendiente = el plan de ese corte recortó apoyo, alguna de sus intenciones no cuenta
        (rechazada, caducada, fallida), un pago propio del mes no está cubierto o un apoyo no tiene nada comprometido."""
        L = self.ledger
        mandate_row = L.latest_mandate(space_id)
        if mandate_row is None:
            return False
        tz = L.space(space_id)["timezone"]
        month = business_month(now, tz)
        cut = L.last_manual_planned_cut(space_id, month)
        plan = L.plan_for_cut(cut["id"]) if cut else None
        if plan is None:
            return False
        chosen = next((o for o in json.loads(plan["options_json"]) if o["option_key"] == plan["chosen_option_key"]), None)
        if chosen is None or chosen["shortfall"]["amount_minor"] > 0:
            return False
        statuses = L.intent_statuses(now, space_id=space_id)
        if any(statuses.get(i) not in COUNTING_STATUSES for i in L.plan_intent_ids(plan["id"])):
            return False
        rules = MandateRules.from_json(mandate_row["rules_json"])
        covered = L.covered_obligations(space_id, now)
        if any((o.key, month) not in covered for o in rules.obligations):
            return False
        committed = L.planner_state(space_id, month, now, balance=None, income_month=0, unplanned_income_total=0,
                                    mandate=rules).support_committed_by_beneficiary
        return all(committed.get(s.beneficiary_id, 0) > 0 for s in rules.support)

    def next_cut(self, space_id: str, now: datetime) -> tuple[datetime, Literal["schedule", "demo"]] | None:
        """El próximo corte: el menor entre el calendario del plan y la solicitud de demo vigente. None sin mandato.
        Si un «Repartir ahora» ya dejó el mes sin nada pendiente (`month_settled_by_manual_cut`), el del calendario es el
        primero del mes siguiente; con algo pendiente se mantiene el calendario."""
        mandate_row = self.ledger.latest_mandate(space_id)
        if mandate_row is None:
            return None
        rules = MandateRules.from_json(mandate_row["rules_json"])
        tz = self.ledger.space(space_id)["timezone"]
        after = now
        if self.month_settled_by_manual_cut(space_id, now):
            after = parse_iso(month_bounds_utc(business_month(now, tz), tz)[1]) - timedelta(seconds=1)
        at, trigger = next_cut_at(rules.cut_schedule, tz, after), "schedule"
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
        return CutPreview(chosen.option_key, chosen.moves, chosen.buffer_reserved,
                          choice.reason_code == "SUPPORT_TRIMMED", Money(menu.buffer_required, "USD"), chosen.unfunded,
                          menu.options if len(menu.options) > 1 else ())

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
        return rules, menu, choose_option(menu, rules.shortfall_mode)

    # ------------------------------------------------------------------ pedidos por chat o voz
    def _pending_twin(self, space_id: str, destination_id: str, req: OrderRequest, now: datetime):
        """Una orden igual (mismo destino, monto y moneda) que sigue esperando OK y es de hace menos de 10 minutos: repetir
        el mensaje (o dos pestañas a la vez) no arma el mismo pago dos veces."""
        since = iso(now - ORDER_DEDUPE_WINDOW)
        for row in self.ledger.intents_with_status(space_id, now):
            if (row["status"] == "pending_approval" and row["destination_id"] == destination_id
                    and row["pay_amount_minor"] == req.pay_amount_minor and row["pay_currency"] == req.pay_currency
                    and row["created_at"] >= since and self.ledger.is_order_intent(row)):
                return row
        return None
    async def place_order(self, space_id: str, req: OrderRequest) -> OrderPlacement:
        """Un pedido puntual de la persona («Paga 200 dólares a mi cuenta del BCP») ya resuelto a un destino registrado.

        Nace como cualquier intención: bajo un corte propio y un plan de una sola intención que lleva la marca
        `ORDER_MARK` (así no cuenta como corte del plan). Pasa por el mismo guardián que el corte, más una regla: todo
        pedido espera el OK de la persona aunque esté bajo el umbral. Con datos reales de belo queda como propuesta."""
        L = self.ledger
        mandate_row = L.latest_mandate(space_id)
        if mandate_row is None:
            return OrderPlacement("no_mandate")
        dest = L.current_destination(req.destination_id)
        if dest is None or dest["space_id"] != space_id or dest["kind"] == "own_goal":
            return OrderPlacement("invalid")
        fx: FxRate | None = None
        debit = req.pay_amount_minor
        if req.pay_currency != "USD":
            res = await self.prices.usd_rate(req.pay_currency, self._clock())
            if res.status != "ok" or not res.rate or not res.source:
                return OrderPlacement("no_rate")
            fx = FxRate(res.rate, res.source, res.pair_code, res.quote_id, res.fetched_at)
            debit = debit_for_pay(req.pay_amount_minor, req.pay_currency, res.rate)
        propose = proposal_mode(capabilities_of(self.observer.reader, space_id))     # sin `transfer`: solo propone
        prepared = None
        note: TransferRefused | None = None
        if not propose and self._real_space(space_id):
            # belo real con `transfer`: antes de armar nada se pide la cotización y se aplican las reglas duras
            if self.transfers is None:
                propose = True
            else:
                got = await self.transfers.prepare(space_id, kind=dest["kind"], address=dest["address_normalized"],
                                                   amount_minor=req.pay_amount_minor, currency=req.pay_currency)
                if isinstance(got, TransferRefused) and got.kind == "propose":
                    propose, note = True, got
                elif isinstance(got, TransferRefused):
                    return OrderPlacement("refused" if got.kind == "refuse" else "quote_unavailable", None, None,
                                          got.code, got.text)
                else:
                    prepared = got
        return await self._settle_order(space_id, mandate_row, dest, req, fx, debit, propose, prepared, note)

    async def _settle_order(self, space_id: str, mandate_row, dest, req: OrderRequest, fx: FxRate | None, debit: int,
                            propose: bool, prepared, note: TransferRefused | None) -> OrderPlacement:
        """Lo que sigue a la cotización (si la hay): registrar el pedido bajo el candado del espacio, evaluarlo con el guardián y
        decir qué quedó. Lo comparten las órdenes de pago y los cambios de moneda."""
        L = self.ledger
        async with self.guardian.locks.get(space_id):
            now = self._clock()
            twin = self._pending_twin(space_id, dest["id"], req, now)
            if twin is not None:
                approval = L.approval_for_intent(twin["id"])
                return OrderPlacement("duplicate", twin["id"], approval["id"] if approval else None)
            month = business_month(now, L.space(space_id)["timezone"])
            with L.tx():
                at = now
                # un instante libre por corte (el registro guarda milisegundos): dos pedidos juntos no chocan, y nunca el
                # :00.000 de un corte programado ni el de una solicitud de demo
                while at.microsecond < 1000 or L.instant_taken(space_id, at):
                    at += timedelta(milliseconds=1)
                cut_id = L.insert_cut_run(
                    space_id=space_id, scheduled_for=at, trigger="schedule", demo_request_id=None,
                    mandate_version_id=mandate_row["id"], outcome="planned", base_minor=0, business_month=month,
                    error_code=None, started_at=now, recorded_at=now)
                plan_id = L.insert_plan(
                    space_id=space_id, cut_run_id=cut_id, mandate_version_id=mandate_row["id"], base_minor=max(debit, 1),
                    buffer_reserved=0, options=[], chosen_key="as_mandated", chosen_by="single_option",
                    reason_code="AS_MANDATED", trim_reason=None, llm_outcome=ORDER_MARK, llm_error_type=None, now=now)
                own = dest["beneficiary_id"] is None
                intent_id = L.insert_intent(
                    space_id=space_id, plan_id=plan_id, mandate_version_id=mandate_row["id"],
                    kind="own_payment" if own else "support_transfer",
                    obligation_key=f"order-{new_id()[:8]}" if own else None, obligation_month=month if own else None,
                    beneficiary_id=dest["beneficiary_id"], destination_id=dest["id"], amount_minor=debit,
                    currency="USD", pay_amount_minor=req.pay_amount_minor, pay_currency=req.pay_currency,
                    fx_rate=None if fx is None else str(fx.rate), fx_source=None if fx is None else fx.source,
                    fx_quote_id=None if fx is None else fx.quote_id, purpose=req.purpose, business_month=month,
                    idempotency_key=f"{plan_id}:order", created_at=iso(now))
            if prepared is not None and self.transfers is not None:
                self.transfers.link(prepared.order_ref, intent_id, f"{plan_id}:order")
            if propose:
                self._record_proposals(space_id, cut_id, [intent_id], month)
            verdict = await self.guardian.evaluate_initial(intent_id, propose_only=propose)
        if verdict.outcome == "blocked":
            return OrderPlacement("blocked", intent_id, None, verdict.primary_code)
        if propose:
            return OrderPlacement("proposed", intent_id, None, note.code if note else None, note.text if note else None)
        if verdict.outcome != "needs_approval":
            raise PolicyInvariantError("un pedido de la persona salió sin pedir su OK")      # nada lo ejecuta
        return OrderPlacement("needs_approval", intent_id, L.approval_for_intent(intent_id)["id"])

    async def place_swap(self, space_id: str, req: SwapRequest) -> OrderPlacement:
        """«Pasa 1 USDT a soles» (o la vuelta): un cambio de moneda por belo. Mismo camino que un pago: belo cotiza antes de armar
        nada, el guardián lo evalúa, todo pedido espera el OK de la persona y belo pide su aprobación en la app. La intención nace
        como un pago propio (`own_payment`) hacia la meta propia del espacio, por su valor en USDT: no es un ahorro del corte
        (`savings_conversion`), así que ni el corte ni la bolsa ni los movimientos a alcancías la ven como suya."""
        L = self.ledger
        mandate_row = L.latest_mandate(space_id)
        if mandate_row is None:
            return OrderPlacement("no_mandate")
        goal = L.own_goal_destination(space_id)
        if goal is None:
            return OrderPlacement("invalid")
        if self.transfers is None or not self._real_space(space_id) or not self.transfers.can_swap(space_id):
            return OrderPlacement("swap_off")
        got = await self.transfers.prepare_swap(space_id, amount=req.amount, currency=req.currency)
        if isinstance(got, TransferRefused):
            outcome = {"refuse": "refused", "unavailable": "quote_unavailable"}.get(got.kind, "swap_off")
            return OrderPlacement(outcome, None, None, got.code, got.text)
        usdt_req = OrderRequest(goal["id"], got.amount_minor, "USD", "cambio de moneda")
        return await self._settle_order(space_id, mandate_row, goal, usdt_req, None, got.amount_minor, False, got, None)
