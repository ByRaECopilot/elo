"""Beneficiarios, destinos y palabra secreta (api-contract §4, F-13).

La palabra viaja solo en el cuerpo de estas rutas: no se registra, no se devuelve y no se pasa a nadie más que al
servicio de verificación, que guarda su hash.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints

from apoyo.domain import parse_iso
from apoyo.domain.ports import TelegramDisabled
from apoyo.domain.types import NotFound
from apoyo.verification import (
    DestinationAlreadyVerified,
    DestinationExists,
    DestinationInvalid,
    DestinationNotFound,
    normalize_address,
)

from .deps import ApiError, Container, SessionCtx, container_of, require_session_csrf
from .presenter import Presenter

router = APIRouter(prefix="/api/v1")

Text60 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Word = Annotated[str, Field(max_length=256)]     # tope del cuerpo; la validez (4..64 normalizados) la decide el servicio

_WEEKDAYS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
_MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BeneficiaryBody(_Body):
    display_name: Text60
    relationship: Text60


class DestinationBody(_Body):
    beneficiary_id: str | None = Field(default=None, max_length=64)
    kind: Literal["phone", "belo_tag", "bank_account", "biller", "own_goal"]
    address: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    secret_word: Word | None = None
    secret_shared_by_call: StrictBool = False
    replaces_destination_id: str | None = Field(default=None, max_length=64)


class SecretBody(_Body):
    secret_word: Word
    secret_shared_by_call: StrictBool


class ReplyBody(_Body):
    destination_id: str = Field(min_length=1, max_length=64)
    word: Word


def _local_label(dt: datetime, timezone: str) -> str:
    """«vie 28-nov 18:00» en la zona del espacio."""
    local = dt.astimezone(ZoneInfo(timezone))
    return f"{_WEEKDAYS[local.weekday()]} {local.day}-{_MONTHS[local.month - 1]} {local:%H:%M}"


def _invite_for(c: Container, ctx: SessionCtx, destination_row) -> dict | None:
    """Link del bot para el familiar, solo si la cuenta espera la palabra, él aún no tiene chat y Telegram está activo."""
    bid = destination_row["beneficiary_id"]
    if bid is None or c.invites.is_linked(ctx.space_id, bid):
        return None
    try:
        url, expires_at = c.invites.issue(ctx.space_id, role="beneficiary", beneficiary_id=bid,
                                          session_id=ctx.session_id)
    except TelegramDisabled:
        return None
    tz = c.ledger.space(ctx.space_id)["timezone"]
    return {"url": url, "expires_at": expires_at, "expires_local": _local_label(parse_iso(expires_at), tz)}


def _instructions(c: Container, ctx: SessionCtx, destination_row, invite: dict | None) -> str:
    bid = destination_row["beneficiary_id"]
    if bid is None:
        return "Es un pago tuyo: no necesita palabra secreta."
    name = c.ledger.beneficiary(bid)["display_name"]
    call = f"Llama a {name} y dile la palabra. No la mandes por mensaje."
    if invite is not None:
        return f"{call} Después pásale este link para que la confirme."
    if c.invites.is_linked(ctx.space_id, bid):
        return f"{call} Ya le pregunté por Telegram: solo tiene que responderla."
    return call


def _destination_response(c: Container, ctx: SessionCtx, destination_id: str) -> dict:
    row = c.ledger.destination(destination_id)
    invite = _invite_for(c, ctx, row) if row["requires_verification"] else None
    return {"destination": Presenter(c).dest_json(row), "invite": invite,
            "instructions": _instructions(c, ctx, row, invite)}


def _invalid(exc: DestinationInvalid) -> ApiError:
    return ApiError(422, "DESTINATION_INVALID", "No puedo registrar esa cuenta con esos datos.", exc.details)


def _own_destination(c: Container, ctx: SessionCtx, destination_id: str):
    row = c.ledger.destination(destination_id)
    if row is None or row["space_id"] != ctx.space_id:
        raise NotFound("cuenta inexistente")        # 404 también si es de otro espacio
    return row


@router.post("/beneficiaries")
async def create_beneficiary(request: Request, body: BeneficiaryBody,
                             ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    c = container_of(request)
    bid = c.ledger.add_beneficiary(ctx.space_id, body.display_name, body.relationship, c.clock())
    return Presenter(c).beneficiary_json(ctx.space_id, c.ledger.beneficiary(bid))


@router.post("/destinations")
async def create_destination(request: Request, body: DestinationBody,
                             ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    c = container_of(request)
    if not normalize_address(body.kind, body.address):
        raise ApiError(422, "VALIDATION_ERROR", "Hay datos inválidos en la solicitud.",
                       [{"path": "address", "code": "invalid"}])
    try:
        reg = await c.verification.register_destination(
            ctx.space_id, ctx.session_id, beneficiary_id=body.beneficiary_id, kind=body.kind, address=body.address,
            label=body.label, word=body.secret_word, shared_by_call=body.secret_shared_by_call,
            replaces_destination_id=body.replaces_destination_id)
    except DestinationInvalid as exc:
        raise _invalid(exc) from None
    except DestinationExists:
        raise ApiError(409, "DESTINATION_EXISTS", "Ya tienes una cuenta vigente con esa dirección.") from None
    return _destination_response(c, ctx, reg.destination_id)


@router.post("/destinations/{destination_id}/secret")
async def open_secret_round(request: Request, destination_id: str, body: SecretBody,
                            ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    c = container_of(request)
    _own_destination(c, ctx, destination_id)
    try:
        await c.verification.open_round(ctx.space_id, destination_id, body.secret_word, ctx.session_id,
                                        shared_by_call=body.secret_shared_by_call)
    except DestinationNotFound:
        raise NotFound("esa cuenta ya la reemplazó otra") from None
    except DestinationInvalid as exc:               # incluye SecretNotAllowed
        raise _invalid(exc) from None
    except DestinationAlreadyVerified:
        raise ApiError(409, "DESTINATION_ALREADY_VERIFIED", "Esa cuenta ya está confirmada.") from None
    return _destination_response(c, ctx, destination_id)


@router.post("/demo/beneficiary-reply")
async def beneficiary_reply(request: Request, body: ReplyBody,
                            ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """Lo que el familiar escribiría al bot, para la demo: mismo servicio, canal `demo`. Solo con proveedor simulado."""
    from . import _demo_rate_limit
    c = container_of(request)
    _demo_rate_limit(c, ctx)
    if c.reader.provider != "simulated":
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    row = _own_destination(c, ctx, body.destination_id)
    result = await c.verification.attempt(ctx.space_id, row["id"], body.word, channel="demo", telegram_link_id=None)
    return {"result": result, "destination": Presenter(c).dest_json(c.ledger.destination(row["id"]))}

