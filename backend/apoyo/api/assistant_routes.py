"""«Asistente activo» (api-contract §4): el interruptor por espacio que deja al corte ejecutar con belo real. Apagado por
defecto. Encenderlo mueve dinero de verdad en los cortes siguientes, así que exige la aceptación escrita («Acepto transferir
XXX USDT a otras cuentas», con el total mensual del plan que calcula el servidor) y que las transferencias estén
habilitadas para el espacio. Apagarlo no pide nada."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from apoyo.assistant import CURRENCY, accept_text_for, text_matches

from .deps import ApiError, Container, SessionCtx, container_of, require_session, require_session_csrf

router = APIRouter(prefix="/api/v1")


class AssistantBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: StrictBool
    accept_text: str | None = Field(default=None, max_length=200)


def _service(c: Container):
    if c.assistant is None:
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    return c.assistant


def _available(c: Container, space_id: str) -> bool:
    """¿Este espacio podría ejecutar? Datos reales de belo y transferencias habilitadas (bandera, vínculo y permiso)."""
    return (c.real is not None and c.real.active(space_id) and c.transfers is not None and c.transfers.routes(space_id))


async def _view(c: Container, space_id: str) -> dict:
    total = await c.pipeline.plan_month_total(space_id)
    return {"active": _service(c).is_active(space_id), "available": _available(c, space_id),
            "plan_total": None if total is None else {"amount_minor": total, "currency": CURRENCY},
            "accept_text": None if total is None else accept_text_for(total)}


@router.get("/assistant")
async def get_assistant(request: Request, ctx: SessionCtx = Depends(require_session)) -> dict:
    return await _view(container_of(request), ctx.space_id)


@router.put("/assistant")
async def put_assistant(request: Request, body: AssistantBody, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    c = container_of(request)
    service = _service(c)
    if c.ledger.space(ctx.space_id)["kind"] != "owner":
        raise ApiError(403, "NOT_OWNER", "El asistente activo es solo para tu cuenta real.")
    if c.ledger.latest_mandate(ctx.space_id) is None:
        raise ApiError(409, "NO_MANDATE", "Primero firma tu plan.")
    async with c.guardian.locks.get(ctx.space_id):          # no cambia a mitad de un corte
        now = c.clock()
        if not body.active:
            service.disable(ctx.space_id, ctx.session_id, now)
        elif service.is_active(ctx.space_id):
            pass                                            # ya estaba encendido: nada que aceptar de nuevo
        else:
            if not _available(c, ctx.space_id):
                raise ApiError(409, "ASSISTANT_UNAVAILABLE",
                               "Las transferencias no están habilitadas para tu cuenta. No puedo activar el asistente.")
            total = await c.pipeline.plan_month_total(ctx.space_id)
            if total is None:
                raise ApiError(503, "PLAN_TOTAL_UNAVAILABLE", "No pude calcular el total de tu plan ahora. Intenta de nuevo.")
            if not text_matches(body.accept_text, total):
                raise ApiError(422, "ACCEPT_REQUIRED", "Escribe el texto de aceptación tal cual para activar el asistente.",
                               [{"path": "accept_text", "code": "ACCEPT_MISMATCH", "expected": accept_text_for(total),
                                 "total": {"amount_minor": total, "currency": CURRENCY}}])
            service.enable(ctx.space_id, body.accept_text or "", total, ctx.session_id, now)
    return await _view(c, ctx.space_id)
