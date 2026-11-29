"""Guardián: veredictos, aprobaciones y recomprobación pre-ejecución. Llama al ejecutor; nunca habla con el LLM.

`execute_intent` es el camino ÚNICO para lo `auto` del ciclo y para lo aprobado por la persona:
saldo leído fuera de la transacción; kill switch, pausa y topes releídos DENTRO de `BEGIN IMMEDIATE`.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

from apoyo.belo import BeloReader
from apoyo.config import Settings
from apoyo.domain import MandateRules, parse_iso
from apoyo.domain.ports import Actor, NullNotifier, Notifier, TelegramActor, WebActor
from apoyo.domain.types import (
    AgentPaused,
    ApprovalAlreadyDecided,
    ApprovalExpired,
    IntentStatusView,
    NotFound,
    TransferAcceptanceRequired,
    Verdict,
)
from apoyo.executor import Executor
from apoyo.ledger import Ledger
from apoyo.observer import Observer
from apoyo.policy import evaluate
from apoyo.prices import PriceFeed

log = logging.getLogger("apoyo.guardian")


def normalize_acceptance(text: str | None) -> str:
    """Para comparar la aceptación escrita: sin mayúsculas ni espacios de más."""
    return " ".join((text or "").split()).casefold()


class SpaceLocks:
    """Un `asyncio.Lock` por espacio: serializa ciclos y decisiones (1 worker; el lock es en proceso)."""

    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}

    def get(self, space_id: str) -> asyncio.Lock:
        return self._locks.setdefault(space_id, asyncio.Lock())


class Guardian:
    def __init__(self, ledger: Ledger, reader: BeloReader, executor: Executor, observer: Observer,
                 prices: PriceFeed, settings: Settings, clock: Callable[[], datetime],
                 notifier: Notifier | None = None) -> None:
        self.notifier: Notifier = notifier or NullNotifier()
        self.ledger = ledger
        self.reader = reader
        self.executor = executor
        self.observer = observer
        self.prices = prices
        self.settings = settings
        self._clock = clock
        self.locks = SpaceLocks()

    # ------------------------------------------------------------------ insumos fuera de la transacción
    async def read_balance(self, space_id: str) -> int | None:
        try:
            balances = await asyncio.wait_for(self.reader.get_balances(space_id), self.settings.balance_timeout_s)
        except Exception as exc:  # saldo ilegible => BALANCE_UNKNOWN, nunca un supuesto
            log.warning("balance_unreadable type=%s", type(exc).__name__)
            return None
        main = [b.amount_minor for b in balances if b.pocket == "main" and b.currency == "USD"]
        return main[0] if main else None

    async def fx_rates(self, mandate: MandateRules) -> dict[str, Decimal]:
        rates: dict[str, Decimal] = {}
        for cur in {o.pay_currency for o in mandate.obligations if o.pay_currency != "USD"}:
            res = await self.prices.usd_rate(cur, self._clock())
            if res.status == "ok" and res.rate:
                rates[cur] = res.rate
        return rates

    def _kill_switch(self) -> bool:
        return Path(self.settings.kill_switch_file).exists()

    def _mandate_for(self, intent_row) -> MandateRules:
        return MandateRules.from_json(self.ledger.mandate_by_id(intent_row["mandate_version_id"])["rules_json"])

    def _view(self, intent_id: str) -> IntentStatusView:
        now = self._clock()
        v = self.ledger.latest_verdict(intent_id)
        return IntentStatusView(intent_id, self.ledger.status_of(intent_id, now),
                                v["outcome"] if v else None, v["primary_code"] if v else None)

    # ------------------------------------------------------------------ evaluación
    async def evaluate_initial(self, intent_id: str, *, propose_only: bool = False) -> Verdict:
        """Veredicto al proponer. Si `needs_approval`, abre la solicitud con caducidad (el resto del plan sigue).

        Con `propose_only` (datos reales de belo: no hay transferencias que ejecutar) se evalúa lo mismo, pero solo
        un `blocked` queda escrito: lo demás sigue como propuesta, sin solicitud de OK que pudiera ejecutarse."""
        L = self.ledger
        row = L.intent(intent_id)
        mandate = self._mandate_for(row)
        balance = await self.read_balance(row["space_id"])
        rates = await self.fx_rates(mandate)
        with L.tx():
            now = self._clock()
            state = L.build_policy_state(space_id=row["space_id"], month=row["business_month"], now=now,
                                         mandate=mandate, rates=rates, balance=balance,
                                         kill_switch=self._kill_switch(), exclude_intent_id=intent_id)
            verdict = evaluate(L.intent_view(intent_id), state, mandate, None, "initial", now)
            if propose_only and verdict.outcome != "blocked":
                return verdict
            vid = L.insert_verdict(intent_id=intent_id, stage="initial", outcome=verdict.outcome,
                                   primary_code=verdict.primary_code, codes=verdict.codes, state=state,
                                   policy_version=self.settings.policy_version, now=now)
            if verdict.outcome == "needs_approval":
                L.insert_approval_request(intent_id, vid, now, now + timedelta(minutes=mandate.approval_window_minutes))
        return verdict

    async def execute_intent(self, intent_id: str, *, approval_id: str | None = None) -> IntentStatusView:
        L = self.ledger
        row = L.intent(intent_id)
        if row is None:
            raise NotFound("intención inexistente")
        mandate = self._mandate_for(row)
        balance = await self.read_balance(row["space_id"])
        rates = await self.fx_rates(mandate)
        start_id: str | None = None
        with L.tx():
            now = self._clock()
            if L.start_for_intent(intent_id) is not None or L.status_of(intent_id, now) != "queued":
                return self._view(intent_id)  # una ejecución por intención; solo lo `queued` avanza
            state = L.build_policy_state(space_id=row["space_id"], month=row["business_month"], now=now,
                                         mandate=mandate, rates=rates, balance=balance,
                                         kill_switch=self._kill_switch(), exclude_intent_id=intent_id)
            approval = L.approval_view(intent_id) if approval_id else None
            verdict = evaluate(L.intent_view(intent_id), state, mandate, approval, "pre_execution", now)
            vid = L.insert_verdict(intent_id=intent_id, stage="pre_execution", outcome=verdict.outcome,
                                   primary_code=verdict.primary_code, codes=verdict.codes, state=state,
                                   policy_version=self.settings.policy_version, now=now)
            if verdict.outcome == "auto":
                start_id = L.insert_start(intent_id=intent_id, verdict_id=vid,
                                          provider=self.executor.provider_for(row["space_id"]),
                                          idempotency_key=row["idempotency_key"], now=now)
        if start_id is not None:
            outcome = await self.executor.run(start_id, intent_id)
            if outcome == "succeeded":
                # el observador ve la salida del proveedor antes de evaluar la siguiente intención
                await self.observer.sync(row["space_id"])
        return self._view(intent_id)

    # ------------------------------------------------------------------ aprobaciones
    async def sweep_expired(self, space_id: str) -> int:
        """Escribe `expired` para lo vencido y avisa del cierre. La caducidad no depende de esto: el estado ya
        la deriva del reloj."""
        L, now, closed = self.ledger, self._clock(), []
        for rid in L.expired_open_requests(space_id, now):
            try:
                L.insert_decision(approval_request_id=rid, decision="expired", decided_by="system_ttl",
                                  channel="system", session_id=None,
                                  now=now)
                closed.append(rid)
            except sqlite3.IntegrityError:
                pass  # la primera decisión gana
        for rid in closed:
            await self.notifier.approval_closed(space_id, rid)
        return len(closed)

    async def decide_approval(self, space_id: str, actor: Actor, approval_id: str,
                              decision: str) -> IntentStatusView:
        """Una sola decisión para web y Telegram: el canal solo cambia cómo se identifica quien decide."""
        async with self.locks.get(space_id):
            L = self.ledger
            req = L.approval_request(approval_id)
            intent = L.intent(req["intent_id"]) if req else None
            if req is None or intent["space_id"] != space_id:
                raise NotFound("aprobación inexistente")  # 404 también si es de otro espacio
            if isinstance(actor, TelegramActor) and not L.telegram.is_current_owner_link(space_id, actor.telegram_link_id):
                raise NotFound("aprobación inexistente")  # un chat que no es la dueña vigente no decide nada
            who = ({"channel": "web", "session_id": actor.session_id} if isinstance(actor, WebActor)
                   else {"channel": "telegram", "session_id": None, "telegram_link_id": actor.telegram_link_id})
            existing = L.approval_for_intent(req["intent_id"])
            if existing["decision"] == "expired":
                raise ApprovalExpired("pasó el plazo sin tu OK; lo di por rechazado")
            if existing["decision"] is not None:
                raise ApprovalAlreadyDecided("ya decidiste esto")
            if L.is_paused(space_id):
                raise AgentPaused("tu agente está en pausa; reanúdalo para decidir")
            if self._kill_switch():
                # se relee aquí: aprobar con el interruptor global activo gastaría la aprobación sin poder ejecutar
                raise AgentPaused("el agente está detenido por el operador; no se puede decidir ahora")
            now = self._clock()
            if now > parse_iso(req["expires_at"]):
                L.insert_decision(approval_request_id=approval_id, decision="expired", decided_by="system_ttl",
                                  channel="system", session_id=None, now=now)
                raise ApprovalExpired("pasó el plazo sin tu OK; lo di por rechazado")
            final = "approved" if decision == "approve" else "rejected"
            try:
                L.insert_decision(approval_request_id=approval_id, decision=final, decided_by="user", now=now, **who)
            except sqlite3.IntegrityError as exc:
                raise ApprovalAlreadyDecided("ya decidiste esto") from exc
            if final == "approved":
                return await self.execute_intent(req["intent_id"], approval_id=approval_id)
            return self._view(req["intent_id"])


class GuardianDecider:
    """Implementa `ApprovalDecider` sobre el guardián y avisa el cierre por el notificador, decida quien decida."""

    def __init__(self, guardian: Guardian, notifier: Notifier,
                 acceptance_phrase: Callable[[str], str] | None = None) -> None:
        """`acceptance_phrase(intent_id)`: la frase escrita que exige aprobar esa intención; vacía = no exige ninguna."""
        self._guardian = guardian
        self._notifier = notifier
        self._acceptance_phrase = acceptance_phrase

    def acceptance_required(self, space_id: str, approval_id: str) -> str:
        """La frase que exige aprobar esa aprobación (la de una transferencia real a otra cuenta); vacía si no exige ninguna.
        Una aprobación ajena no se examina: el guardián responde `NotFound` como siempre."""
        if self._acceptance_phrase is None:
            return ""
        ledger = self._guardian.ledger
        req = ledger.approval_request(approval_id)
        intent = ledger.intent(req["intent_id"]) if req else None
        if intent is None or intent["space_id"] != space_id:
            return ""
        return self._acceptance_phrase(req["intent_id"])

    def _check_acceptance(self, space_id: str, approval_id: str, acceptance: str | None) -> None:
        """Aprobar una transferencia real a otra cuenta exige la frase de aceptación escrita (monto y moneda de la orden), por
        la web o respondiendo en Telegram. Sin ella, o con otra, no se aprueba."""
        phrase = self.acceptance_required(space_id, approval_id)
        if phrase and normalize_acceptance(acceptance) != normalize_acceptance(phrase):
            raise TransferAcceptanceRequired(f"Para aprobar escribe exactamente: «{phrase}». No moví nada.", phrase)

    async def decide(self, space_id: str, actor: Actor, approval_id: str,
                     decision: Literal["approve", "reject"], acceptance: str | None = None) -> str:
        if decision == "approve":
            self._check_acceptance(space_id, approval_id, acceptance)
        try:
            view = await self._guardian.decide_approval(space_id, actor, approval_id, decision)
        except ApprovalExpired:
            await self._notifier.approval_closed(space_id, approval_id)  # la caducidad quedó escrita al decidir
            raise
        await self._notifier.approval_closed(space_id, approval_id)
        return view.intent_id
