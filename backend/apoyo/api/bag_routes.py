"""Bolsa para Elo (api-contract §4): el monto, el perfil y la frecuencia con que Elo mueve de noche entre las alcancías, y
lo que hizo cada noche. Es una regla del plan: fijarla o quitarla firma una versión nueva del plan. Elo nunca mueve
dinero real: en la demo la noche es simulada y en una cuenta con belo queda una propuesta que se confirma en belo."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from apoyo.bag import BagBlocked, NoMandate
from apoyo.demo import DEMO_BAG
from apoyo.domain import BagRule

from .deps import ApiError, SessionCtx, container_of, require_session, require_session_csrf

router = APIRouter(prefix="/api/v1")
MIN_BAG_MINOR = 100            # USD 1,00: por debajo no hay nada que mover

BLOCKED_TEXT = {
    "kill_switch": "El operador detuvo todos los movimientos: Elo no toca la bolsa.",
    "agent_paused": "Tu agente está en pausa: reanúdalo para que Elo revise la bolsa.",
    "bag_paused": "La bolsa está en pausa: reanúdala para que Elo la revise.",
}


class PauseBagBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paused: bool


def _bag(request: Request):
    bag = container_of(request).bag
    if bag is None:
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    return bag


@router.get("/bag")
async def get_bag(request: Request, ctx: SessionCtx = Depends(require_session)) -> dict:
    return _bag(request).view(ctx.space_id)


@router.put("/bag")
async def put_bag(request: Request, body: BagRule, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """Fija la bolsa: firma una versión nueva del plan con ella."""
    c, bag = container_of(request), _bag(request)
    if body.amount_minor < MIN_BAG_MINOR:
        raise ApiError(422, "VALIDATION_ERROR", "La bolsa debe ser de al menos USD 1.",
                       [{"path": "amount_minor", "code": "too_small"}])
    async with c.guardian.locks.get(ctx.space_id):
        try:
            bag.set_rule(ctx.space_id, body, ctx.session_id)
        except NoMandate:
            raise ApiError(409, "NO_MANDATE", "Primero firma tu plan: la bolsa es parte de él.") from None
    return bag.view(ctx.space_id)


@router.delete("/bag")
async def delete_bag(request: Request, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """Quita la bolsa del plan: Elo deja de revisar las alcancías."""
    c, bag = container_of(request), _bag(request)
    async with c.guardian.locks.get(ctx.space_id):
        try:
            bag.set_rule(ctx.space_id, None, ctx.session_id)
        except NoMandate:
            raise ApiError(409, "NO_MANDATE", "Todavía no hay un plan firmado.") from None
    return bag.view(ctx.space_id)


@router.post("/bag/pause")
async def pause_bag(request: Request, body: PauseBagBody, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """Pausa o reanuda solo la bolsa (la pausa del agente y el kill switch global también la detienen)."""
    bag = _bag(request)
    bag.set_paused(ctx.space_id, body.paused)
    return bag.view(ctx.space_id)


@router.post("/demo/bag-night")
async def demo_bag_night(request: Request, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """«Simular noche de Elo»: corre la noche en el acto sobre las alcancías simuladas. Solo la demo; sin bolsa firma la de
    ejemplo (USD 100, perfil moderado). Devuelve la noche y, si hubo algo que contar, el reporte de la mañana."""
    c, bag = container_of(request), _bag(request)
    c.limiter.hit(f"demo:{ctx.session_id}", c.settings.demo_rate_per_10min, 600)
    if not bag.simulated(ctx.space_id):
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    try:
        async with c.guardian.locks.get(ctx.space_id):
            done = await bag.simulate_night(ctx.space_id, ctx.session_id, DEMO_BAG)
    except BagBlocked as exc:
        raise ApiError(409, "BAG_BLOCKED", BLOCKED_TEXT[exc.reason]) from None
    return {**done, "bag": bag.view(ctx.space_id)}
