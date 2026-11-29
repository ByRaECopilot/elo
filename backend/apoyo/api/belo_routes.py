"""Conexión de solo lectura con belo (MCP) para espacios `owner`. En la demo estas rutas responden 404: no existen.

El callback llega desde otro sitio (belo) y la cookie de sesión es SameSite=Strict, así que no la trae: lo liga al
espacio el `state` guardado en el servidor, y a este navegador una cookie propia (SameSite=Lax) que se creó al
pedir la conexión. Sin las dos cosas el code no se canjea.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from apoyo.belo.mcp_link import READ_ONLY_SCOPE, WRITE_STATE_PREFIX, BeloLink, BeloLinkError, PermissionMissing, ReauthRequired, SiteNotEnabled, StateInvalid
from apoyo.belo.paste import MAX_URL, PasteError, parse_pasted
from apoyo.belo.real import RealBelo
from apoyo.domain.ports import WriteScopeRejected

from .deps import ApiError, SessionCtx, container_of, require_session, require_session_csrf

log = logging.getLogger("apoyo.belo_link")
router = APIRouter(prefix="/api/v1/belo")

UNAVAILABLE = "No pude leer tu belo ahora."
SITE_NOT_ENABLED = ("belo todavía no aprobó este sitio para conectarse directo. Prueba todo con la demo de Lucía "
                    "mientras tanto.")
PASTE_STATE_INVALID = ("La conexión que empezaste venció, ya se usó o es de otra sesión. Pulsa «Conectar belo» y "
                       "vuelve a aprobar.")
PASTE_EXCHANGE_FAILED = "belo no aceptó el código. Pulsa «Conectar belo», aprueba otra vez y pega la dirección nueva."
_NONCE_MAX_AGE = 600
_DONE = "/?belo={}#/panel"
_WRITE_DONE = "/?belo=write_{}#/panel"
_REF_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,120}$")
_SEARCH_MAX = 60


def _nonce_cookie(request: Request) -> str:
    return "__Host-elo_belo" if container_of(request).settings.cookie_secure else "elo_belo"


def owner_link(request: Request, ctx: SessionCtx) -> BeloLink:
    """El servicio, solo si la función está encendida y el espacio es `owner`; en cualquier otro caso, 404."""
    c = container_of(request)
    space = c.ledger.space(ctx.space_id)
    if c.belo_link is None or space is None or space["kind"] != "owner":
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    return c.belo_link


def _rate(request: Request, ctx: SessionCtx, bucket: str, limit: int) -> None:
    container_of(request).limiter.hit(f"belo-{bucket}:{ctx.space_id}", limit, 600)


@router.get("/connect")
async def connect(request: Request, response: Response, ctx: SessionCtx = Depends(require_session)) -> dict:
    link = owner_link(request, ctx)
    if link.paste_mode and not link.paste_permitted(ctx.space_id):     # fuera de la lista: como un sitio no habilitado
        log.info("belo_connect_failed paste_not_permitted")
        raise ApiError(503, "BELO_SITE_NOT_ENABLED", SITE_NOT_ENABLED)
    _rate(request, ctx, "connect", 10)
    try:
        url, nonce = await link.start(ctx.space_id)
    except SiteNotEnabled:
        log.warning("belo_connect_failed site_not_enabled")
        raise ApiError(503, "BELO_SITE_NOT_ENABLED", SITE_NOT_ENABLED) from None
    except Exception as exc:  # noqa: BLE001
        log.warning("belo_connect_failed %s", type(exc).__name__)
        raise ApiError(502, "BELO_UNAVAILABLE", UNAVAILABLE) from None
    if link.paste_mode:                                  # la vuelta la liga la sesión al pegarla: sin cookie de navegador
        return {"url": url, "mode": "paste", "read_only": READ_ONLY_SCOPE}
    c = container_of(request)
    response.set_cookie(_nonce_cookie(request), nonce, max_age=_NONCE_MAX_AGE, path="/", secure=c.settings.cookie_secure,
                        httponly=True, samesite="lax")
    return {"url": url, "mode": "direct", "read_only": READ_ONLY_SCOPE}


class PasteIn(BaseModel):
    url: str = Field(max_length=MAX_URL)


@router.post("/paste")
async def paste(body: PasteIn, request: Request, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """Vincula la cuenta con la dirección de vuelta que la persona copió de belo. Ni la dirección, ni el code, ni los
    tokens llegan al log ni a un mensaje de error: el motivo del rechazo es solo un código estable."""
    link = owner_link(request, ctx)
    if not link.paste_mode or not link.paste_permitted(ctx.space_id):
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    _rate(request, ctx, "paste", 10)
    try:
        pasted = parse_pasted(body.url)
    except PasteError as exc:
        log.info("belo_paste_rejected %s", exc.code)
        raise ApiError(400, exc.code, exc.message) from None
    try:
        await link.complete_pasted(ctx.space_id, pasted.state, pasted.code)
    except StateInvalid:
        log.info("belo_paste_rejected state")
        raise ApiError(400, "BELO_PASTE_STATE_INVALID", PASTE_STATE_INVALID) from None
    except Exception as exc:  # noqa: BLE001 — el motivo va al log del servidor (solo el tipo), nunca al cliente
        log.warning("belo_paste_failed %s", type(exc).__name__)
        raise ApiError(502, "BELO_PASTE_EXCHANGE_FAILED", PASTE_EXCHANGE_FAILED) from None
    log.info("belo_connected")
    return {"connected": True}


@router.get("/callback")
async def callback(request: Request, code: str = "", state: str = "", error: str = "") -> RedirectResponse:
    c = container_of(request)
    link = c.belo_link
    if link is None:
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    ok = False
    nonce = request.cookies.get(_nonce_cookie(request), "")
    if state.startswith(WRITE_STATE_PREFIX):
        return await _write_callback(request, code, state, nonce, error)
    if code and state and nonce and not error and len(code) <= 2048 and len(state) <= 256:
        try:
            space_id = await link.complete(state, nonce, code)
            row = c.ledger.space(space_id)
            if row is None or row["kind"] != "owner":
                link.disconnect(space_id)
                raise BeloLinkError("el espacio ya no es owner")
            ok = True
            log.info("belo_connected")
        except Exception as exc:  # noqa: BLE001 — el motivo va al log del servidor, nunca a la URL ni al usuario
            log.warning("belo_callback_failed %s", type(exc).__name__)
    else:
        log.info("belo_callback_rejected has_code=%s has_state=%s has_nonce=%s error=%s", bool(code), bool(state),
                 bool(nonce), bool(error))
    redirect = RedirectResponse(_DONE.format("ok" if ok else "error"), status_code=303)
    redirect.delete_cookie(_nonce_cookie(request), path="/", secure=c.settings.cookie_secure, httponly=True, samesite="lax")
    return redirect


async def _write_callback(request: Request, code: str, state: str, nonce: str, error: str) -> RedirectResponse:
    """La vuelta del permiso de ESCRITURA en modo redirect, por la misma dirección que la lectura (la que belo aprobó). El
    `state` (prefijo propio, un solo uso, 5 min) y la cookie de este navegador atan la vuelta a la persona que la pidió; como la
    cookie de sesión no viaja, la compuerta se vuelve a comprobar con el espacio guardado ANTES de canjear el code."""
    c = container_of(request)
    link, access, ok = c.belo_link, c.write_access, False
    if (link is not None and access is not None and not link.paste_mode and code and nonce and not error
            and len(code) <= 2048 and len(state) <= 256):
        try:
            pending = link.take_write_pending(state, nonce)
            sid = pending.space_id
            row = c.ledger.space(sid)
            wanted = access.wanted_scope(sid)
            if (row is None or row["kind"] != "owner" or not link.write_permitted(sid) or not link.is_connected(sid)
                    or not wanted or set(wanted.split()) != set((pending.scope or "").split())):
                raise BeloLinkError("la compuerta de escritura ya no pasa para este espacio")
            tokens = await link.complete_write_redirect(pending, code)
            if not await link.same_account(sid, str(tokens.get("access_token") or "")):
                raise BeloLinkError("la cuenta del permiso de escritura no es la del vínculo de lectura")
            access.save(sid, tokens)
            ok = True
            log.info("belo_write_linked")
        except WriteScopeRejected:
            log.warning("belo_write_scope_rejected")
        except Exception as exc:  # noqa: BLE001 — el motivo va al log del servidor, nunca a la URL ni al usuario
            log.warning("belo_write_callback_failed %s", type(exc).__name__)
    else:
        log.info("belo_write_callback_rejected has_code=%s has_nonce=%s error=%s", bool(code), bool(nonce), bool(error))
    redirect = RedirectResponse(_WRITE_DONE.format("ok" if ok else "error"), status_code=303)
    redirect.delete_cookie(_nonce_cookie(request), path="/", secure=c.settings.cookie_secure, httponly=True, samesite="lax")
    return redirect


@router.get("/summary")
async def summary(request: Request, ctx: SessionCtx = Depends(require_session)) -> dict:
    link = owner_link(request, ctx)
    if not link.is_connected(ctx.space_id):
        return {"connected": False, "reauth": False}
    _rate(request, ctx, "summary", 30)
    try:
        return await link.summary(ctx.space_id)
    except ReauthRequired:
        return {"connected": False, "reauth": True}
    except Exception as exc:  # noqa: BLE001
        log.warning("belo_summary_failed %s", type(exc).__name__)
        raise ApiError(502, "BELO_UNAVAILABLE", UNAVAILABLE) from None


@router.get("/account")
async def account(request: Request, ctx: SessionCtx = Depends(require_session)) -> dict:
    """A qué cuenta de belo está vinculado el espacio, con un estado que la pantalla entiende sin excepciones: `unavailable` (el
    servidor no ofrece belo o el espacio no es owner), `not_connected`, `reauth` o `ok`. Misma verdad que el onboarding: conectado
    es que exista el vínculo de lectura. `email` es siempre null: el MCP de belo no lo expone. `belotag` es null si belo no lo da."""
    c = container_of(request)
    space = c.ledger.space(ctx.space_id)
    link = c.belo_link
    if link is None or space is None or space["kind"] != "owner":
        return {"status": "unavailable", "email": None, "belotag": None}
    if not link.is_connected(ctx.space_id):
        return {"status": "not_connected", "email": None, "belotag": None}
    _rate(request, ctx, "account", 30)
    try:
        who = await link.account(ctx.space_id)
    except ReauthRequired:
        return {"status": "reauth", "email": None, "belotag": None}
    return {"status": "ok", "email": None, "belotag": who["belotag"]}


@router.post("/disconnect")
async def disconnect(request: Request, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    owner_link(request, ctx).disconnect(ctx.space_id)
    # Desconectar la lectura también quita el permiso de escritura: no queda un token capaz de mover dinero tras una
    # pantalla que dice «Elo solo lee».
    access = container_of(request).write_access
    revoked = access.revoke(ctx.space_id) if access is not None else False
    if revoked:
        log.info("belo_write_revoked_with_read")
    return {"connected": False, **({"write_revoked": True} if revoked else {})}


# ---------------------------------------------------------------------------------------------------- lectura ampliada
async def _read_envelope(request: Request, ctx: SessionCtx, bucket: str, limit: int,
                         load: Callable[[RealBelo], Awaitable[dict]]) -> dict:
    """Una lectura de belo con un estado que la pantalla entiende sin excepciones: `ok`, `not_connected`, `reauth`,
    `missing_permission` (el vínculo se hizo antes de pedir ese permiso) o `unavailable`. En el log solo va el tipo del
    fallo: jamás el contenido leído."""
    link = owner_link(request, ctx)
    real = container_of(request).real
    if real is None or not link.is_connected(ctx.space_id):
        return {"status": "not_connected"}
    _rate(request, ctx, bucket, limit)
    try:
        return {"status": "ok", **await load(real)}
    except PermissionMissing as exc:
        log.info("belo_%s_missing_permission %s", bucket, exc.scope)
        return {"status": "missing_permission"}
    except ReauthRequired:
        return {"status": "reauth"}
    except Exception as exc:  # noqa: BLE001
        log.warning("belo_%s_failed %s", bucket, type(exc).__name__)
        return {"status": "unavailable"}


def _ref(value: str) -> str:
    if not _REF_RE.match(value):
        raise ApiError(400, "VALIDATION_ERROR", "Identificador inválido.")
    return value


@router.get("/contacts")
async def contacts(request: Request, search: str = "", ctx: SessionCtx = Depends(require_session)) -> dict:
    term = " ".join(search.split())[:_SEARCH_MAX]
    return await _read_envelope(request, ctx, "contacts", 30,
                                lambda real: _contacts(real, ctx.space_id, term))


async def _contacts(real: RealBelo, space_id: str, term: str) -> dict:
    return {"contacts": await real.contacts(space_id, term)}


@router.get("/contacts/{contact_id}")
async def contact(contact_id: str, request: Request, response: Response, ctx: SessionCtx = Depends(require_session)) -> dict:
    ref = _ref(contact_id)
    response.headers["Cache-Control"] = "no-store"
    return await _read_envelope(request, ctx, "contact", 60, lambda real: _contact(real, ctx.space_id, ref))


async def _contact(real: RealBelo, space_id: str, ref: str) -> dict:
    return {"contact": await real.contact(space_id, ref)}


@router.get("/deposit-addresses")
async def deposit_addresses(request: Request, ctx: SessionCtx = Depends(require_session)) -> dict:
    return await _read_envelope(request, ctx, "deposits", 30, lambda real: _deposits(real, ctx.space_id))


async def _deposits(real: RealBelo, space_id: str) -> dict:
    return {"addresses": await real.deposit_addresses(space_id)}


@router.get("/transactions/{transaction_id}")
async def transaction(transaction_id: str, request: Request, ctx: SessionCtx = Depends(require_session)) -> dict:
    ref = _ref(transaction_id)
    return await _read_envelope(request, ctx, "transaction", 60, lambda real: _transaction(real, ctx.space_id, ref))


async def _transaction(real: RealBelo, space_id: str, ref: str) -> dict:
    return {"transaction": await real.transaction(space_id, ref)}
