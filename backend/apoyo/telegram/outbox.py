"""Salida del bot: envía, registra cada aviso en `notifications` y edita el mensaje de una aprobación al cerrarse.

Un envío que falla queda registrado con su tipo, no se reintenta y nunca lanza: la web muestra lo mismo."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from datetime import datetime

from apoyo.ledger import Ledger

from .transport import TelegramTransport
from .views import ApprovalNotice

log = logging.getLogger("apoyo.telegram")


class Outbox:
    def __init__(self, ledger: Ledger, transport: TelegramTransport, clock: Callable[[], datetime]) -> None:
        self._ledger = ledger
        self._transport = transport
        self._clock = clock

    def _record(self, space_id: str, link_id: str, kind: str, subject_id: str | None, message_id: int | None,
                error_type: str | None) -> None:
        try:
            self._ledger.telegram.add_notification(space_id=space_id, link_id=link_id, kind=kind,
                                                   subject_id=subject_id, message_id=message_id,
                                                   error_type=error_type, now=self._clock())
        except sqlite3.Error as exc:
            log.warning("notification_record_failed type=%s", type(exc).__name__)

    async def send(self, space_id: str, link: sqlite3.Row, kind: str, subject_id: str | None, text: str,
                   buttons: list[tuple[str, str]] | None = None) -> int | None:
        """Devuelve el `message_id` enviado, o None si falló."""
        try:
            message_id = await self._transport.send_message(link["chat_id"], text, buttons)
        except Exception as exc:
            log.warning("telegram_send_failed kind=%s type=%s", kind, type(exc).__name__)
            self._record(space_id, link["id"], kind, subject_id, None, type(exc).__name__)
            return None
        self._record(space_id, link["id"], kind, subject_id, message_id, None)
        return message_id

    async def send_unrecorded(self, link: sqlite3.Row, kind: str, text: str) -> bool:
        """Envía un aviso que no tiene tipo en `notifications` (su CHECK fija los tipos del registro): se intenta una vez,
        el fallo queda en el log con su tipo y nunca lanza. True = se entregó a Telegram."""
        try:
            await self._transport.send_message(link["chat_id"], text, None)
        except Exception as exc:
            log.warning("telegram_send_failed kind=%s type=%s", kind, type(exc).__name__)
            return False
        return True

    async def close_approval(self, space_id: str, notice: ApprovalNotice | None) -> None:
        """Edita el mensaje de la aprobación con su resultado, una sola vez (lo pida la web, el bot o el reloj)."""
        if notice is None or notice.state == "open":
            return
        repo = self._ledger.telegram
        opened = repo.sent_notification("approval_request", notice.approval_id)
        if opened is None or repo.sent_notification("approval_closed", notice.approval_id) is not None:
            return
        try:
            message_id = await self._transport.edit_message(opened["chat_id"], opened["telegram_message_id"],
                                                            notice.text)
        except Exception as exc:
            log.warning("telegram_edit_failed type=%s", type(exc).__name__)
            self._record(space_id, opened["telegram_link_id"], "approval_closed", notice.approval_id, None,
                         type(exc).__name__)
            return
        self._record(space_id, opened["telegram_link_id"], "approval_closed", notice.approval_id, message_id, None)
