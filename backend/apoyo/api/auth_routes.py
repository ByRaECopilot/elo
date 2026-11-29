"""Cuentas (F-17): el ID token de Firebase se canjea por la cookie de sesión del espacio de esa persona.

Sin sesión previa, así que protege solo `Origin` (como `POST /session`); la credencial es el token verificado.
El espacio `owner` se crea vacío en el primer inicio de sesión y sobrevive a cambiar de dispositivo (uid -> espacio).
"""

from __future__ import annotations

import logging
import re

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from apoyo.auth import AuthUnavailable, InvalidToken
from apoyo.demo import OWNER_TIMEZONE
from apoyo.ledger import sha256

from .deps import ApiError, container_of, open_session, require_origin

log = logging.getLogger("apoyo.auth")
router = APIRouter(prefix="/api/v1")

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_MAX_NAME = 60


class LoginBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id_token: str = Field(min_length=1, max_length=4096)


def display_name(name: str | None, email: str | None) -> str:
    """Cómo te saluda Elo: el nombre de la cuenta; si no hay (correo y contraseña), lo que va antes de la @."""
    for raw in (name, (email or "").split("@")[0]):
        clean = " ".join(_CONTROL.sub(" ", raw or "").split())[:_MAX_NAME].strip()
        if clean:
            return clean
    return "tú"


@router.post("/session/firebase")
async def login(request: Request, response: Response, body: LoginBody, _o: None = Depends(require_origin)) -> dict:
    c = container_of(request)
    if c.identity is None or c.seed_owner_space is None:
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    ip = request.client.host if request.client else "unknown"
    c.limiter.hit(f"login:{sha256(ip + c.settings.session_salt)}", c.settings.login_rate_per_hour, 3600)
    try:
        who = await c.identity.verify(body.id_token)
    except InvalidToken as exc:
        log.info("login_rejected reason=%s", exc)
        raise ApiError(401, "INVALID_TOKEN", "No pude verificar tu inicio de sesión. Vuelve a intentarlo.") from None
    except AuthUnavailable:
        raise ApiError(503, "AUTH_UNAVAILABLE", "No pude verificar tu cuenta ahora. Intenta de nuevo en un momento.") from None
    async with c.auth_lock:                       # dos pestañas entrando a la vez no crean dos espacios
        row = c.ledger.space_of_owner(who.uid)
        created = row is None
        if created:
            space_id = c.ledger.create_space(
                kind="owner", provider="simulated", persona_key="owner", timezone=OWNER_TIMEZONE, ip_hash=None,
                now=c.clock(), owner_uid=who.uid, owner_name=display_name(who.name, who.email))
            await c.seed_owner_space(space_id)
        else:
            space_id = row["id"]
    if c.belo_link is not None:
        c.belo_link.note_login(space_id, who.email, who.email_verified)
    return {"space_id": space_id, "csrf_token": open_session(c, response, space_id), "kind": "owner",
            "created": created}


@router.post("/session/logout")
async def logout(request: Request, response: Response, _o: None = Depends(require_origin)) -> dict:
    """Revoca la sesión en el servidor (la cookie guardada deja de valer) y quita la cookie de este navegador."""
    c = container_of(request)
    token = request.cookies.get(c.cookie_name)
    if token:
        c.revocations.revoke(sha256(token), c.clock())
    response.delete_cookie(c.cookie_name, path="/", secure=c.settings.cookie_secure, httponly=True, samesite="strict")
    return {"ok": True}
