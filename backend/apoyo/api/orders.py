"""Órdenes por chat o voz (api-contract §4): «Pídele algo a Elo» en el panel. Arma el pago y pide el OK; nunca ejecuta.

El OK se da en la tarjeta que ya existe (`POST /approvals/{id}/decision`): esta ruta solo lee la orden y la deja armada.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from .deps import ApiError, SessionCtx, container_of, require_session_csrf
from .presenter import Presenter

router = APIRouter(prefix="/api/v1")

NOT_AN_ORDER = "Eso no parece una orden. Una orden es un pedido puntual, como «Paga 50 dólares a Graciela»."


class OrderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=500)


@router.post("/orders")
async def place_order(request: Request, body: OrderBody, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """Una llamada al modelo. 200 con `kind`: `approval` (queda esperando tu OK; viene la tarjeta en `intent`),
    `proposed` (cuenta propia con belo real: solo propuesta), `blocked` (el guardián la frenó), `new_account` (hay que
    registrar la cuenta; `register` es verdadero), `asked` (falta un dato) o `unavailable`."""
    c = container_of(request)
    if c.orders is None:
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    c.limiter.hit(f"orders:{ctx.session_id}", c.settings.demo_rate_per_10min, 600)
    out = await c.orders.handle(ctx.space_id, body.text)
    intent = None
    if out.intent_id is not None:
        intent = (await Presenter(c).intents_json([out.intent_id], ctx.space_id))[0]
    return {"kind": "asked" if out.kind == "not_order" else out.kind,
            "message": out.text if out.kind != "not_order" else NOT_AN_ORDER,
            "register": out.kind == "new_account", "intent": intent}
