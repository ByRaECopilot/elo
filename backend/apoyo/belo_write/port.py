"""Puerto del escritor de belo: la única operación de escritura permitida es «depositar en una alcancía propia».

Dos variantes del código del correo viven detrás de este puerto (ADR-0002): A, el código se escribe en Elo y se pasa a
`confirm`; B, la persona aprueba en belo y Elo solo consulta el estado. El adaptador lo declara en `second_factor`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol

ProviderStatus = Literal["awaiting_code", "pending", "success", "failed", "unknown"]
SecondFactor = Literal["code_in_elo", "approve_in_belo", "none", "unknown"]
Outcome = Literal["accepted", "rejected", "unknown"]


class WriteNotSent(Exception):
    """La guarda o la conexión falló ANTES de enviar la llamada de escritura: Elo sabe con certeza que no salió nada.

    Cualquier otra excepción durante una escritura es ambigua (pudo haber llegado a belo) y se trata como `unknown`.
    """

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class VaultInfo:
    vault_ref: str
    label: str
    currency: str
    balance_minor: int | None


@dataclass(frozen=True)
class InitiateResult:
    outcome: Outcome
    operation_ref: str | None
    second_factor: SecondFactor
    provider_status: ProviderStatus
    expires_at: datetime | None
    error_code: str | None
    raw_sanitized: dict = field(default_factory=dict)    # forma + campos de una lista permitida; jamás tokens


@dataclass(frozen=True)
class StatusResult:
    """Respuesta de `confirm` o de `get_status`. `awaiting_code` + `error_code` en un `confirm` = código rechazado."""

    provider_status: ProviderStatus
    error_code: str | None
    raw_sanitized: dict = field(default_factory=dict)


ConfirmResult = StatusResult


class VaultWriter(Protocol):
    async def list_vaults(self) -> list[VaultInfo] | None:
        """Alcancías leídas ahora de belo. None = forma ilegible (nunca una lista vacía inventada)."""

    async def initiate_deposit(self, *, vault_ref: str, amount: Decimal, currency: str,
                               idempotency_key: str) -> InitiateResult:
        """UNA llamada, sin reintento. Lanza `WriteNotSent` si se sabe que no salió; cualquier otra excepción es ambigua."""

    async def confirm(self, *, operation_ref: str, code: str) -> ConfirmResult:
        """Solo variante A. El código se pasa una vez y no se guarda ni se loguea."""

    async def get_status(self, *, operation_ref: str) -> StatusResult:
        """Lectura de `belo_get_transaction`: la única fuente de `success` y `failed`."""
