"""Mover el ahorro a una alcancía real (ADR-0002). Solo la web firma: sesión + `Origin` + CSRF en todo POST.

Existen únicamente para el espacio `owner` habilitado (`VAULT_MOVES_SPACE_ID`); la demo y cualquier otro espacio reciben
404, igual que con el flag apagado. La API solo conoce el puerto de `apoyo.vault_contract`: nunca importa el escritor.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from apoyo.vault_contract import VaultMoveError, VaultMovesPort

from .deps import ApiError, SessionCtx, container_of, require_session, require_session_csrf

router = APIRouter(prefix="/api/v1/vault-moves")


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PinBody(_Body):
    vault_ref: str = Field(min_length=1, max_length=128)


class ProposeBody(_Body):
    source_intent_id: str = Field(min_length=1, max_length=64)


class DecisionBody(_Body):
    decision: Literal["approve", "reject"]
    proposal_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class CodeBody(_Body):
    code: str = Field(pattern=r"^[0-9]{4,10}$", max_length=10)


def _port(request: Request, ctx: SessionCtx) -> VaultMovesPort:
    """El servicio, solo si el flag está prendido y el espacio es el `owner` habilitado; si no, 404."""
    c = container_of(request)
    space = c.ledger.space(ctx.space_id)
    vm = c.vault_moves
    if vm is None or space is None or not vm.enabled_for(ctx.space_id, space["kind"]):
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    return vm


def _err(exc: VaultMoveError) -> ApiError:
    details = [{"code": c} for c in exc.codes] or None
    return ApiError(exc.status, exc.code, exc.message, details)


def _json(obj):
    """Dataclass -> JSON. Los montos viajan en centavos enteros (`*_minor`)."""
    return asdict(obj)


@router.get("")
async def overview(request: Request, ctx: SessionCtx = Depends(require_session)) -> dict:
    vm = _port(request, ctx)
    try:
        return _json(await vm.overview(ctx.space_id))
    except VaultMoveError as exc:
        raise _err(exc) from None


@router.get("/vaults")
async def vaults(request: Request, ctx: SessionCtx = Depends(require_session)) -> dict:
    vm = _port(request, ctx)
    container_of(request).limiter.hit(f"vault-vaults:{ctx.space_id}", 30, 600)
    try:
        return {"vaults": [_json(v) for v in await vm.list_vaults(ctx.space_id)]}
    except VaultMoveError as exc:
        raise _err(exc) from None


@router.post("/vaults/pin")
async def pin(body: PinBody, request: Request, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    vm = _port(request, ctx)
    try:
        return {"vaults": [_json(v) for v in await vm.pin_vault(ctx.space_id, body.vault_ref, ctx.session_id)]}
    except VaultMoveError as exc:
        raise _err(exc) from None


@router.post("")
async def propose(body: ProposeBody, request: Request, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    vm = _port(request, ctx)
    container_of(request).limiter.hit(f"vault-propose:{ctx.space_id}", 20, 600)
    try:
        return _json(await vm.propose(ctx.space_id, body.source_intent_id))
    except VaultMoveError as exc:
        raise _err(exc) from None


@router.post("/{move_id}/decision")
async def decision(move_id: str, body: DecisionBody, request: Request,
                   ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    vm = _port(request, ctx)
    try:
        return _json(await vm.decide(ctx.space_id, move_id, body.decision, body.proposal_sha256, ctx.session_id))
    except VaultMoveError as exc:
        raise _err(exc) from None


@router.post("/{move_id}/code")
async def code(move_id: str, body: CodeBody, request: Request, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    vm = _port(request, ctx)
    container_of(request).limiter.hit(f"vault-code:{ctx.space_id}", 10, 600)
    try:
        return _json(await vm.submit_code(ctx.space_id, move_id, body.code))
    except VaultMoveError as exc:
        raise _err(exc) from None


@router.get("/{move_id}")
async def get_move(move_id: str, request: Request, ctx: SessionCtx = Depends(require_session)) -> dict:
    vm = _port(request, ctx)
    try:
        return _json(await vm.get(ctx.space_id, move_id))
    except VaultMoveError as exc:
        raise _err(exc) from None
