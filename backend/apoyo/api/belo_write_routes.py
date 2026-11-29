"""Permiso de ESCRITURA de belo desde la web («Permitir que Elo opere»). Rutas aparte de las de lectura: otro `state` (con prefijo
propio), otro cliente OAuth, otro almacén (el vínculo de escritura, cifrado con su propia llave) y una compuerta más estricta.

Reutiliza el modo pegar de la conexión de lectura: belo solo vuelve a una dirección loopback, la persona copia la dirección de
la barra y la pega aquí. Ni esa dirección, ni el `code`, ni los tokens llegan al log ni a un mensaje de error: el motivo de un
rechazo es solo un código estable.

Dos modos, el mismo que la lectura. Pegar: belo vuelve a una dirección loopback y la persona la pega (`/paste`). Redirect: belo
vuelve al dominio de Elo (`/api/v1/belo/callback`, que reparte por el prefijo del `state`) y el permiso se guarda solo.

La compuerta (`_gate`): sesión owner, lista de escritura con este email verificado (o `*` con cualquier email verificado), vínculo
de lectura vigente y transferencias o cambios encendidos para este espacio. Cualquier otra cosa es 404.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from apoyo.belo.mcp_link import BeloLink, SiteNotEnabled, StateInvalid
from apoyo.belo.paste import MAX_URL, PasteError, parse_pasted
from apoyo.domain.ports import WriteAccess, WriteScopeRejected

from .belo_routes import _NONCE_MAX_AGE, SITE_NOT_ENABLED, UNAVAILABLE, _nonce_cookie, owner_link
from .deps import ApiError, SessionCtx, container_of, require_session, require_session_csrf

log = logging.getLogger("apoyo.belo_link")
router = APIRouter(prefix="/api/v1/belo/write")

SCOPE_REJECTED = ("belo no concedió exactamente lo que Elo necesita (falta algo, o concedió permisos de más). No guardé nada. "
                  "Pulsa «Permitir que Elo opere» y aprueba solo lo que pide Elo.")
WRITE_STATE_INVALID = ("La conexión que empezaste venció, ya se usó o es de otra sesión. Pulsa «Permitir que Elo opere» y "
                       "vuelve a aprobar.")
WRITE_ACCOUNT_MISMATCH = ("La cuenta de belo que aprobó este permiso no coincide con la cuenta que conectaste para leer, o no pude "
                          "comprobarlo. No guardé nada. Pulsa «Permitir que Elo opere» y aprueba con la misma cuenta de belo.")
WRITE_ACCOUNT_EMPTY = ("Tu cuenta de belo aún no tiene movimientos, así que no puedo comprobar que es la misma que conectaste. "
                       "Haz tu primer depósito o movimiento en belo y vuelve a pulsar «Permitir que Elo opere». No guardé nada.")
WRITE_EXCHANGE_FAILED = "belo no aceptó el código. Pulsa «Permitir que Elo opere», aprueba otra vez y pega la dirección nueva."


def _rate(request: Request, ctx: SessionCtx, bucket: str, limit: int) -> None:
    container_of(request).limiter.hit(f"belo-write-{bucket}:{ctx.space_id}", limit, 600)


def _access(request: Request, ctx: SessionCtx) -> tuple[BeloLink, WriteAccess]:
    link = owner_link(request, ctx)
    access = container_of(request).write_access
    if access is None:
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    return link, access


def _open(link: BeloLink, access: WriteAccess, space_id: str) -> str:
    """Los permisos que se pedirían, o cadena vacía si la compuerta no pasa."""
    if not link.write_permitted(space_id) or not link.is_connected(space_id):
        return ""
    return access.wanted_scope(space_id)


def _gate(request: Request, ctx: SessionCtx) -> tuple[BeloLink, WriteAccess, str]:
    link, access = _access(request, ctx)
    scope = _open(link, access, ctx.space_id)
    if not scope:
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    return link, access, scope


@router.get("/status")
async def status(request: Request, ctx: SessionCtx = Depends(require_session)) -> dict:
    """Lo que la tarjeta necesita para decidir si ofrece el botón y si ya hay permiso. Nunca trae tokens."""
    link, access = _access(request, ctx)
    scope = _open(link, access, ctx.space_id)
    st = access.status(ctx.space_id)
    return {"available": bool(scope), "linked": st["linked"], "expired": st["expired"],
            "scope": st["scope"].split(), "wanted": scope.split(), "enabled": st["enabled"]}


@router.get("/connect")
async def connect(request: Request, response: Response, ctx: SessionCtx = Depends(require_session)) -> dict:
    link, _, scope = _gate(request, ctx)
    _rate(request, ctx, "connect", 10)
    try:
        url, nonce = await link.start_write(ctx.space_id, scope)
    except SiteNotEnabled:
        log.warning("belo_write_connect_failed site_not_enabled")
        raise ApiError(503, "BELO_SITE_NOT_ENABLED", SITE_NOT_ENABLED) from None
    except Exception as exc:  # noqa: BLE001
        log.warning("belo_write_connect_failed %s", type(exc).__name__)
        raise ApiError(502, "BELO_UNAVAILABLE", UNAVAILABLE) from None
    if link.paste_mode:                                  # la vuelta la liga la sesión al pegarla: sin cookie de navegador
        return {"url": url, "mode": "paste", "scope": scope.split()}
    c = container_of(request)
    response.set_cookie(_nonce_cookie(request), nonce, max_age=_NONCE_MAX_AGE, path="/", secure=c.settings.cookie_secure,
                        httponly=True, samesite="lax")
    return {"url": url, "mode": "direct", "scope": scope.split()}


class PasteIn(BaseModel):
    url: str = Field(max_length=MAX_URL)


@router.post("/paste")
async def paste(body: PasteIn, request: Request, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    link, access, _ = _gate(request, ctx)
    if not link.paste_mode:                              # en modo redirect la vuelta llega sola, no se pega
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    _rate(request, ctx, "paste", 10)
    try:
        pasted = parse_pasted(body.url)
    except PasteError as exc:
        log.info("belo_write_paste_rejected %s", exc.code)
        raise ApiError(400, exc.code, exc.message) from None
    try:
        tokens = await link.complete_write(ctx.space_id, pasted.state, pasted.code)
    except StateInvalid:
        log.info("belo_write_paste_rejected state")
        raise ApiError(400, "BELO_WRITE_STATE_INVALID", WRITE_STATE_INVALID) from None
    except Exception as exc:  # noqa: BLE001 — el motivo va al log del servidor (solo el tipo), nunca al cliente
        log.warning("belo_write_paste_failed %s", type(exc).__name__)
        raise ApiError(502, "BELO_WRITE_EXCHANGE_FAILED", WRITE_EXCHANGE_FAILED) from None
    verdict = await link.account_verdict(ctx.space_id, str(tokens.get("access_token") or ""))
    if verdict == "empty":
        log.info("belo_write_account_empty")
        raise ApiError(400, "BELO_WRITE_ACCOUNT_EMPTY", WRITE_ACCOUNT_EMPTY) from None
    if verdict != "same":
        log.warning("belo_write_account_mismatch")
        raise ApiError(400, "BELO_WRITE_ACCOUNT_MISMATCH", WRITE_ACCOUNT_MISMATCH) from None
    try:
        access.save(ctx.space_id, tokens)
    except WriteScopeRejected:
        log.warning("belo_write_scope_rejected")
        raise ApiError(400, "BELO_WRITE_SCOPE_REJECTED", SCOPE_REJECTED) from None
    log.info("belo_write_linked")
    st = access.status(ctx.space_id)
    return {"linked": True, "scope": st["scope"].split()}


@router.post("/revoke")
async def revoke(request: Request, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """Borra el token de escritura de Elo. Quitarlo también en belo es cosa de la persona: la respuesta lo dice. La compuerta es
    más baja que la de conectar a propósito: quitar un permiso nunca debe quedar fuera de alcance."""
    _, access = _access(request, ctx)
    _rate(request, ctx, "revoke", 10)
    had = access.revoke(ctx.space_id)
    log.info("belo_write_revoked had=%s", had)
    return {"linked": False, "had_token": had,
            "also_in_belo": "Elo borró su copia del permiso. Para quitarlo también en belo, entra a tu cuenta de belo y revoca el "
                            "acceso de «Elo» en las aplicaciones conectadas. Si tienes algo esperando tu aprobación en belo, "
                            "recházalo allí."}
