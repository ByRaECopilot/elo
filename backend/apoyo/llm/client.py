"""Cliente LLM (api-contract §5.3): DeepSeek por API compatible con OpenAI, detrás de una interfaz.

Solo existen DeepSeekClient y DisabledLLM; no hay proveedor alternativo. `complete_json` nunca lanza:
cualquier fallo es un `LlmResult` con `ok=False`. Este módulo no importa nada que mueva dinero.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Generic, Literal, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from apoyo.config import Settings

T = TypeVar("T", bound=BaseModel)
LlmPurpose = Literal["choose_option", "phrase", "draft_mandate", "classify_message", "interpret_order", "categorize_expense", "healthcheck"]
LlmOutcome = Literal["ok", "invalid_output", "error", "timeout", "budget_exceeded", "disabled"]
log = logging.getLogger("apoyo.llm")


@dataclass(frozen=True)
class LlmResult(Generic[T]):
    ok: bool
    value: T | None
    outcome: LlmOutcome
    llm_call_id: str
    error_type: str | None = None


class LLMClient(Protocol):
    async def complete_json(self, *, purpose: LlmPurpose, space_id: str | None, system: str, user: str,
                            schema: type[T], timeout_s: float) -> LlmResult[T]: ...

    def status(self) -> Literal["ok", "degraded", "disabled"]: ...


def _problems(exc: Exception) -> str:
    """Dónde y por qué falló la validación, sin los valores: lo que dijo la persona o el modelo no va al registro."""
    if isinstance(exc, ValidationError):
        return ";".join(f"{'.'.join(str(p) for p in e['loc'])}:{e['type']}" for e in exc.errors()[:8])
    return type(exc).__name__


def _result(outcome: LlmOutcome, value: Any = None, error_type: str | None = None) -> LlmResult:
    return LlmResult(outcome == "ok", value, outcome, uuid.uuid4().hex, error_type)


class DisabledLLM:
    """Sin key o `llm_enabled=false`: siempre `disabled`; el producto sigue con plantillas y formularios."""

    async def complete_json(self, *, purpose, space_id, system, user, schema, timeout_s) -> LlmResult:
        return _result("disabled")

    def status(self) -> Literal["ok", "degraded", "disabled"]:
        return "disabled"


# espacio -> (tipo, hash de la IP que lo creó); None si no existe
SpaceInfo = Callable[[str], tuple[str, str | None] | None]


class DeepSeekClient:
    """Presupuesto diario en memoria con tres topes: por espacio, por IP de creación (solo espacios demo) y global.
    Una parte del global está reservada a los espacios `owner`: la demo no puede gastarla."""

    def __init__(self, settings: Settings, api_key: str, openai_client: Any | None = None,
                 clock: Callable[[], datetime] | None = None, space_info: SpaceInfo | None = None) -> None:
        self.settings = settings
        self.space_info = space_info      # sin él (pruebas, uso sin registro) todo espacio cuenta como `owner`
        self._clock = clock or (lambda: datetime.now(UTC))
        if openai_client is None:
            from openai import AsyncOpenAI

            openai_client = AsyncOpenAI(base_url=settings.llm_base_url, api_key=api_key)
        self._client = openai_client
        self._last: LlmOutcome | None = None
        self.served_model: str | None = None   # `response.model`: puede diferir del pedido (deepseek-chat -> deepseek-flash)
        self._day = ""
        self._global = 0
        self._per_space: dict[str, int] = defaultdict(int)
        self._per_ip: dict[str, int] = defaultdict(int)

    def status(self) -> Literal["ok", "degraded", "disabled"]:
        return "ok" if self._last in (None, "ok") else "degraded"

    def _budget_ok(self, space_id: str | None) -> bool:
        day = self._clock().strftime("%Y-%m-%d")
        if day != self._day:
            self._day, self._global = day, 0
            self._per_space, self._per_ip = defaultdict(int), defaultdict(int)
        s = self.settings
        demo_ip: str | None = None
        is_demo = False
        if space_id and self.space_info is not None:
            info = self.space_info(space_id)
            is_demo = info is None or info[0] != "owner"        # lo que no es de una cuenta propia cuenta como demo
            demo_ip = info[1] if info and is_demo else None
        ceiling = s.llm_daily_call_cap - (s.llm_owner_reserve if is_demo else 0)
        if self._global >= ceiling:
            return False
        if space_id and self._per_space[space_id] >= s.llm_space_daily_call_cap:
            return False
        if demo_ip and self._per_ip[demo_ip] >= s.llm_demo_ip_daily_call_cap:
            return False
        self._global += 1
        if space_id:
            self._per_space[space_id] += 1
        if demo_ip:
            self._per_ip[demo_ip] += 1
        return True

    async def complete_json(self, *, purpose: LlmPurpose, space_id: str | None, system: str, user: str,
                            schema: type[T], timeout_s: float) -> LlmResult[T]:
        if not self._budget_ok(space_id):
            self._last = "budget_exceeded"
            return _result("budget_exceeded")
        try:
            resp = await asyncio.wait_for(
                self._client.chat.completions.create(
                    model=self.settings.llm_model,
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                    response_format={"type": "json_object"},
                    timeout=timeout_s,
                ),
                timeout_s,
            )
            text = resp.choices[0].message.content or ""
            served = getattr(resp, "model", None)
            if isinstance(served, str) and served:
                self.served_model = served
            log.info("llm_call purpose=%s requested_model=%s served_model=%s", purpose, self.settings.llm_model,
                     self.served_model)
        except (asyncio.TimeoutError, TimeoutError):
            self._last = "timeout"
            return _result("timeout", error_type="TimeoutError")
        except Exception as exc:  # el tipo queda en el resultado; el mensaje puede traer datos, no se registra
            log.warning("llm_call_failed purpose=%s type=%s", purpose, type(exc).__name__)
            self._last = "error"
            return _result("error", error_type=type(exc).__name__)
        try:
            value = schema.model_validate_json(text)
        except (ValidationError, ValueError) as exc:
            self._last = "invalid_output"
            log.warning("llm_invalid_output purpose=%s served_model=%s problems=%s", purpose, self.served_model,
                        _problems(exc))
            return _result("invalid_output", error_type=type(exc).__name__)
        self._last = "ok"
        return _result("ok", value)


def build_llm(settings: Settings) -> LLMClient:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not settings.llm_enabled or not key:
        return DisabledLLM()
    return DeepSeekClient(settings, key)
