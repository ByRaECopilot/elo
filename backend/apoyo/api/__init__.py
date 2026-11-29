"""Rutas FastAPI (api-contract §4, núcleo). No importa `executor` ni `llm`: ejecuta vía `pipeline`/`guardian`."""

from __future__ import annotations

import hmac
import logging
import re
import secrets
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from starlette.exceptions import HTTPException as StarletteHTTPException

from apoyo.domain import MandateRules, business_month, iso, parse_iso
from apoyo.domain.ports import WebActor
from apoyo.domain.timeutil import local_stamp
from apoyo.domain.types import ApoyoError
from apoyo.ledger import sha256
from apoyo.pipeline import ManualCutRefused

from .deps import (
    ApiError,
    Container,
    SessionCtx,
    container_of,
    open_session,
    optional_session,
    require_origin,
    require_session,
    require_session_csrf,
)
from .account_routes import router as account_router
from .assistant_routes import router as assistant_router
from .auth_routes import router as auth_router
from .bag_routes import router as bag_router
from .belo_routes import router as belo_router
from .belo_write_routes import router as belo_write_router
from .mandate_checks import mandate_issues, threshold_cooldown
from .destinations import router as destinations_router
from .expenses import router as expenses_router
from .onboarding_routes import router as onboarding_router
from .orders import router as orders_router
from .presenter import Presenter
from .vault_routes import router as vault_router
from .telegram_routes import WEBHOOK_PATH
from .telegram_routes import router as telegram_router
from .telegram_routes import webhook_router

router = APIRouter(prefix="/api/v1")
MAX_BODY = 16 * 1024


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


PAYERS = {"us_client": ("Cliente de EE. UU.", 120_000), "freelance_project": ("Proyecto freelance", 80_000),
          "agency_project": ("Proyecto con agencia de EE. UU.", 80_000)}


class CollectionBody(_Body):
    payer: Literal["us_client", "freelance_project", "agency_project"]
    amount_minor: StrictInt | None = Field(default=None, ge=1, le=10_000_000_000)
    client_request_id: str = Field(min_length=1, max_length=80)


class CutBody(_Body):
    in_seconds: StrictInt = Field(default=120, ge=10, le=3600)


class DecisionBody(_Body):
    decision: Literal["approve", "reject"]
    acceptance: str | None = Field(default=None, max_length=200)    # solo al aprobar una transferencia real a otra cuenta


class PauseBody(_Body):
    paused: bool


class DraftBody(_Body):
    text: str = Field(min_length=1, max_length=2000)


class SignBody(_Body):
    base_version: StrictInt = Field(ge=0)
    rules: MandateRules
    acknowledged_warnings: list[str] = []


def _demo_rate_limit(c: Container, ctx: SessionCtx) -> None:
    c.limiter.hit(f"demo:{ctx.session_id}", c.settings.demo_rate_per_10min, 600)


# ---------------------------------------------------------------- sesión
@router.post("/session")
async def create_session(request: Request, response: Response, _o: None = Depends(require_origin)) -> dict:
    """Siempre crea un espacio nuevo y reemplaza la cookie. Todo alta cuenta contra un tope por IP: la anónima contra el
    de altas y el reinicio con sesión válida contra el suyo; además el reinicio revoca la sesión anterior."""
    c = container_of(request)
    ip = request.client.host if request.client else "unknown"
    ip_hash = sha256(ip + c.settings.session_salt)
    previous = optional_session(request)
    if previous is None:
        c.limiter.hit(f"session:{ip_hash}", c.settings.session_rate_per_hour, 3600)
    else:
        c.limiter.hit(f"reset:{ip_hash}", c.settings.reset_rate_per_hour, 3600)
    now = c.clock()
    space_id = c.ledger.create_space(kind="demo", provider="simulated", persona_key="demo_default",
                                     timezone="America/Lima", ip_hash=ip_hash, now=now)
    await c.seed_space(space_id)
    if previous is not None:
        c.revocations.revoke(sha256(previous.token), now)
    return {"space_id": space_id, "csrf_token": open_session(c, response, space_id), "kind": "demo"}


@router.get("/session")
async def get_session(request: Request, ctx: SessionCtx = Depends(require_session)) -> dict:
    c = container_of(request)
    return {"space_id": ctx.space_id, "csrf_token": c.csrf_for(ctx.token), "kind": c.ledger.space(ctx.space_id)["kind"]}


# ---------------------------------------------------------------- lectura
@router.get("/state")
async def state(request: Request, ctx: SessionCtx = Depends(require_session)) -> dict:
    return await Presenter(container_of(request)).state(ctx.space_id)


@router.get("/feed")
async def feed(request: Request, limit: Annotated[int, Query(ge=1, le=200)] = 50,
               ctx: SessionCtx = Depends(require_session)) -> dict:
    c = container_of(request)
    ids = c.ledger.feed_intent_ids(ctx.space_id, limit)
    return {"intents": await Presenter(c).intents_json(ids, ctx.space_id)}


@router.get("/period")
async def period(request: Request, ctx: SessionCtx = Depends(require_session)) -> dict:
    return await Presenter(container_of(request)).period(ctx.space_id)


@router.get("/cuts")
async def cuts(request: Request, limit: Annotated[int, Query(ge=1, le=100)] = 20,
               ctx: SessionCtx = Depends(require_session)) -> dict:
    c = container_of(request)
    p = Presenter(c)
    return {"cuts": [p.cut_brief(r) for r in c.ledger.cut_runs(ctx.space_id, limit)]}


@router.get("/cuts/{cut_id}")
async def cut_detail(request: Request, cut_id: str, ctx: SessionCtx = Depends(require_session)) -> dict:
    c = container_of(request)
    row = c.ledger.cut_run(cut_id)
    if row is None or row["space_id"] != ctx.space_id:
        raise ApiError(404, "NOT_FOUND", "No encontrado.")      # también si es de otro espacio: nunca 403
    return await Presenter(c).cut_json(row, twin=True)


@router.get("/mandate")
async def mandate(request: Request, ctx: SessionCtx = Depends(require_session)) -> dict:
    return Presenter(container_of(request)).mandate_view(ctx.space_id)


@router.get("/summary")
async def summary(request: Request, month: str | None = None, ctx: SessionCtx = Depends(require_session)) -> dict:
    c = container_of(request)
    if month is None:
        month = business_month(c.clock(), c.ledger.space(ctx.space_id)["timezone"])
    elif not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise ApiError(422, "VALIDATION_ERROR", "El mes debe ser YYYY-MM.", [{"path": "month", "code": "invalid"}])
    return await Presenter(c).summary(ctx.space_id, month)


def _health_detail_allowed(request: Request, c: Container) -> bool:
    """El detalle del estado es para el operador: con su token (`X-Health-Token`), o en una llamada directa desde el
    propio equipo. Una petición que pasó por el proxy trae `X-Forwarded-For`, así que ni siquiera una que diga venir de
    127.0.0.1 cuenta como local."""
    sent = request.headers.get("x-health-token", "")
    if c.settings.health_token and sent and hmac.compare_digest(sent, c.settings.health_token):
        return True
    host = request.client.host if request.client else ""
    through_proxy = "x-forwarded-for" in request.headers or "forwarded" in request.headers
    return host in ("127.0.0.1", "::1") and not through_proxy


@router.get("/health")
async def health(request: Request) -> dict:
    """Público: solo `{"status": "ok" | "degraded"}`. El detalle (modelo, proveedor, Telegram, precios) no se publica."""
    c = container_of(request)
    try:
        c.ledger.conn.execute("SELECT 1").fetchone()
        db = "ok"
    except Exception:
        db = "error"
    telegram = c.telegram_health()
    status = "ok" if db == "ok" and telegram != "error" else "degraded"
    if not _health_detail_allowed(request, c):
        return {"status": status}
    return {"status": status, "db": db, "price_feed": c.prices.status(c.clock()), "llm": c.llm_status(),
            "llm_model": c.llm_model() if c.llm_model else c.settings.llm_model,
            "provider": c.reader.provider, "telegram": telegram}


# ---------------------------------------------------------------- demo
def _require_simulated(c: Container, space_id: str) -> None:
    """Los controles de la demo inyectan dinero simulado: no existen donde hay datos reales de belo."""
    if c.controls is None or c.reader.provider != "simulated":
        raise ApiError(404, "NOT_FOUND", "No disponible.")
    if c.real is not None and c.real.active(space_id):
        raise ApiError(404, "NOT_FOUND", "No disponible.")


@router.post("/demo/collection")
async def demo_collection(request: Request, body: CollectionBody,
                          ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """Inyecta un cobro en el simulador y lo sincroniza. No corre ningún corte: nada sale hasta el corte."""
    c = container_of(request)
    _demo_rate_limit(c, ctx)
    _require_simulated(c, ctx.space_id)
    external, row = await _inject_collection(c, ctx.space_id, body.payer, body.amount_minor, body.client_request_id)
    p = Presenter(c)
    return {"movement_external_id": external,
            "collection": p.collection_json(row, c.ledger.space(ctx.space_id)["timezone"]),
            "period": await p.period(ctx.space_id)}


async def _inject_collection(c: Container, space_id: str, payer: str, amount_minor: int | None,
                             client_request_id: str):
    label, default_amount = PAYERS[payer]
    external = await c.controls.inject_income(space_id, amount_minor or default_amount, "USD",
                                              client_request_id, counterparty=label)
    await c.pipeline.observer.sync(space_id)
    return external, c.ledger.movement_by_external_id(space_id, external)


@router.post("/demo/late-collection")
async def demo_late_collection(request: Request, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """«Simular cobro atrasado»: el cobro esperado pasa a llegar unos días después del próximo pago. Solo guarda una fecha
    de cobro esperado; no mueve dinero ni corre ningún corte. 409 si no hay un pago próximo que atrasar."""
    c = container_of(request)
    _demo_rate_limit(c, ctx)
    _require_simulated(c, ctx.space_id)
    late = await c.shortfall.simulate_late_collection(ctx.space_id) if c.shortfall is not None else None
    if late is None:
        raise ApiError(409, "NO_PAYMENT_AHEAD", "No hay un pago próximo al que atrasarle el cobro.")
    return {"expected_collection": {"label": late.label, "expected_on": late.expected_on.isoformat()},
            "period": await Presenter(c).period(ctx.space_id)}


@router.post("/demo/cut")
async def demo_cut(request: Request, body: CutBody | None = None,
                   ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """«Simular corte en N»: registra la solicitud y despierta al scheduler, que corre el corte a su hora.
    En un espacio demo sin cobros por repartir, primero entra el cobro del cliente de EE. UU. (el mismo de
    `/demo/collection`) para que el corte tenga algo que repartir; `collection` lo informa. Con datos reales de belo no
    existe (409): ahí el corte solo sale por «Repartir ahora», con sus guardas."""
    c = container_of(request)
    _demo_rate_limit(c, ctx)
    if c.real is not None and c.real.active(ctx.space_id):
        # un corte con datos reales de belo puede ejecutar (asistente activo): solo pasa por «Repartir ahora», con sus guardas
        raise ApiError(409, "DEMO_CUT_NOT_FOR_REAL", "Este corte de prueba no existe con tu belo real. Usa «Repartir ahora».")
    _require_simulated(c, ctx.space_id)
    space = c.ledger.space(ctx.space_id)
    collection = None
    if space["kind"] == "demo" and not c.ledger.unplanned_incomes(ctx.space_id):
        _, row = await _inject_collection(c, ctx.space_id, "us_client", None, f"cut-{secrets.token_hex(8)}")
        collection = Presenter(c).collection_json(row, space["timezone"])
    seconds = (body or CutBody()).in_seconds
    now = c.clock()
    at = parse_iso(iso(now + timedelta(seconds=seconds)))       # el instante exacto que queda guardado
    c.ledger.add_demo_cut_request(space_id=ctx.space_id, scheduled_for=at, session_id=ctx.session_id, now=now)
    request.app.state.scheduler.wake()
    out = {"next_cut": {"scheduled_for": iso(at), "scheduled_local": local_stamp(at, space["timezone"]),
                        "trigger": "demo", "seconds_left": seconds}}
    if collection is not None:
        out["collection"] = collection
    return out


class RunNowBody(_Body):
    accept_text: str | None = Field(default=None, max_length=200)    # «Acepto transferir XXX USDT a otras cuentas»


@router.post("/cuts/run-now")
async def run_cut_now(request: Request, body: RunNowBody | None = None,
                      ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """«Repartir ahora»: el mismo corte del plan, ya (api-contract §4). Solo una cuenta real con plan firmado; la demo
    sigue con `/demo/cut`. Corre `pipeline.run_cut` tal cual (guardián, topes, kill switch, aprobaciones, órdenes belo):
    aquí solo están las guardas que lo frenan antes de registrar nada (`Pipeline.run_now`). Con «Asistente activo» el reparto
    mueve dinero real y exige `accept_text` («Acepto transferir XXX USDT a otras cuentas», con el total de la vista previa)."""
    c = container_of(request)
    c.limiter.hit(f"cut-now:{ctx.space_id}", 20, 600)
    try:
        report = await c.pipeline.run_now(ctx.space_id, ctx.session_id, (body or RunNowBody()).accept_text)
    except ManualCutRefused as refused:
        raise ApiError(refused.status, refused.code, refused.message, refused.details) from None
    p = Presenter(c)
    row = c.ledger.cut_run(report.cut_run_id) if report.cut_run_id else None
    return {"outcome": report.outcome, "error_code": report.error_code,
            "cut": p.cut_brief(row) if row is not None else None, "next_cut": p.next_cut_json(ctx.space_id)}


# ---------------------------------------------------------------- acciones de la persona
@router.post("/approvals/{approval_id}/decision")
async def decide(request: Request, approval_id: str, body: DecisionBody,
                 ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    c = container_of(request)
    intent_id = await c.decider.decide(ctx.space_id, WebActor(ctx.session_id), approval_id, body.decision,
                                      body.acceptance)
    return (await Presenter(c).intents_json([intent_id], ctx.space_id))[0]


@router.post("/pause")
async def pause(request: Request, body: PauseBody, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    c = container_of(request)
    c.ledger.add_pause(ctx.space_id, body.paused, ctx.session_id, c.clock())
    return await Presenter(c).state(ctx.space_id)


@router.post("/mandate/draft")
async def mandate_draft(request: Request, body: DraftBody, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """Una llamada al modelo. Si falla o no hay key: 200 con borrador vacío y aviso (el formulario se llena a mano)."""
    c = container_of(request)
    _demo_rate_limit(c, ctx)
    draft = await c.draft_mandate(body.text, ctx.space_id)
    if draft is None:
        return {"rules": {}, "missing": ["rules"],
                "warnings": ["No pude leer tu texto. Te dejo el formulario vacío para que lo completes tú."]}
    return {"rules": draft.rules, "missing": draft.missing, "warnings": draft.warnings}


@router.post("/mandate")
async def sign_mandate(request: Request, body: SignBody, ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    c = container_of(request)
    L = c.ledger
    async with c.guardian.locks.get(ctx.space_id):
        cur = L.latest_mandate(ctx.space_id)
        if body.base_version != (cur["version"] if cur else 0):
            raise ApiError(409, "MANDATE_VERSION_CONFLICT", "Tu plan cambió; recarga y vuelve a firmar.")
        rules, details = body.rules, []
        order = rules.priority_order
        if order.index("support") < order.index("obligations") and \
                "SUPPORT_BEFORE_OBLIGATIONS" not in body.acknowledged_warnings:
            details.append({"path": "priority_order", "code": "SUPPORT_BEFORE_OBLIGATIONS"})
        details += mandate_issues(L, ctx.space_id, rules)
        if details:
            raise ApiError(422, "MANDATE_INVALID", "El plan tiene reglas que no puedo firmar.", details)
        now = c.clock()
        wait_until = threshold_cooldown(L, ctx.space_id, rules, now)
        if wait_until is not None:
            tz = L.space(ctx.space_id)["timezone"]
            raise ApiError(409, "THRESHOLD_COOLDOWN",
                           f"Tu tope para pedir OK solo se puede cambiar una vez cada 24 horas. Podrás cambiarlo "
                           f"desde el {local_stamp(wait_until, tz)} (hora de {tz.split('/')[-1].replace('_', ' ')}).",
                           [{"path": "approval_threshold_minor", "code": "THRESHOLD_COOLDOWN",
                             "available_at": iso(wait_until)}])
        if rules.bag is None and cur is not None:       # volver a firmar el plan no apaga la bolsa: se quita con DELETE /bag
            rules = rules.model_copy(update={"bag": MandateRules.from_json(cur["rules_json"]).bag})
        _, version = L.add_mandate(space_id=ctx.space_id, rules=rules, source="form", session_id=ctx.session_id,
                                   now=now)
        return Presenter(c).mandate_json(ctx.space_id, L.latest_mandate(ctx.space_id))


# ---------------------------------------------------------------- errores y cabeceras
def _error(status: int, code: str, message: str, details: list[dict] | None = None,
           headers: dict[str, str] | None = None) -> JSONResponse:
    body: dict = {"error": {"code": code, "message": message}}
    if details:
        body["error"]["details"] = details
    return JSONResponse(body, status_code=status, headers=headers)


def install(app: FastAPI) -> None:
    app.include_router(router)
    app.include_router(telegram_router)
    app.include_router(webhook_router)
    app.include_router(destinations_router)
    app.include_router(expenses_router)
    app.include_router(orders_router)
    app.include_router(auth_router)
    app.include_router(account_router)
    app.include_router(belo_router)
    app.include_router(belo_write_router)
    app.include_router(vault_router)
    app.include_router(bag_router)
    app.include_router(assistant_router)
    app.include_router(onboarding_router)

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return _error(exc.status, exc.code, exc.message, exc.details, exc.headers)

    @app.exception_handler(ApoyoError)
    async def _domain_error(_: Request, exc: ApoyoError) -> JSONResponse:
        return _error(exc.http_status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [{"path": ".".join(str(p) for p in e["loc"] if p != "body"), "code": e["type"]} for e in exc.errors()]
        return _error(422, "VALIDATION_ERROR", "Hay datos inválidos en la solicitud.", details)

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
        """500 genérico en el formato de api-contract §1: la traza va al log del servidor, nunca al cliente."""
        logging.getLogger("apoyo.api").error("error no controlado en %s %s", request.method, request.url.path,
                                             exc_info=exc)
        return _error(500, "INTERNAL_ERROR", "Algo falló de nuestro lado. Inténtalo de nuevo en un momento.")

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, "HTTP_ERROR")
        return _error(exc.status_code, code, "No encontrado." if exc.status_code == 404 else str(exc.detail))

    @app.middleware("http")
    async def _limits_and_headers(request: Request, call_next):
        length = request.headers.get("content-length")
        # el webhook responde 200 sin procesar un cuerpo grande: un 413 haría reintentar a Telegram sin fin
        if request.url.path != WEBHOOK_PATH and length and length.isdigit() and int(length) > MAX_BODY:
            return _error(413, "PAYLOAD_TOO_LARGE", "El cuerpo supera 16 KB.")
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

