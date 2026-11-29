"""Rutas de Telegram: los dos links de invitación (sesión + CSRF) y el webhook (sin sesión: lo autentica el secreto
del encabezado). La API no importa `apoyo.telegram`: recibe el bot y el emisor de links por el `Container`."""

from __future__ import annotations

import hmac
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request

from apoyo.domain import parse_iso
from apoyo.domain.ports import InviteLimitReached, TelegramDisabled

from .deps import ApiError, SessionCtx, container_of, require_session_csrf

log = logging.getLogger("apoyo.telegram")

router = APIRouter(prefix="/api/v1")
webhook_router = APIRouter()

WEBHOOK_PATH = "/api/telegram/webhook"
SECRET_HEADER = "x-telegram-bot-api-secret-token"
_WEEKDAYS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
_MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def local_label(dt: datetime, timezone: str) -> str:
    """«vie 28-nov 18:00» en la zona del espacio."""
    d = dt.astimezone(ZoneInfo(timezone))
    return f"{_WEEKDAYS[d.weekday()]} {d.day:02d}-{_MONTHS[d.month - 1]} {d:%H:%M}"


def _invite_json(c, space_id: str, url: str, expires_at: str) -> dict:
    tz = c.ledger.space(space_id)["timezone"]
    return {"url": url, "expires_at": expires_at, "expires_local": local_label(parse_iso(expires_at), tz)}


def _issue(request: Request, ctx: SessionCtx, *, role: str, beneficiary_id: str | None) -> dict:
    c = container_of(request)
    c.limiter.hit(f"invite:{ctx.session_id}", 10, 3600)
    try:
        url, expires_at = c.invites.issue(ctx.space_id, role=role, beneficiary_id=beneficiary_id,
                                          session_id=ctx.session_id)
    except InviteLimitReached:
        raise ApiError(429, "INVITE_LIMIT", "Llegaste al tope de invitaciones de este espacio.") from None
    except TelegramDisabled:
        raise ApiError(409, "TELEGRAM_DISABLED", "Telegram no está activo en este momento.") from None
    return _invite_json(c, ctx.space_id, url, expires_at)


@router.post("/telegram/owner-invite")
async def owner_invite(request: Request, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    return _issue(request, ctx, role="owner", beneficiary_id=None)


@router.post("/telegram/disconnect")
async def disconnect(request: Request, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """Desvincula el Telegram de la dueña de ESTE espacio. Idempotente: sin vínculo responde igual."""
    c = container_of(request)
    space = c.ledger.space(ctx.space_id)
    if space is None or space["kind"] != "owner":
        raise ApiError(403, "DEMO_NOT_DISCONNECTABLE", "La demo no puede desconectar Telegram.")
    c.limiter.hit(f"telegram-disconnect:{ctx.space_id}", 10, 3600)
    done = c.ledger.telegram.unlink_owner(space_id=ctx.space_id, session_id=ctx.session_id, now=c.clock())
    log.info("telegram_owner_unlinked done=%s", done)
    return {"connected": False}


@router.post("/beneficiaries/{beneficiary_id}/telegram-invite")
async def beneficiary_invite(request: Request, beneficiary_id: str,
                             ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    c = container_of(request)
    b = c.ledger.beneficiary(beneficiary_id)
    if b is None or b["space_id"] != ctx.space_id:
        raise ApiError(404, "NOT_FOUND", "No encontrado.")  # nunca 403: un id de otro espacio no existe
    return _issue(request, ctx, role="beneficiary", beneficiary_id=beneficiary_id)


@webhook_router.post(WEBHOOK_PATH)
async def telegram_webhook(request: Request) -> dict:
    """Autentica por secreto (404 si falla o si el modo no es webhook), acota el cuerpo y entrega el update al bot.
    Siempre 200 una vez autenticado: un 4xx/5xx haría que Telegram reintente el mismo update sin fin."""
    c = container_of(request)
    sent = request.headers.get(SECRET_HEADER, "")
    expected = c.settings.telegram_webhook_secret
    if c.settings.telegram_mode != "webhook" or not expected or not hmac.compare_digest(
            sent.encode("utf-8"), expected.encode("utf-8")):
        raise ApiError(404, "NOT_FOUND", "No encontrado.")
    limit = c.settings.telegram_max_update_bytes
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > limit:
        log.warning("telegram_update_too_large bytes=%s", length)
        return {"ok": True}
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:  # chunked: sin Content-Length no hay otra forma de saberlo
            log.warning("telegram_update_too_large bytes>%d", limit)
            return {"ok": True}
    try:
        update = json.loads(bytes(body))
    except ValueError:
        log.warning("telegram_update_invalid_json")
        return {"ok": True}
    if isinstance(update, dict) and c.telegram_updates is not None:
        await c.telegram_updates.handle_update(update)
    return {"ok": True}
