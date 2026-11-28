"""Lo que el bot necesita leer de otros módulos, como un puerto: el bot no importa ni la API ni los módulos de
verificación y cortes. La raíz de composición entrega la implementación (`apoyo.views`)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

ApprovalState = Literal["open", "approved", "rejected", "expired"]


@dataclass(frozen=True)
class ApprovalNotice:
    approval_id: str
    state: ApprovalState
    text: str                      # la frase de la intención en su estado actual (explanation.text)


@dataclass(frozen=True)
class CutNotice:
    text: str                      # plantilla cut.* del corte
    lines: list[str] = field(default_factory=list)       # una por movimiento (explanation.text)
    approvals: list[ApprovalNotice] = field(default_factory=list)   # las que quedaron abiertas


@dataclass(frozen=True)
class VerificationPrompt:
    beneficiary_id: str
    beneficiary_name: str
    owner_name: str
    label: str
    masked_address: str
    attempts_left: int             # intentos que le quedan a la ronda vigente
    team: bool = False             # es un colaborador (pagos del proyecto), no un familiar (apoyo)


@dataclass(frozen=True)
class VerificationOutcome:
    status: Literal["verified", "held"]
    beneficiary_name: str
    label: str
    team: bool = False


class SpaceViews(Protocol):
    def plan_lines(self, space_id: str) -> list[str] | None: ...          # rules_plain del plan vigente
    async def period_text(self, space_id: str) -> str | None: ...         # próximo corte y lo cobrado
    async def month_text(self, space_id: str) -> str | None: ...          # Tu mes, en simple
    async def cut_notice(self, space_id: str, cut_run_id: str) -> CutNotice | None: ...
    async def approval_notice(self, space_id: str, approval_id: str) -> ApprovalNotice | None: ...
    def verification_prompt(self, space_id: str, destination_id: str) -> VerificationPrompt | None: ...
    def verification_outcome(self, space_id: str, destination_id: str) -> VerificationOutcome | None: ...
    def owner_name(self, space_id: str) -> str: ...
