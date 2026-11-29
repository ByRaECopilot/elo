"""Adaptador Belo (api-contract §5.1): lectura y operación separadas."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, Protocol

from apoyo.domain.capabilities import CapabilitySet

Provider = Literal["simulated", "mcp"]
OpOutcome = Literal["succeeded", "failed", "unknown"]


@dataclass(frozen=True)
class ProviderMovement:
    external_id: str
    direction: Literal["in", "out"]
    amount_minor: int
    currency: str
    counterparty: str | None
    description: str | None
    occurred_at: datetime
    provider_ref: str | None
    raw: dict[str, Any]


@dataclass(frozen=True)
class Balance:
    pocket: Literal["main", "goal"]
    currency: str
    amount_minor: int


@dataclass(frozen=True)
class RailInfo:
    token: Literal["ARGt", "PERt", "USDT", "USDC"]
    network: Literal["arbitrum"]
    simulated: bool
    rate: str | None
    pair_code: str | None
    source: str | None
    fetched_at: datetime | None


@dataclass(frozen=True)
class OperationReceipt:
    outcome: OpOutcome            # 'failed' SOLO si el proveedor afirma que no se ejecutó
    provider_ref: str | None
    received_minor: int | None
    received_currency: str | None
    rail: RailInfo | None
    error_code: str | None        # PROVIDER_REJECTED | INSUFFICIENT_FUNDS | TIMEOUT | TRANSPORT_ERROR | UNPARSEABLE
    raw: dict[str, Any]


@dataclass(frozen=True)
class Payment:
    debit_minor: int
    debit_currency: str
    pay_minor: int
    pay_currency: str
    rate: Decimal | None
    max_rate_deviation_bps: int


@dataclass(frozen=True)
class DestinationRef:
    kind: str
    address_normalized: str
    label: str


@dataclass(frozen=True)
class GoalYield:
    amount_minor: int
    currency: str
    simulated: bool
    as_of: datetime


class CardDeclined(Exception):
    """La compra con la tarjeta simulada no pasa: la cuenta no tiene saldo para cubrirla."""


class BeloReader(Protocol):
    provider: Provider

    def capabilities(self, space_id: str) -> CapabilitySet: ...   # lo que esta billetera puede hacer en ese espacio

    async def list_movements(self, space_id: str, since: datetime) -> list[ProviderMovement]: ...
    async def get_balances(self, space_id: str) -> list[Balance]: ...
    async def get_goal_yield(self, space_id: str, month: str) -> GoalYield | None: ...   # nunca lanza


class BeloOperator(Protocol):
    provider: Provider

    async def pay_bill(self, space_id: str, *, destination: DestinationRef, payment: Payment,
                       reference: str, idempotency_key: str) -> OperationReceipt: ...

    async def send_transfer(self, space_id: str, *, destination: DestinationRef, payment: Payment,
                            reference: str, idempotency_key: str) -> OperationReceipt: ...

    async def convert_to_goal(self, space_id: str, *, payment: Payment, to_asset: str,
                              idempotency_key: str) -> OperationReceipt: ...

    async def get_operation(self, space_id: str, idempotency_key: str) -> OperationReceipt | None: ...


class DemoControls(Protocol):
    async def seed_space(self, space_id: str, persona_key: str) -> None: ...
    async def inject_income(self, space_id: str, amount_minor: int, currency: str, client_request_id: str,
                            counterparty: str | None = None) -> str: ...
    async def inject_card_purchase(self, space_id: str, *, merchant: str, amount_minor: int, currency: str,
                                   usd_debit_minor: int, client_request_id: str) -> str: ...
