"""Utilidades de prueba: contenedor sin HTTP, persona sembrada y operadores defectuosos."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from decimal import Decimal

from apoyo.app import build_container
from apoyo.belo import OperationReceipt
from apoyo.domain import MandateRules

LUCIA_DICT = {
    "base_currency": "USD",
    "expected_monthly_income_minor": 200_000,
    "priority_order": ["obligations", "support", "buffer", "savings"],
    "obligations": [
        {"key": "rent", "label": "Alquiler", "destination_id": "d-rent", "pay_amount_minor": 180_000,
         "pay_currency": "PEN", "due_day": 5},
        {"key": "phone_internet", "label": "Celular + internet", "destination_id": "d-phone",
         "pay_amount_minor": 15_000, "pay_currency": "PEN", "due_day": 10},
    ],
    "support": [
        {"beneficiary_id": "b-graciela", "destination_id": "d-graciela", "purpose": "luz y gas",
         "pay_amount_minor": 9_000_000, "pay_currency": "ARS"},
        {"beneficiary_id": "b-tomas", "destination_id": "d-tomas", "purpose": "cuota de la facultad",
         "pay_amount_minor": 20_000_000, "pay_currency": "ARS"},
    ],
    "support_cap_income_bps": 1500,
    "buffer_target_minor": 30_000,
    "savings": {"goal_name": "Viaje a Rosario", "goal_target_minor": 120_000, "surplus_bps": 3000,
                "target_asset": "USDT"},
    "approval_threshold_minor": 10_000,
    "per_move_cap_minor": 25_000,
    "cut_schedule": {"rules": [{"kind": "monthly_day", "day": 15, "time": "18:00"},
                               {"kind": "month_end", "time": "18:00"}]},
    "approval_window_minutes": 15,
}


def lucia_rules(**over) -> MandateRules:
    return MandateRules.model_validate({**LUCIA_DICT, **over})


def make(settings, clock, prices, **kw):
    container, scheduler = build_container(settings, clock=clock, prices=prices, **kw)
    return container


async def new_space(c, seed=True, kind="demo") -> str:
    sid = c.ledger.create_space(kind=kind, provider="simulated", persona_key="demo_default",
                                timezone="America/Lima", ip_hash=None, now=c.clock())
    if seed:
        await c.seed_space(sid)
    else:
        await c.controls.seed_space(sid, "demo_default")
    return sid


async def run_income(c, sid, crid="r1", amount=200_000, at=None, payer="Cliente de EE. UU."):
    """Un cobro y un corte en el acto (el instante del corte es el del reloj, salvo `at`)."""
    await c.controls.inject_income(sid, amount, "USD", crid, counterparty=payer)
    return await c.pipeline.run_cut(sid, at or c.clock(), "schedule")


class Flaky:
    """Operador que envuelve al simulador y falla a pedido. `mode` ∈ ok|raise|hang|garbage|failed|cancel."""

    provider = "simulated"

    def __init__(self, inner, mode="ok", only=None) -> None:
        self.inner, self.mode, self.only = inner, mode, only
        self.calls = 0

    async def _go(self, name, coro_fn):
        self.calls += 1
        if self.only and name not in self.only:
            return await coro_fn()
        if self.mode == "raise":
            raise ConnectionError("red caída")
        if self.mode == "hang":
            await asyncio.sleep(30)
        if self.mode == "garbage":
            return replace(await coro_fn(), outcome="quien-sabe")
        if self.mode == "cancel":
            raise asyncio.CancelledError()
        if self.mode == "failed":
            return OperationReceipt("failed", None, None, None, None, "PROVIDER_REJECTED", {})
        return await coro_fn()

    async def pay_bill(self, space_id, **kw):
        return await self._go("pay_bill", lambda: self.inner.pay_bill(space_id, **kw))

    async def send_transfer(self, space_id, **kw):
        return await self._go("send_transfer", lambda: self.inner.send_transfer(space_id, **kw))

    async def convert_to_goal(self, space_id, **kw):
        return await self._go("convert_to_goal", lambda: self.inner.convert_to_goal(space_id, **kw))

    async def get_operation(self, space_id, key):
        return await self.inner.get_operation(space_id, key)


D = Decimal
