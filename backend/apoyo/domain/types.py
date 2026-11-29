"""Tipos puros compartidos: sin E/S, sin reloj."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Literal

from .money import Money

# ---- códigos de política (functional.md §5) ----
KILL = "GLOBAL_KILL_SWITCH"
PAUSED = "PAUSED"
INVALID_AMOUNT = "INVALID_AMOUNT"
UNREGISTERED_DESTINATION = "UNREGISTERED_DESTINATION"
DESTINATION_REPLACED = "DESTINATION_REPLACED"
DESTINATION_NOT_VERIFIED = "DESTINATION_NOT_VERIFIED"
DESTINATION_HELD = "DESTINATION_HELD"
OBLIGATION_ALREADY_COVERED = "OBLIGATION_ALREADY_COVERED"
OVER_PER_MOVE_CAP = "OVER_PER_MOVE_CAP"
OVER_MONTHLY_SUPPORT_CAP = "OVER_MONTHLY_SUPPORT_CAP"
BALANCE_UNKNOWN = "BALANCE_UNKNOWN"
INSUFFICIENT_BALANCE = "INSUFFICIENT_BALANCE"
INSUFFICIENT_AFTER_OBLIGATIONS = "INSUFFICIENT_AFTER_OBLIGATIONS"
FX_QUOTE_UNAVAILABLE = "FX_QUOTE_UNAVAILABLE"
NEEDS_APPROVAL_ABOVE_THRESHOLD = "NEEDS_APPROVAL_ABOVE_THRESHOLD"
NEEDS_APPROVAL_ORDER = "NEEDS_APPROVAL_ORDER"
WITHIN_MANDATE = "WITHIN_MANDATE"

Outcome = Literal["auto", "needs_approval", "blocked"]
Stage = Literal["initial", "pre_execution", "reevaluation"]
IntentKind = Literal["own_payment", "support_transfer", "savings_conversion"]
FxSource = Literal["belo_public_api", "belo_public_api_fallback", "static_fallback", "simulated_fixed"]

# `proposed`: línea de un corte sobre datos reales de belo; no se ejecuta, pero ya cuenta como comprometida.
COUNTING_STATUSES = ("queued", "proposed", "pending_approval", "unknown", "executed")


@dataclass(frozen=True)
class FxRate:
    """Unidades de `pay_currency` por 1 USD."""

    rate: Decimal
    source: FxSource
    pair_code: str | None = None
    quote_id: str | None = None
    fetched_at: datetime | None = None


@dataclass(frozen=True)
class QuoteRecord:
    id: str
    pair_code: str
    bid: str | None
    ask: str | None
    spread: str | None
    status: Literal["ok", "error"]
    error_type: str | None
    fetched_at: datetime


@dataclass(frozen=True)
class PlannedMove:
    move_key: str
    kind: IntentKind
    label: str
    pay: Money
    debit: Money
    fx: FxRate | None
    beneficiary_id: str | None
    destination_id: str | None
    purpose: str | None = None
    obligation_key: str | None = None
    obligation_month: str | None = None      # 'YYYY-MM' del pago propio que cubre
    team: bool = False                       # pago a un colaborador (propósito «proyecto»): kind sigue siendo apoyo
    required: Money | None = None            # débito que el plan pide para el movimiento antes de recortar (None = el `debit`)


@dataclass(frozen=True)
class UnfundedLine:
    """Un pago que el plan pedía y esta opción dejó sin un centavo. Solo se MUESTRA (vista previa); no es un movimiento y
    nunca llega a una intención ni a la ejecución."""
    move_key: str
    label: str
    required: Money


@dataclass(frozen=True)
class PlanOption:
    option_key: str
    is_safe_default: bool
    moves: tuple[PlannedMove, ...]
    shortfall: Money
    trim_reason: Literal["support_cap", "not_enough"] | None = None   # por qué se recortó el apoyo (None = no se recortó)
    support_wanted: Money = Money(0, "USD")                             # apoyo que pide el mandato antes de recortar
    buffer_reserved: Money = Money(0, "USD")                            # reserva que SALE de lo que deja ESTA opción (cada recorte deja un resto distinto)
    unfunded: tuple[UnfundedLine, ...] = ()                             # apoyos que quedaron en 0: solo para la vista previa


@dataclass(frozen=True)
class PlanMenu:
    options: tuple[PlanOption, ...]
    buffer_reserved: int
    income: Money
    buffer_required: int = 0                 # reserva que el mandato pide (objetivo - actual) antes de limitarla por lo disponible

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(o.option_key for o in self.options)


@dataclass(frozen=True)
class PlannerState:
    support_committed_by_beneficiary: dict[str, int] = field(default_factory=dict)
    third_party_committed_month: int = 0
    buffer_current: int = 0
    income_month: int = 0


@dataclass(frozen=True)
class DestinationView:
    id: str
    space_id: str
    kind: str
    provenance: str
    verification: Literal["not_required", "pending_verification", "verified", "held"] = "not_required"
    replaced: bool = False     # alguien lo reemplazó: ya no es la cuenta vigente


@dataclass(frozen=True)
class IntentView:
    id: str
    space_id: str
    kind: IntentKind
    obligation_key: str | None
    destination: DestinationView | None
    amount_minor: int          # débito USD
    currency: str
    pay_amount_minor: int
    pay_currency: str
    fx_rate: str | None
    fx_source: str | None
    obligation_month: str | None = None
    is_team: bool = False      # el destinatario es un colaborador (rol «equipo»)
    is_order: bool = False     # lo pidió la persona por chat o voz: siempre espera su OK y respeta el tope por movimiento

    @property
    def is_support(self) -> bool:
        return self.kind == "support_transfer"


@dataclass(frozen=True)
class PolicyState:
    kill_switch: bool
    paused: bool
    balance: int | None
    reserved: int
    committed_third_party: int
    income_month: int
    pending_obligations: int
    covered_obligations: frozenset[tuple[str, str]]   # (obligation_key, obligation_month)

    def to_json_dict(self) -> dict:
        return {
            "kill_switch": self.kill_switch,
            "paused": self.paused,
            "balance": self.balance,
            "reserved": self.reserved,
            "committed_third_party": self.committed_third_party,
            "income_month": self.income_month,
            "pending_obligations": self.pending_obligations,
            "covered_obligations": sorted(list(p) for p in self.covered_obligations),
        }


@dataclass(frozen=True)
class ApprovalView:
    decision: Literal["approved", "rejected", "expired"] | None
    expires_at: datetime
    decided_at: datetime | None


@dataclass(frozen=True)
class Verdict:
    outcome: Outcome
    primary_code: str
    codes: tuple[str, ...]


@dataclass(frozen=True)
class IntentStatusView:
    intent_id: str
    status: str
    verdict_outcome: str | None = None
    primary_code: str | None = None


@dataclass(frozen=True)
class Choice:
    option_key: str
    chosen_by: Literal["single_option", "llm", "safe_default"]
    reason_code: Literal["AS_MANDATED", "SUPPORT_TRIMMED"]
    trim_reason: Literal["support_cap", "not_enough"] | None = None
    llm_outcome: str | None = None
    llm_error_type: str | None = None


class ApoyoError(Exception):
    """Error de dominio con código estable para la API."""

    http_status = 400
    code = "ERROR"

    def __init__(self, message: str = "") -> None:
        super().__init__(message or self.code)
        self.message = message or self.code


class NotFound(ApoyoError):
    http_status, code = 404, "NOT_FOUND"


class ApprovalAlreadyDecided(ApoyoError):
    http_status, code = 409, "APPROVAL_ALREADY_DECIDED"


class ApprovalExpired(ApoyoError):
    http_status, code = 409, "APPROVAL_EXPIRED"


class AgentPaused(ApoyoError):
    http_status, code = 409, "AGENT_PAUSED"


class TransferAcceptanceRequired(ApoyoError):
    """Aprobar una transferencia real a otra cuenta exige la frase de aceptación escrita; sin ella no se mueve nada.
    `phrase` es la frase exacta que hay que escribir."""

    http_status, code = 422, "TRANSFER_ACCEPTANCE_REQUIRED"

    def __init__(self, message: str = "", phrase: str = "") -> None:
        super().__init__(message)
        self.phrase = phrase


class PolicyInvariantError(Exception):
    """Una invariante que las reglas deben garantizar se rompió: se frena todo, nunca se ejecuta."""
