"""`TelegramInviteIssuer`: emite los links `https://t.me/<bot>?start=<token>` y responde el estado del bot."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Literal

from apoyo.config import Settings
from apoyo.domain.ports import InviteLimitReached, TelegramDisabled, TelegramStatus
from apoyo.domain.types import NotFound
from apoyo.ledger import Ledger


class BotIdentity:
    """El usuario del bot: lo fija el arranque con `getMe` (o `TELEGRAM_BOT_USERNAME` si `getMe` falla)."""

    def __init__(self, username: str | None = None) -> None:
        self.username = username


class TelegramInviteIssuer:
    def __init__(self, ledger: Ledger, settings: Settings, identity: BotIdentity,
                 clock: Callable[[], datetime]) -> None:
        self._ledger = ledger
        self._settings = settings
        self._identity = identity
        self._clock = clock

    def issue(self, space_id: str, *, role: Literal["owner", "beneficiary"], beneficiary_id: str | None,
              session_id: str) -> tuple[str, str]:
        if self._settings.telegram_mode == "off" or not self._identity.username:
            raise TelegramDisabled("telegram apagado")
        space = self._ledger.space(space_id)
        if (space is not None and space["kind"] == "demo"
                and self._ledger.telegram.invite_count(space_id) >= self._settings.telegram_invites_per_demo_space):
            raise InviteLimitReached("tope de invitaciones del espacio demo")
        if role == "beneficiary":
            b = self._ledger.beneficiary(beneficiary_id) if beneficiary_id else None
            if b is None or b["space_id"] != space_id:
                raise NotFound("beneficiario inexistente")
        else:
            beneficiary_id = None
        token, expires_at = self._ledger.telegram.create_invite(
            space_id=space_id, role=role, beneficiary_id=beneficiary_id, session_id=session_id, now=self._clock())
        return f"https://t.me/{self._identity.username}?start={token}", expires_at

    def is_linked(self, space_id: str, beneficiary_id: str) -> bool:
        return self._ledger.telegram.beneficiary_link(space_id, beneficiary_id) is not None

    def telegram_status(self, space_id: str) -> TelegramStatus:
        mode = self._settings.telegram_mode
        if mode == "off":
            return TelegramStatus("off", None, False)
        return TelegramStatus(mode, self._identity.username,  # type: ignore[arg-type]
                              self._ledger.telegram.owner_link(space_id) is not None)
