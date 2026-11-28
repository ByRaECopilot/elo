"""Ciclo de vida del bot: arranque por modo (webhook o polling) y el bucle de `getUpdates`.

Los dos modos entregan al MISMO `TelegramBot.handle_update`. El arranque corre en una tarea propia para que una red
caída no frene al backend; su resultado se lee en `status()` (`/health.telegram`)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Literal, Protocol

from apoyo.config import Settings
from apoyo.ledger import Ledger

from .bot import TelegramBot
from .invites import BotIdentity
from .transport import TelegramTransport

log = logging.getLogger("apoyo.telegram")
MAX_BACKOFF_S = 30


class SetupApi(TelegramTransport, Protocol):
    async def get_me(self) -> dict: ...
    async def set_webhook(self, url: str, secret_token: str) -> None: ...
    async def delete_webhook(self) -> None: ...


class TelegramRuntime:
    def __init__(self, settings: Settings, api: SetupApi, bot: TelegramBot, ledger: Ledger, identity: BotIdentity,
                 sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> None:
        self._settings = settings
        self._api = api
        self._bot = bot
        self._repo = ledger.telegram
        self._identity = identity
        self._sleep = sleep
        self._task: asyncio.Task | None = None
        self._ok = False

    def status(self) -> Literal["off", "ok", "error"]:
        if self._settings.telegram_mode == "off":
            return "off"
        return "ok" if self._ok else "error"

    def start(self) -> None:
        if self._settings.telegram_mode != "off" and self._task is None:
            self._task = asyncio.create_task(self._main())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        close = getattr(self._api, "aclose", None)
        if close is not None:
            await close()

    async def _main(self) -> None:
        try:
            await self.setup()
        except Exception as exc:
            log.warning("telegram_setup_failed type=%s", type(exc).__name__)
            self._ok = False
            if self._settings.telegram_mode != "polling":
                return
        if self._settings.telegram_mode == "polling":
            await self.poll_forever()

    async def setup(self) -> None:
        """`getMe` da el usuario del bot (si falla, queda el de `TELEGRAM_BOT_USERNAME`); luego el modo."""
        s = self._settings
        self._identity.username = s.telegram_bot_username
        try:
            self._identity.username = (await self._api.get_me()).get("username") or s.telegram_bot_username
        except Exception as exc:
            log.warning("telegram_getme_failed type=%s", type(exc).__name__)
        if s.telegram_mode == "webhook":
            await self._api.set_webhook(f"{s.public_base_url}/api/telegram/webhook", s.telegram_webhook_secret)
            self._ok = True
        elif s.telegram_mode == "polling":
            await self._api.delete_webhook()  # con un webhook puesto, getUpdates no entrega nada
            self._ok = True

    async def poll_once(self, offset: int | None) -> int | None:
        """Una vuelta: pide, entrega al bot y devuelve el `offset` siguiente."""
        updates = await self._api.get_updates(offset, self._settings.telegram_poll_timeout_s)
        for update in updates:
            await self._bot.handle_update(update)
            uid = update.get("update_id")
            if isinstance(uid, int) and (offset is None or uid >= offset):
                offset = uid + 1
        return offset

    async def poll_forever(self) -> None:
        last = self._repo.max_update_id()
        offset = last + 1 if last is not None else None
        backoff = 1
        while True:
            try:
                offset = await self.poll_once(offset)
                self._ok, backoff = True, 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._ok = False
                log.warning("telegram_poll_failed type=%s retry_in=%ds", type(exc).__name__, backoff)
                await self._sleep(backoff)
                backoff = min(MAX_BACKOFF_S, backoff * 2)
