"""Puertos entre módulos: quien los usa no importa a quien los implementa."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class WebActor:
    session_id: str


@dataclass(frozen=True)
class TelegramActor:
    telegram_link_id: str


Actor = WebActor | TelegramActor
VerifyResult = Literal["verified", "mismatch", "held", "ignored"]
TelegramMode = Literal["off", "polling", "webhook"]


class TelegramDisabled(Exception):
    """TELEGRAM_MODE=off: no hay links que emitir. La API lo traduce a 409 TELEGRAM_DISABLED."""


class InviteLimitReached(TelegramDisabled):
    """El espacio ya emitió todas las invitaciones que se le permiten: no se emite otra. La API lo traduce a 429."""


@dataclass(frozen=True)
class TelegramStatus:
    mode: TelegramMode
    bot_username: str | None
    owner_linked: bool


class ApprovalDecider(Protocol):
    async def decide(self, space_id: str, actor: Actor, approval_id: str,
                     decision: Literal["approve", "reject"]) -> str: ...  # devuelve intent_id


class Verifier(Protocol):
    async def attempt(self, space_id: str, destination_id: str, word: str, *,
                      channel: Literal["telegram", "demo"], telegram_link_id: str | None) -> VerifyResult: ...

    def pending_round_for(self, space_id: str, beneficiary_id: str) -> str | None: ...
    # destination_id de la ronda pendiente más vieja de ese beneficiario; None si no hay


class InviteIssuer(Protocol):
    def issue(self, space_id: str, *, role: Literal["owner", "beneficiary"], beneficiary_id: str | None,
              session_id: str) -> tuple[str, str]: ...  # (url, expires_at ISO); lanza TelegramDisabled si off

    def is_linked(self, space_id: str, beneficiary_id: str) -> bool: ...  # el familiar tiene chat vinculado

    def telegram_status(self, space_id: str) -> TelegramStatus: ...


class Notifier(Protocol):
    async def cut_recorded(self, space_id: str, cut_run_id: str) -> None: ...
    async def approval_closed(self, space_id: str, approval_id: str) -> None: ...
    async def verification_changed(self, space_id: str, destination_id: str) -> None: ...
    async def verification_requested(self, space_id: str, destination_id: str) -> None: ...
    async def expenses_recorded(self, space_id: str, movement_ids: list[str]) -> None: ...
    async def shortfall_warned(self, space_id: str, text: str) -> bool: ...
    # True = el aviso se intentó enviar a un chat vinculado (con o sin éxito: no se repite); False = no hay chat


class ExpenseDesk(Protocol):
    """Lo que el bot puede hacer con los gastos (un registro: no mueve dinero). No crea gastos: solo corrige la
    categoría o el detalle de uno que la cuenta de belo ya mostró."""

    def relabel(self, space_id: str, movement_id: str, *, category: str | None = None, note: str | None = ...,
                channel: str, session_id: str | None = None,
                telegram_link_id: str | None = None) -> sqlite3.Row: ...

    def find_match(self, space_id: str, amount_minor: int, currency: str) -> sqlite3.Row | None: ...


class NullVerifier:
    async def attempt(self, space_id: str, destination_id: str, word: str, *,
                      channel: Literal["telegram", "demo"], telegram_link_id: str | None) -> VerifyResult:
        return "ignored"

    def pending_round_for(self, space_id: str, beneficiary_id: str) -> str | None:
        return None


class NullInviteIssuer:
    def issue(self, space_id: str, *, role: Literal["owner", "beneficiary"], beneficiary_id: str | None,
              session_id: str) -> tuple[str, str]:
        raise TelegramDisabled("telegram apagado")

    def is_linked(self, space_id: str, beneficiary_id: str) -> bool:
        return False

    def telegram_status(self, space_id: str) -> TelegramStatus:
        return TelegramStatus("off", None, False)


class NullNotifier:
    async def cut_recorded(self, space_id: str, cut_run_id: str) -> None: ...
    async def approval_closed(self, space_id: str, approval_id: str) -> None: ...
    async def verification_changed(self, space_id: str, destination_id: str) -> None: ...
    async def verification_requested(self, space_id: str, destination_id: str) -> None: ...
    async def expenses_recorded(self, space_id: str, movement_ids: list[str]) -> None: ...

    async def shortfall_warned(self, space_id: str, text: str) -> bool:
        return False
