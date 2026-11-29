"""Puertos entre módulos: quien los usa no importa a quien los implementa."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal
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
                     decision: Literal["approve", "reject"], acceptance: str | None = None) -> str: ...  # devuelve intent_id
    # `acceptance`: la frase escrita que exige aprobar una transferencia real a otra cuenta (ver `TransferDesk.acceptance_phrase`)

    def acceptance_required(self, space_id: str, approval_id: str) -> str: ...
    # la frase que exige aprobar esa aprobación; vacía si no exige ninguna (o no es de ese espacio)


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
    async def bag_reported(self, space_id: str, text: str) -> bool: ...
    # reporte de la mañana de la bolsa de Elo; mismo contrato que `shortfall_warned`


class ExpenseDesk(Protocol):
    """Lo que el bot puede hacer con los gastos (un registro: no mueve dinero). No crea gastos: solo corrige la
    categoría o el detalle de uno que la cuenta de belo ya mostró."""

    def relabel(self, space_id: str, movement_id: str, *, category: str | None = None, note: str | None = ...,
                channel: str, session_id: str | None = None,
                telegram_link_id: str | None = None) -> sqlite3.Row: ...

    def find_match(self, space_id: str, amount_minor: int, currency: str) -> sqlite3.Row | None: ...


@dataclass(frozen=True)
class OrderOutcome:
    """Lo que Elo le responde a una orden por chat o voz. `not_order`: no lo era, que siga el camino de siempre.
    `approval`: quedó armada y espera el OK (`approval_id`); `proposed`: solo propuesta (belo real); `blocked`: la frenó
    el guardián; `new_account`: la cuenta no está registrada y hay que llevar a la persona al registro; `asked`: falta un
    dato y `text` lo pide; `unavailable`: no pude leerla ahora."""

    kind: Literal["not_order", "asked", "new_account", "approval", "proposed", "blocked", "unavailable"]
    text: str = ""
    intent_id: str | None = None
    approval_id: str | None = None


class OrderDesk(Protocol):
    async def handle(self, space_id: str, text: str) -> OrderOutcome: ...


@dataclass(frozen=True)
class TransferPrepared:
    """belo cotizó la transferencia: `order_ref` la liga a la intención y `text` es lo que la persona ve antes de su OK."""

    order_ref: str
    text: str
    amount_minor: int = 0      # en un cambio de moneda: lo que vale en USDT (centavos), para armar la intención


@dataclass(frozen=True)
class TransferRefused:
    """La orden no sale por belo. `kind`: `propose` (no hay riel para eso: queda como propuesta, la hace la persona),
    `refuse` (un tope o un freno la detiene) o `unavailable` (no se pudo cotizar; no se movió nada). `text` lo explica."""

    kind: Literal["propose", "refuse", "unavailable"]
    code: str
    text: str


class TransferDesk(Protocol):
    """Transferencias reales por belo (apagadas por defecto). Lo implementa `apoyo.transfers`; el resto solo conoce este puerto."""

    def routes(self, space_id: str) -> bool: ...
    # ¿las órdenes de este espacio se ejecutan por belo (bandera, vínculo de escritura vigente y permiso concedido)?

    async def prepare(self, space_id: str, *, kind: str, address: str, amount_minor: int,
                      currency: str) -> TransferPrepared | TransferRefused: ...

    def can_swap(self, space_id: str) -> bool: ...
    # ¿los cambios de moneda USDT↔PERt de este espacio se ejecutan por belo (bandera, vínculo vigente y `swaps:execute`)?

    async def prepare_swap(self, space_id: str, *, amount: Decimal, currency: str) -> TransferPrepared | TransferRefused: ...
    def intent_text(self, intent_id: str, status: str) -> str: ...     # la frase de un cambio de moneda; vacío si no lo es

    def link(self, order_ref: str, intent_id: str, idempotency_key: str) -> None: ...
    def acceptance_phrase(self, intent_id: str) -> str: ...
    # la frase que la persona escribe para aprobar una transferencia a otra cuenta; vacía si la intención no lo es
    def quote_text(self, intent_id: str) -> str: ...        # lo que cotizó belo; vacío si la intención no es de belo
    def followup_text(self, intent_id: str) -> str: ...     # qué falta hacer o cómo terminó; vacío si no es de belo


class WriteScopeRejected(Exception):
    """El permiso que belo concedió no es el que Elo pide: de más (Pix, offline_access…) o sin el que habilita la función."""


class WriteAccess(Protocol):
    """El vínculo de ESCRITURA de belo desde la web (aparte del de lectura). Lo implementa `apoyo.vault_moves`; la API solo
    conoce este puerto. Nada de lo que devuelve lleva tokens."""

    def wanted_scope(self, space_id: str) -> str: ...
    # los permisos mínimos que Elo pide para este espacio según lo que está encendido; vacío = nada encendido aquí

    def status(self, space_id: str) -> dict: ...                  # {"linked", "expired", "scope"}
    def save(self, space_id: str, tokens: dict) -> None: ...      # guarda cifrado; lanza WriteScopeRejected
    def revoke(self, space_id: str) -> bool: ...                  # borra el token local; True si había uno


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

    async def bag_reported(self, space_id: str, text: str) -> bool:
        return False
