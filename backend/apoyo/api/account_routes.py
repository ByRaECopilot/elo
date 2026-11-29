"""Borrado de la cuenta propia (`DELETE /api/v1/account`). Solo una cuenta real; la demo no tiene a quién borrarle nada."""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict

from apoyo.ledger import sha256

from .deps import ApiError, SessionCtx, container_of, require_session_csrf

log = logging.getLogger("apoyo.account")
router = APIRouter(prefix="/api/v1")

_IN_FLIGHT_MESSAGE = ("Tienes una operación de dinero que belo todavía no cerró. Espera a que termine (puede tardar unos "
                      "minutos) y vuelve a intentarlo.")


class DeleteAccountBody(BaseModel):
    """La palabra exacta es la guarda mecánica: sin ella no se borra nada, venga de donde venga la petición."""

    model_config = ConfigDict(extra="forbid")
    confirm: Literal["BORRAR"]


@router.delete("/account")
async def delete_account(request: Request, response: Response, body: DeleteAccountBody,
                         ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    c = container_of(request)
    space = c.ledger.space(ctx.space_id)
    if space is None or space["kind"] != "owner":
        raise ApiError(403, "DEMO_NOT_DELETABLE", "La demo no tiene una cuenta que borrar.")
    if c.account is None:
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    c.limiter.hit(f"account-delete:{ctx.space_id}", 5, 3600)
    async with c.guardian.locks.get(ctx.space_id):      # ningún corte ni ejecución del espacio corre mientras se borra
        pending = c.account.in_flight(ctx.space_id)
        if pending:
            raise ApiError(409, "MONEY_IN_FLIGHT", _IN_FLIGHT_MESSAGE, [{"path": "account", "code": p} for p in pending])
        counts = c.account.erase(ctx.space_id)
    c.revocations.revoke(sha256(ctx.token), c.clock())
    response.delete_cookie(c.cookie_name, path="/", secure=c.settings.cookie_secure, httponly=True, samesite="strict")
    log.info("account_deleted rows=%d", sum(counts.values()))
    return {"deleted": True}
