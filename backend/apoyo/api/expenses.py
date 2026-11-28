"""Gastos (api-contract §4): lo pagado con belo, categorizado por el agente. La persona corrige la categoría o deja
un detalle; no hay alta manual. Un gasto no mueve dinero."""

from __future__ import annotations

import re
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from apoyo.belo import CardDeclined
from apoyo.demo import DEMO_CARD_CURRENCY, DEMO_CARD_PURCHASES
from apoyo.domain import Money, business_month
from apoyo.domain.expenses import CATEGORIES
from apoyo.expenses import KEEP

from .deps import ApiError, SessionCtx, container_of, require_session, require_session_csrf
from .presenter import Presenter
from .expense_view import breakdown, categories_json, expense_json, total_usd

router = APIRouter(prefix="/api/v1")
CardPurchase = Literal["next"]


class LabelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: Literal[CATEGORIES] | None = None            # type: ignore[valid-type]
    note: str | None = Field(default=None, max_length=200)   # null o vacío = quitar el detalle


@router.get("/expenses")
async def list_expenses(request: Request, month: str | None = None, ctx: SessionCtx = Depends(require_session)) -> dict:
    c = container_of(request)
    tz = c.ledger.space(ctx.space_id)["timezone"]
    if month is None:
        month = business_month(c.clock(), tz)
    elif not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise ApiError(422, "VALIDATION_ERROR", "El mes debe ser YYYY-MM.", [{"path": "month", "code": "invalid"}])
    await Presenter(c).refresh_real(ctx.space_id)
    rows = c.ledger.expenses.month(ctx.space_id, month, tz)
    return {"month": month, "expenses": [expense_json(r, tz) for r in rows], "total": Money(total_usd(rows), "USD").to_dict(),
            "by_category": breakdown(rows), "categories": categories_json()}


@router.post("/expenses/{movement_id}/label")
async def label_expense(request: Request, movement_id: str, body: LabelBody,
                        ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """Cambia la categoría y/o el detalle de un pago propio. Lo que no viene en el cuerpo no se toca."""
    c = container_of(request)
    note = body.note if "note" in body.model_fields_set else KEEP
    row = c.expenses.relabel(ctx.space_id, movement_id, category=body.category, note=note, channel="web",
                             session_id=ctx.session_id)
    return expense_json(row, c.ledger.space(ctx.space_id)["timezone"])


@router.post("/demo/card-purchase")
async def demo_card_purchase(request: Request, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """«Simular compra con la tarjeta»: el simulador de belo muestra un pago nuevo en la actividad de la cuenta (uno
    más de la lista de la demo) y el agente lo categoriza en el acto. Necesita saldo, como una tarjeta de verdad."""
    c = container_of(request)
    c.limiter.hit(f"demo:{ctx.session_id}", c.settings.demo_rate_per_10min, 600)
    if c.controls is None or c.reader.provider != "simulated" or (c.real is not None and c.real.active(ctx.space_id)):
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    n = c.ledger.expenses.count_with_prefix(ctx.space_id, f"card-{ctx.space_id}-")
    merchant, amount = DEMO_CARD_PURCHASES[n % len(DEMO_CARD_PURCHASES)]
    usd, _, _ = await c.expenses.quote_usd(DEMO_CARD_CURRENCY, amount)
    try:
        await c.controls.inject_card_purchase(ctx.space_id, merchant=merchant, amount_minor=amount,
                                              currency=DEMO_CARD_CURRENCY, usd_debit_minor=usd,
                                              client_request_id=f"{n + 1}")
    except CardDeclined:
        raise ApiError(409, "CARD_DECLINED", "La tarjeta simulada no tiene saldo: simula primero un cobro.") from None
    await c.pipeline.observer.sync(ctx.space_id)
    new = await c.expenses.ingest(ctx.space_id)
    tz = c.ledger.space(ctx.space_id)["timezone"]
    return {"expenses": [expense_json(r, tz) for r in (c.ledger.expenses.get(i) for i in new) if r is not None]}
