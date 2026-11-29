"""Contenedor inyectado a la API, sesión/CSRF y límite de uso. La API no construye ni importa el ejecutor."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal, Protocol

from fastapi import Request, Response

from apoyo.account import AccountEraser
from apoyo.auth import IdentityVerifier
from apoyo.auth.revocations import SessionRevocations
from apoyo.assistant import AssistantService
from apoyo.bag import BagService
from apoyo.belo import BeloReader, DemoControls, ProposalStore, RealBelo
from apoyo.belo.mcp_link import BeloLink
from apoyo.config import Settings
from apoyo.domain import CapabilitySet, WalletCapabilities, capabilities_of, parse_iso
from apoyo.domain.ports import (
    ApprovalDecider,
    InviteIssuer,
    Notifier,
    NullInviteIssuer,
    NullNotifier,
    NullVerifier,
    OrderDesk,
    TransferDesk,
    Verifier,
    WriteAccess,
)
from apoyo.expenses import ExpenseService
from apoyo.guardian import Guardian
from apoyo.ledger import Ledger, sha256
from apoyo.pipeline import Pipeline
from apoyo.scheduler.activity import SessionActivity
from apoyo.onboarding.store import OnboardingStore
from apoyo.shortfall import ShortfallService
from apoyo.twin import TwinReader
from apoyo.prices import PriceFeed
from apoyo.vault_contract import VaultMovesPort
from apoyo.verification import VerificationService


class UpdateHandler(Protocol):
    """Quien recibe los updates del webhook (el bot); la API no sabe más de él."""

    async def handle_update(self, update: dict) -> None: ...


class Lifecycle(Protocol):
    def start(self) -> None: ...
    async def stop(self) -> None: ...


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: list[dict] | None = None,
                 headers: dict[str, str] | None = None) -> None:
        super().__init__(code)
        self.status, self.code, self.message, self.details, self.headers = status, code, message, details, headers


class RateLimiter:
    """Ventana deslizante en memoria (válido con 1 worker)."""

    def __init__(self, clock: Callable[[], float] | None = None) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._clock = clock or time.monotonic

    def hit(self, key: str, limit: int, window_s: int) -> None:
        now = self._clock()
        q = self._hits[key]
        while q and now - q[0] > window_s:
            q.popleft()
        if len(q) >= limit:
            retry = max(1, int(window_s - (now - q[0])))
            raise ApiError(429, "RATE_LIMITED", "Demasiados intentos; espera un momento.",
                           headers={"Retry-After": str(retry)})
        q.append(now)


@dataclass
class Container:
    settings: Settings
    ledger: Ledger
    reader: BeloReader
    controls: DemoControls | None
    prices: PriceFeed
    guardian: Guardian
    pipeline: Pipeline
    clock: Callable[[], datetime]
    seed_space: Callable[[str], Awaitable[None]]
    draft_mandate: Callable[[str, str | None], Awaitable[Any]]
    llm_status: Callable[[], Literal["ok", "degraded", "disabled"]]
    decider: ApprovalDecider
    verification: VerificationService
    limiter: RateLimiter = field(default_factory=RateLimiter)
    invites: InviteIssuer = field(default_factory=NullInviteIssuer)
    verifier: Verifier = field(default_factory=NullVerifier)
    notifier: Notifier = field(default_factory=NullNotifier)
    telegram_updates: UpdateHandler | None = None
    telegram_health: Callable[[], Literal["off", "ok", "error"]] = lambda: "off"
    llm_model: Callable[[], str] | None = None      # el modelo que respondió la última llamada
    telegram_runtime: Lifecycle | None = None
    expenses: ExpenseService | None = None
    identity: IdentityVerifier | None = None        # F-17: None = inicio de sesión apagado (solo demo)
    seed_owner_space: Callable[[str], Awaitable[None]] | None = None
    vault_moves: VaultMovesPort | None = None       # None = mover dinero real apagado (VAULT_MOVES_ENABLED)
    belo_link: BeloLink | None = None               # None = conexión con belo apagada (sin BELO_TOKEN_KEY)
    real: RealBelo | None = None                    # datos reales de belo (solo con el vínculo configurado)
    orders: OrderDesk | None = None                 # órdenes por chat o voz (None = apagadas)
    transfers: TransferDesk | None = None           # transferencias reales por belo (None = ORDERS_TRANSFER_ENABLED=0)
    write_access: WriteAccess | None = None         # permiso de escritura de belo desde la web (None = nada encendido)
    shortfall: ShortfallService | None = None       # aviso de faltante antes de un pago (None = sin avisos)
    onboarding: OnboardingStore | None = None       # borrador del plan antes de firmar (None = sin onboarding)
    bag: BagService | None = None                   # la bolsa de Elo: el agente nocturno (None = no compuesto)
    twin: TwinReader | None = None                  # lectura de Twin (costo del cambio y rendimiento del vault); None = apagada
    auth_lock: asyncio.Lock = field(default_factory=asyncio.Lock)   # alta de espacios propios, de a uno
    activity: SessionActivity = field(default_factory=SessionActivity)   # qué espacios demo se usan (alimenta al scheduler)
    revocations: SessionRevocations = field(default_factory=SessionRevocations)   # sesiones cerradas o reemplazadas
    proposals: ProposalStore | None = None          # dónde quedan las propuestas de un corte sin `transfer`
    account: AccountEraser | None = None            # borrado de cuenta (None = no compuesto)
    assistant: AssistantService | None = None      # «Asistente activo»: el interruptor por espacio (None = no compuesto)

    def capabilities(self, space_id: str) -> CapabilitySet:
        """Lo que la billetera de este espacio puede hacer hoy: lo que declara el lector (según sus permisos) más
        `write_vault_deposit` cuando hay vínculo de escritura vigente. Es la única pregunta que las funciones hacen."""
        caps = capabilities_of(self.reader, space_id)
        space = self.ledger.space(space_id)
        if self.vault_moves is not None and space is not None and self.vault_moves.can_write_deposit(space_id, space["kind"]):
            caps = caps | {WalletCapabilities.WRITE_VAULT_DEPOSIT}
        return caps

    def capabilities_on_connect(self, space_id: str) -> CapabilitySet:
        """Lecturas que la billetera de este espacio ofrece pero que sus permisos actuales no cubren."""
        space = self.ledger.space(space_id)
        if self.real is None or space is None or space["kind"] != "owner":
            return frozenset()
        return self.real.capabilities_on_connect(space_id) - self.capabilities(space_id)

    @property
    def cookie_name(self) -> str:
        return "__Host-apoyo_sid" if self.settings.cookie_secure else "apoyo_sid"

    def csrf_for(self, session_token: str) -> str:
        """El token CSRF se deriva del de sesión: se puede devolver en `GET /session` sin guardarlo."""
        return hmac.new(self.settings.session_salt.encode(), f"csrf:{session_token}".encode(),
                        hashlib.sha256).hexdigest()


def open_session(c: Container, response: Response, space_id: str) -> str:
    """Emite la cookie de sesión del espacio y devuelve su token CSRF (mismo mecanismo para la demo y las cuentas)."""
    now = c.clock()
    token = secrets.token_urlsafe(32)
    csrf = c.csrf_for(token)
    c.ledger.create_session(sid_hash=sha256(token), space_id=space_id, csrf_hash=sha256(csrf), now=now,
                            expires=now + timedelta(seconds=c.settings.session_ttl_seconds))
    response.set_cookie(c.cookie_name, token, max_age=c.settings.session_ttl_seconds, path="/",
                        secure=c.settings.cookie_secure, httponly=True, samesite="strict")
    return csrf


@dataclass(frozen=True)
class SessionCtx:
    space_id: str
    session_id: str
    token: str


def container_of(request: Request) -> Container:
    return request.app.state.container


def _check_origin(request: Request, c: Container) -> None:
    origin = request.headers.get("origin")
    if origin is None:
        ref = request.headers.get("referer")
        if ref:
            parts = ref.split("/", 3)
            origin = "/".join(parts[:3]) if len(parts) >= 3 else None
    if origin is None or origin not in c.settings.public_origins:
        raise ApiError(403, "CSRF_FAILED", "Origen no permitido.")


def require_origin(request: Request) -> None:
    _check_origin(request, container_of(request))


def optional_session(request: Request) -> SessionCtx | None:
    c = container_of(request)
    token = request.cookies.get(c.cookie_name)
    if not token:
        return None
    row = c.ledger.get_session(sha256(token))
    if row is None or c.clock() > parse_iso(row["expires_at"]) or c.revocations.is_revoked(row["id"]):
        return None
    c.activity.touch(row["space_id"], c.clock())
    return SessionCtx(row["space_id"], row["id"], token)


def require_session(request: Request) -> SessionCtx:
    ctx = optional_session(request)
    if ctx is None:
        raise ApiError(401, "NO_SESSION", "Tu sesión no existe o caducó.")
    return ctx


def require_session_csrf(request: Request) -> SessionCtx:
    """Todo POST: sesión + Origin válido + `X-CSRF-Token` (comparación en tiempo constante)."""
    c = container_of(request)
    ctx = require_session(request)
    _check_origin(request, c)
    sent = request.headers.get("x-csrf-token", "")
    row = c.ledger.get_session(ctx.session_id)
    if not sent or not hmac.compare_digest(sha256(sent), row["csrf_hash"]):
        raise ApiError(403, "CSRF_FAILED", "Falta o no coincide el token CSRF.")
    return ctx
