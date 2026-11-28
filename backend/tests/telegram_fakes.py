"""Falsos para los tests del bot: la API de Telegram, el verificador, el modelo y las vistas. Nada toca la red."""

from __future__ import annotations

import asyncio
import itertools
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ValidationError

from apoyo.llm import client as llm_client
from apoyo.telegram.views import ApprovalNotice, CutNotice, VerificationOutcome, VerificationPrompt


class FakeTelegram:
    """Cumple `TelegramTransport` y la API de arranque (getMe, setWebhook, deleteWebhook)."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.edits: list[dict] = []
        self.answers: list[dict] = []
        self.deleted: list[tuple[int, int]] = []
        self.calls: list[str] = []
        self.webhook: dict | None = None
        self.batches: list[list[dict]] = []
        self.offsets: list[int | None] = []
        self.fail: set[str] = set()
        self.me: dict = {"username": "belo_apoyo_bot"}
        self._ids = itertools.count(100)

    def _call(self, name: str) -> None:
        self.calls.append(name)
        if name in self.fail:
            raise RuntimeError(f"{name} caído")

    async def get_me(self) -> dict:
        self._call("get_me")
        return self.me

    async def set_webhook(self, url: str, secret_token: str) -> None:
        self._call("set_webhook")
        self.webhook = {"url": url, "secret_token": secret_token}

    async def delete_webhook(self) -> None:
        self._call("delete_webhook")
        self.webhook = None

    async def send_message(self, chat_id: int, text: str, buttons: list[tuple[str, str]] | None = None) -> int:
        self._call("send_message")
        mid = next(self._ids)
        self.sent.append({"chat_id": chat_id, "text": text, "buttons": buttons, "message_id": mid})
        return mid

    async def edit_message(self, chat_id: int, message_id: int, text: str,
                           buttons: list[tuple[str, str]] | None = None) -> int:
        self._call("edit_message")
        self.edits.append({"chat_id": chat_id, "message_id": message_id, "text": text,
                           **({"buttons": buttons} if buttons else {})})
        return message_id

    async def answer_callback(self, callback_id: str, text: str) -> None:
        self._call("answer_callback")
        self.answers.append({"id": callback_id, "text": text})

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        self._call("delete_message")
        self.deleted.append((chat_id, message_id))

    async def get_updates(self, offset: int | None, timeout_s: int) -> list[dict]:
        self._call("get_updates")
        self.offsets.append(offset)
        if self.batches:
            return self.batches.pop(0)
        await asyncio.sleep(0.005)
        return []

    def texts_to(self, chat_id: int) -> list[str]:
        return [m["text"] for m in self.sent if m["chat_id"] == chat_id]

    def last_to(self, chat_id: int) -> dict:
        return [m for m in self.sent if m["chat_id"] == chat_id][-1]


class FakeVerifier:
    """`Verifier` con rondas a pedido. Guarda las palabras recibidas para comprobar adónde llegan."""

    def __init__(self) -> None:
        self.rounds: dict[tuple[str, str], str] = {}
        self.results: list[str] = []
        self.attempts: list[dict] = []

    def open_round(self, space_id: str, beneficiary_id: str, destination_id: str) -> None:
        self.rounds[(space_id, beneficiary_id)] = destination_id

    def pending_round_for(self, space_id: str, beneficiary_id: str) -> str | None:
        return self.rounds.get((space_id, beneficiary_id))

    async def attempt(self, space_id, destination_id, word, *, channel, telegram_link_id):
        self.attempts.append({"space_id": space_id, "destination_id": destination_id, "word": word,
                              "channel": channel, "telegram_link_id": telegram_link_id})
        result = self.results.pop(0) if self.results else "mismatch"
        if result in ("verified", "held"):
            self.rounds = {k: v for k, v in self.rounds.items() if v != destination_id}
        return result


class FakeLLM:
    """`LLMClient` que cuenta cada llamada y guarda lo que recibió. Un borrador fijo para `draft_mandate`; para
    `classify_message` y `categorize_expense` devuelve lo que se le configure (por defecto «plan» y «other»)."""

    def __init__(self, ok: bool = True, intent: dict | None = None, category: str = "other") -> None:
        self.calls: list[dict] = []
        self.ok = ok
        self.intent = intent or {"intent": "plan"}
        self.category = category

    @property
    def draft_calls(self) -> list[dict]:
        return [c for c in self.calls if c["purpose"] == "draft_mandate"]

    async def complete_json(self, *, purpose, space_id, system, user, schema: type[BaseModel], timeout_s):
        self.calls.append({"purpose": purpose, "space_id": space_id, "user": user})
        if not self.ok:
            return llm_client.LlmResult(False, None, "error", "x", "RuntimeError")
        if purpose in ("classify_message", "categorize_expense"):
            data = self.intent if purpose == "classify_message" else {"category": self.category}
            try:
                return llm_client.LlmResult(True, schema.model_validate(data), "ok", "x")
            except ValidationError:        # igual que el cliente real: una salida fuera del esquema no es un valor
                return llm_client.LlmResult(False, None, "invalid_output", "x", "ValidationError")
        value = schema.model_validate({
            "obligations": [{"label": "Alquiler", "pay_amount": 1800, "pay_currency": "PEN", "due_day": 5}],
            "support": [{"beneficiary_name": "Graciela", "purpose": "luz y gas", "pay_amount": 90000,
                         "pay_currency": "ARS"}],
            "support_cap_percent": 15, "buffer_usd": 300, "expected_monthly_income_usd": 2000})
        return llm_client.LlmResult(True, value, "ok", "x")

    def status(self) -> Literal["ok", "degraded", "disabled"]:
        return "ok"


@dataclass
class FakeViews:
    """`SpaceViews` con datos fijos, para probar al notificador sin el motor de cortes."""

    cut: CutNotice | None = None
    approvals: dict[str, ApprovalNotice] = field(default_factory=dict)
    prompt: VerificationPrompt | None = None
    outcome: VerificationOutcome | None = None
    plan: list[str] | None = None
    period: str | None = None
    month: str | None = None

    def plan_lines(self, space_id):
        return self.plan

    async def period_text(self, space_id):
        return self.period

    async def month_text(self, space_id):
        return self.month

    async def cut_notice(self, space_id, cut_run_id):
        return self.cut

    async def approval_notice(self, space_id, approval_id):
        return self.approvals.get(approval_id)

    def verification_prompt(self, space_id, destination_id):
        return self.prompt

    def verification_outcome(self, space_id, destination_id):
        return self.outcome

    def owner_name(self, space_id):
        return "Lucía"


def message(update_id: int, chat_id: int, text: str, *, user_id: int | None = None, chat_type: str = "private",
            message_id: int = 1, is_bot: bool = False, reply_to: int | None = None) -> dict:
    msg = {"message_id": message_id, "text": text, "chat": {"id": chat_id, "type": chat_type},
           "from": {"id": user_id if user_id is not None else chat_id, "is_bot": is_bot}}
    if reply_to is not None:
        msg["reply_to_message"] = {"message_id": reply_to}
    return {"update_id": update_id, "message": msg}


def callback(update_id: int, chat_id: int, data: str, *, user_id: int | None = None, cb_id: str = "cb1",
             message_id: int = 7) -> dict:
    return {"update_id": update_id,
            "callback_query": {"id": cb_id, "data": data, "from": {"id": user_id if user_id is not None else chat_id},
                               "message": {"message_id": message_id, "chat": {"id": chat_id, "type": "private"}}}}
