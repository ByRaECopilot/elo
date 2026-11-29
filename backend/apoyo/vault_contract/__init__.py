"""Contrato entre la API y el servicio de movimientos reales (ADR-0002).

La API solo conoce este paquete: no importa `apoyo.vault_moves` ni `apoyo.belo_write`, así la frontera de imports
(`tests/test_import_boundaries.py`) puede probar que nada fuera de `vault_moves` alcanza al firmante. Aquí solo hay
tipos y un puerto: ninguna E/S, ninguna llave, ningún cliente de belo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal, Protocol

CODE_RE = re.compile(r"^[0-9]{4,10}$")
MAX_CODE_ATTEMPTS = 3

# Lo que ve la persona. `reviewing` es el estado ambiguo («en revisión»): belo no confirmó ni rechazó.
MoveStatus = Literal[
    "proposed", "expired", "rejected", "approved", "blocked", "submitting", "awaiting_code", "settling",
    "succeeded", "reconciled", "mismatch", "failed", "unknown",
]
SecondFactor = Literal["code_in_elo", "approve_in_belo", "none", "unknown"]


class VaultMoveError(Exception):
    """Error de negocio con código estable. `status` es el HTTP que le corresponde; el mensaje es apto para la persona."""

    def __init__(self, status: int, code: str, message: str, codes: tuple[str, ...] = ()) -> None:
        super().__init__(code)
        self.status, self.code, self.message, self.codes = status, code, message, codes


@dataclass(frozen=True)
class VaultOption:
    vault_ref: str
    label: str
    currency: str
    balance_minor: int | None
    pinned: bool = False


@dataclass(frozen=True)
class VaultMoveView:
    """Estado derivado de un movimiento, tal como lo muestra la web."""

    id: str
    status: MoveStatus
    source_intent_id: str
    amount_minor: int
    source_amount_minor: int
    currency: str
    vault_label: str
    first_time: bool
    proposal_sha256: str
    expires_at: str
    second_factor: SecondFactor | None = None
    code_window_ends_at: str | None = None
    code_attempts_left: int = 0
    reason_code: str | None = None
    codes: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class SourceOption:
    """Un ahorro ejecutado que puede mover dinero real, ya con el monto que se movería."""

    intent_id: str
    source_amount_minor: int
    amount_minor: int
    currency: str
    first_time: bool
    move_id: str | None      # el movimiento que ya nació de esta fuente, si existe


@dataclass(frozen=True)
class VaultMovesOverview:
    link_present: bool
    vaults: tuple[VaultOption, ...]
    sources: tuple[SourceOption, ...]
    moves: tuple[VaultMoveView, ...]
    paused: bool
    per_move_cap_minor: int
    first_time_cap_minor: int


class VaultMovesPort(Protocol):
    """Lo que la API puede pedirle al servicio. Cada método valida espacio habilitado y lanza `VaultMoveError`."""

    def enabled_for(self, space_id: str, kind: str) -> bool: ...
    def can_write_deposit(self, space_id: str, kind: str) -> bool: ...   # capacidad `write_vault_deposit` del espacio

    async def overview(self, space_id: str) -> VaultMovesOverview: ...
    async def list_vaults(self, space_id: str) -> tuple[VaultOption, ...]: ...
    async def pin_vault(self, space_id: str, vault_ref: str, session_id: str) -> tuple[VaultOption, ...]: ...
    async def propose(self, space_id: str, source_intent_id: str) -> VaultMoveView: ...
    async def decide(self, space_id: str, move_id: str, decision: Literal["approve", "reject"],
                     proposal_sha256: str, session_id: str) -> VaultMoveView: ...
    async def submit_code(self, space_id: str, move_id: str, code: str) -> VaultMoveView: ...
    async def get(self, space_id: str, move_id: str) -> VaultMoveView: ...
