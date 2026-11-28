"""Transporte hacia la API de Telegram. Un solo punto toca la red; el resto del bot habla con `TelegramTransport`.

El token viaja en la URL de la API: este módulo nunca registra URLs ni cuerpos de respuesta, y ninguna excepción
sale con la URL (httpx la incluye en su mensaje), solo el tipo del fallo.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol

import httpx

log = logging.getLogger("apoyo.telegram")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

ALLOWED_UPDATES = ["message", "callback_query"]
_API = "https://api.telegram.org"
_BUTTONS_PER_ROW = 3


def _keyboard(buttons: list[tuple[str, str]]) -> dict[str, Any]:
    """Botones (texto, callback_data) en filas de hasta tres."""
    rows = [buttons[i:i + _BUTTONS_PER_ROW] for i in range(0, len(buttons), _BUTTONS_PER_ROW)]
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


class TelegramApiError(Exception):
    """Fallo de la API de Telegram. Lleva el método y un tipo; jamás la URL ni el cuerpo."""

    def __init__(self, method: str, kind: str, status: int | None = None) -> None:
        super().__init__(f"{method}:{kind}")
        self.method, self.kind, self.status = method, kind, status


class TelegramTransport(Protocol):
    async def send_message(self, chat_id: int, text: str, buttons: list[tuple[str, str]] | None = None) -> int: ...
    async def edit_message(self, chat_id: int, message_id: int, text: str,
                           buttons: list[tuple[str, str]] | None = None) -> int: ...  # devuelve message_id
    async def answer_callback(self, callback_id: str, text: str) -> None: ...
    async def delete_message(self, chat_id: int, message_id: int) -> None: ...
    async def get_updates(self, offset: int | None, timeout_s: int) -> list[dict]: ...


class BotApi:
    """Implementación con httpx. `base_url` solo se cambia en pruebas."""

    def __init__(self, token: str, *, client: httpx.AsyncClient | None = None, base_url: str = _API) -> None:
        self._root = f"{base_url}/bot{token}"
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(10.0))

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _call(self, method: str, payload: dict[str, Any], *, timeout_s: float | None = None) -> Any:
        try:
            resp = await self._client.post(f"{self._root}/{method}", json=payload,
                                           timeout=timeout_s if timeout_s is not None else httpx.USE_CLIENT_DEFAULT)
        except httpx.HTTPError as exc:
            raise TelegramApiError(method, type(exc).__name__) from None
        try:
            body = resp.json()
        except ValueError:
            raise TelegramApiError(method, "invalid_json", resp.status_code) from None
        if resp.status_code != 200 or not isinstance(body, dict) or not body.get("ok"):
            raise TelegramApiError(method, "api_error", resp.status_code)
        return body.get("result")

    async def get_me(self) -> dict:
        return await self._call("getMe", {})

    async def set_webhook(self, url: str, secret_token: str) -> None:
        await self._call("setWebhook", {"url": url, "secret_token": secret_token,
                                        "allowed_updates": ALLOWED_UPDATES})

    async def delete_webhook(self) -> None:
        await self._call("deleteWebhook", {})

    async def send_message(self, chat_id: int, text: str, buttons: list[tuple[str, str]] | None = None) -> int:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if buttons:
            payload["reply_markup"] = _keyboard(buttons)
        return int((await self._call("sendMessage", payload))["message_id"])

    async def edit_message(self, chat_id: int, message_id: int, text: str,
                           buttons: list[tuple[str, str]] | None = None) -> int:
        """Sin `buttons` quita los botones: el reply_markup se omite y Telegram lo borra al editar sin él."""
        payload: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "text": text}
        if buttons:
            payload["reply_markup"] = _keyboard(buttons)
        res = await self._call("editMessageText", payload)
        return int(res["message_id"]) if isinstance(res, dict) else message_id

    async def answer_callback(self, callback_id: str, text: str) -> None:
        await self._call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        await self._call("deleteMessage", {"chat_id": chat_id, "message_id": message_id})

    async def get_updates(self, offset: int | None, timeout_s: int) -> list[dict]:
        payload: dict[str, Any] = {"timeout": timeout_s, "allowed_updates": ALLOWED_UPDATES}
        if offset is not None:
            payload["offset"] = offset
        res = await self._call("getUpdates", payload, timeout_s=timeout_s + 10)
        return list(res or [])
