"""Raíz de composición: construye y conecta todo (único sitio que ve a la vez `executor` y la API)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import replace
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import FastAPI

from apoyo.account import AccountEraser
from apoyo.agent import draft_mandate
from apoyo.agent.intents import categorize_expense, classify_message
from apoyo.agent.orders import interpret_order
from apoyo.auth import FirebaseVerifier, IdentityVerifier
from apoyo.auth.revocations import SessionRevocations
from apoyo.assistant import AssistantService
from apoyo.bag import BagService
from apoyo.bag.store import BagStore
from apoyo.api import install
from apoyo.api.deps import Container
from apoyo.belo import BeloOperator, BeloReader, ProposalStore, RealBelo, RoutedReader, SimulatedBelo
from apoyo.belo.mcp_link import BeloLink, BeloOAuth, LinkStore, McpReader, SdkMcpReader, TokenCipher, email_hash
from apoyo.belo.paste import LOOPBACK_REDIRECT_URI
from apoyo.config import OPEN_TOKEN, ConfigError, Settings
from apoyo.demo import seed_owner_space, seed_persona
from apoyo.domain import capabilities_of, proposal_mode
from apoyo.domain.ports import InviteIssuer, Notifier, NullInviteIssuer, NullNotifier, Verifier
from apoyo.executor import Executor
from apoyo.expenses import ExpenseService
from apoyo.guardian import Guardian, GuardianDecider
from apoyo.ledger import Ledger, SchemaMismatch, check_registry
from apoyo.llm import DeepSeekClient, LLMClient, build_llm
from apoyo.observer import Observer
from apoyo.onboarding.store import OnboardingStore
from apoyo.orders import OrderService
from apoyo.pipeline import Pipeline
from apoyo.prices import BeloPublicPriceFeed, PriceFeed
from apoyo.twin import TwinReader, build_twin
from apoyo.scheduler import Scheduler
from apoyo.scheduler.activity import SessionActivity
from apoyo.shortfall import ShortfallService
from apoyo.shortfall.store import ShortfallStore
from apoyo.telegram import (
    BotApi,
    BotIdentity,
    Outbox,
    TelegramBot,
    TelegramInviteIssuer,
    TelegramNotifier,
    TelegramRuntime,
)
from apoyo.transfers import RoutedOperator, build_transfers
from apoyo.vault_moves import build_vault_moves, build_write_access, build_write_link
from apoyo.views import AppViews
from apoyo.verification import VerificationService


def default_clock(settings: Settings) -> Callable[[], datetime]:
    """Reloj del sistema, o anclado a `DEMO_CLOCK_START`: arranca en ese instante y avanza en tiempo real."""
    if not settings.demo_clock_start:
        return lambda: datetime.now(UTC)
    try:
        start = datetime.fromisoformat(settings.demo_clock_start)
    except ValueError as exc:
        raise ConfigError("DEMO_CLOCK_START debe ser una fecha ISO-8601 con zona, p. ej. 2026-11-28T15:00:00Z") from exc
    if start.tzinfo is None:
        raise ConfigError("DEMO_CLOCK_START debe llevar zona horaria, p. ej. 2026-11-28T15:00:00Z")
    offset = start - datetime.now(UTC)
    return lambda: datetime.now(UTC) + offset


def _ensure_dir(path: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)


def guard_registry(settings: Settings, now: datetime) -> str:
    """Barrera de versión (database.md §0). En `dev` un registro con otro esquema se aparta y se crea uno nuevo; en
    `prod` el backend no arranca. Debe correr antes de abrir el registro y el simulador."""
    try:
        return check_registry(settings.db_path, settings.sim_db_path, allow_recreate=settings.app_env == "dev", now=now)
    except SchemaMismatch as exc:
        raise ConfigError(str(exc)) from exc


log = logging.getLogger("apoyo.app")


def build_belo_link(settings: Settings, clock: Callable[[], datetime], reader: McpReader | None,
                    http_factory: Callable[[], httpx.AsyncClient] | None) -> BeloLink | None:
    """La conexión de solo lectura con belo existe solo con llave de cifrado válida y un origen público para el callback."""
    cipher = TokenCipher.build(settings.belo_token_key)
    if cipher is None or not settings.public_origins:
        return None
    _ensure_dir(settings.belo_link_db_path)
    store = LinkStore(settings.belo_link_db_path, cipher)
    paste = settings.loopback_paste_enabled
    redirect_uri = LOOPBACK_REDIRECT_URI if paste else f"{settings.public_origins[0].rstrip('/')}/api/v1/belo/callback"
    allowed = frozenset(email_hash(e, settings.session_salt) for e in settings.loopback_paste_allowed_emails)
    # Sin `BELO_WRITE_ALLOWED_EMAILS` la escritura hereda la lista de lectura, salvo con espacios abiertos: ahí la lista de
    # lectura (abierta por defecto) no puede decidir quién mueve dinero, y sin variable propia nadie da el permiso.
    inherit = settings.belo_write_allowed_emails is None and not settings.orders_open_to_any_space
    write_emails = (settings.loopback_paste_allowed_emails if inherit else (settings.belo_write_allowed_emails or ()))
    if settings.belo_write_allowed_emails is None and settings.orders_open_to_any_space:
        log.warning("BELO_WRITE_ALLOWED_EMAILS sin definir con órdenes abiertas a cualquier espacio: nadie puede dar el "
                    "permiso de escritura hasta definirla (`*` o una lista de emails).")
    write_allowed = frozenset(email_hash(e, settings.session_salt) for e in write_emails if e != OPEN_TOKEN)
    # El cliente fijo solo sirve al redirect directo al dominio: en modo pegar el redirect es loopback y se registra solo (DCR).
    oauth = BeloOAuth(store, clock, http_factory, fixed_client_id=settings.belo_client_id,
                      client_secret=settings.belo_client_secret, use_fixed_client=not paste)
    return BeloLink(store, oauth, reader or SdkMcpReader(), clock, redirect_uri,
                    paste_mode=paste, paste_allowed_hashes=allowed, write_allowed_hashes=write_allowed,
                    email_salt=settings.session_salt, write_open_to_all=settings.belo_write_open_to_all)


def build_container(settings: Settings, *, clock: Callable[[], datetime] | None = None, llm: LLMClient | None = None,
                    prices: PriceFeed | None = None, belo: SimulatedBelo | None = None,
                    operator: BeloOperator | None = None, reader: BeloReader | None = None,
                    invites: InviteIssuer | None = None, verifier: Verifier | None = None,
                    notifier: Notifier | None = None, telegram_api=None,
                    id_verifier: IdentityVerifier | None = None, belo_mcp_reader: McpReader | None = None,
                    belo_http_factory: Callable[[], httpx.AsyncClient] | None = None,
                    vault_writer=None, vault_balances=None, transfer_client=None, transfer_sessions=None,
                    transfer_clock: Callable[[], datetime] | None = None,
                    proposals: ProposalStore | None = None, twin: TwinReader | None = None) -> tuple[Container, Scheduler]:
    clock = clock or default_clock(settings)
    _ensure_dir(settings.db_path)
    guard_registry(settings, clock())
    ledger = Ledger(settings.db_path)
    if belo is None:
        _ensure_dir(settings.sim_db_path)
        belo = SimulatedBelo(settings.sim_db_path, clock, settings.sim_yield_month_bps)
    reader = reader or belo
    operator = operator or belo
    sim_operator = operator
    if prices is None:
        # la tasa fija de ejemplo solo se tolera con dinero simulado; con un proveedor real, fail-closed
        price_settings = settings if reader.provider == "simulated" else replace(settings, ars_static_fallback_rate=None)
        prices = BeloPublicPriceFeed(price_settings, clock, store=ledger)
    llm = llm or build_llm(settings)
    if isinstance(llm, DeepSeekClient) and llm.space_info is None:
        def space_info(space_id: str) -> tuple[str, str | None] | None:
            row = ledger.space(space_id)
            return (row["kind"], row["created_ip_hash"]) if row else None

        llm.space_info = space_info      # el presupuesto distingue demo de owner y agrupa los espacios demo por IP
    belo_link = build_belo_link(settings, clock, belo_mcp_reader, belo_http_factory)
    real: RealBelo | None = None
    if belo_link is not None:
        # Con el vínculo, un espacio owner lee SUS datos reales de belo y el resto sigue con el simulador. Las propuestas
        # de sus cortes viven en el archivo del vínculo y se superponen al estado de las intenciones.
        proposals = proposals or ProposalStore(belo_link.store.conn)
        real = RealBelo(belo_link, clock, lambda sid: ledger.has_provider_movements(sid, "mcp"), proposals)
        if reader.provider == "simulated":
            reader = RoutedReader(reader, real)
    if proposals is not None:
        ledger.status_overlay = proposals.overlay       # la propuesta abierta se ve `proposed`, no `queued`
    # Transferencias reales por belo (apagadas por defecto): comparten el vínculo de escritura. Con ellas, el operador enruta:
    # el simulador para la demo y `TransferService` para un espacio real.
    # Dinero real: estas piezas miden el tiempo con el reloj del sistema, nunca con el de la demo (`DEMO_CLOCK_START`, que
    # además la configuración no deja combinar con las transferencias). Solo una prueba puede inyectar `transfer_clock`.
    transfers = None
    write_access = None
    write_link = None
    if (settings.orders_transfer_enabled or settings.orders_swap_enabled) and real is not None:
        real_clock = transfer_clock or (lambda: datetime.now(UTC))
        pair_band = getattr(prices, "pair_band", None)         # el bid/ask público de belo con que se compara un cambio
        write_link = build_write_link(settings, real_clock)
        write_access = build_write_access(settings, write_link, real_clock)    # el permiso de escritura desde la web
        transfers = build_transfers(settings, ledger, write_link, clock=real_clock,
                                    client=transfer_client, session_factory=transfer_sessions, band=pair_band,
                                    read_linked=real.linked, write_permitted=belo_link.write_permitted)
    if transfers is not None:
        from apoyo.domain import WalletCapabilities
        real.write_capabilities = lambda sid: frozenset(
            ({WalletCapabilities.TRANSFER} if transfers.can_transfer(sid) else set())
            | ({WalletCapabilities.SWAP} if transfers.can_swap(sid) else set()))
        operator = RoutedOperator(sim_operator, transfers, real.active)
    observer = Observer(ledger, reader, settings, clock, real)
    executor = Executor(ledger, operator, settings, clock)

    # Telegram: con TELEGRAM_MODE=off los puertos quedan en sus Null y no existe bot.
    views = AppViews()
    bot: TelegramBot | None = None
    runtime: TelegramRuntime | None = None
    on = settings.telegram_mode != "off"
    api = (telegram_api or BotApi(settings.telegram_bot_token)) if on else None
    identity = BotIdentity(settings.telegram_bot_username)
    if on:
        outbox = Outbox(ledger, api, clock)
        notifier = notifier or TelegramNotifier(ledger, api, views, clock, outbox)
        invites = invites or TelegramInviteIssuer(ledger, settings, identity, clock)
    notifier = notifier or NullNotifier()
    invites = invites or NullInviteIssuer()
    guardian = Guardian(ledger, reader, executor, observer, prices, settings, clock, notifier)
    decider = GuardianDecider(guardian, notifier, transfers.acceptance_phrase if transfers is not None else None)
    assistant = AssistantService(settings.assistant_db_path)
    pipeline = Pipeline(ledger, observer, guardian, prices, settings, clock, notifier, proposals, transfers, assistant)

    verification = VerificationService(ledger, notifier, clock)   # la palabra no depende de Telegram: la demo la usa
    verifier = verifier or verification

    async def seed_space(space_id: str) -> None:
        await seed_persona(ledger, belo, space_id, clock())

    async def seed_owner(space_id: str) -> None:
        await seed_owner_space(ledger, belo, space_id, clock())

    if id_verifier is None and settings.firebase_project_id:
        id_verifier = FirebaseVerifier(settings.firebase_project_id)

    async def draft(text: str, space_id: str | None):
        names = [b["display_name"] for b in ledger.beneficiaries(space_id)] if space_id else []
        return await draft_mandate(llm, text, space_id, names, _signed_threshold_usd(ledger, space_id))

    async def categorize(merchant: str, space_id: str | None):
        return await categorize_expense(llm, merchant, space_id)

    expenses = ExpenseService(ledger, prices, clock, notifier, categorize)

    async def classify(text: str, space_id: str | None):
        return await classify_message(llm, text, space_id)

    async def interpret(text: str, targets, space_id: str | None):
        return await interpret_order(llm, text, targets, space_id)

    orders = OrderService(ledger, pipeline, interpret, views.intent_text, transfers)

    if on:
        bot = TelegramBot(ledger=ledger, transport=api, decider=decider, verifier=verifier, draft_mandate=draft,
                          views=views, clock=clock, settings=settings, outbox=outbox, classify=classify,
                          expenses=expenses, orders=orders)
        runtime = TelegramRuntime(settings, api, bot, ledger, identity)

    shortfall_store = ShortfallStore(settings.shortfall_db_path)
    shortfall = ShortfallService(ledger, shortfall_store, prices, notifier, settings, clock,
                                 guardian.read_balance,
                                 lambda sid: proposal_mode(capabilities_of(reader, sid)) or (real is not None and real.active(sid)))

    async def bag_vaults(space_id: str):
        from apoyo.api.presenter import Presenter     # las alcancías se leen igual que para «dónde ahorrar»
        return await Presenter(container).saving_vaults(space_id)

    twin = twin or build_twin(settings, clock)       # lectura de Twin en Arbitrum; None con TWIN_ENABLED=0
    bag_store = BagStore(settings.bag_db_path)
    bag = BagService(ledger, bag_store, settings, clock, notifier, bag_vaults,
                     lambda sid: real is not None and real.linked(sid), lambda sid: container.capabilities(sid),
                     twin.belo_fx_cost if twin is not None else None)
    activity = SessionActivity()
    revocations = SessionRevocations(settings.session_revocations_db_path)
    revocations.prune(clock(), timedelta(seconds=settings.session_ttl_seconds))
    vault_moves = build_vault_moves(settings, ledger, clock, belo_link, writer=vault_writer, balances=vault_balances)
    onboarding = OnboardingStore(settings.onboarding_db_path)
    account = AccountEraser(
        ledger, clock, link_store=belo_link.store if belo_link is not None else None, proposals=proposals, sim=belo,
        moves_stores=_moves_stores(settings, write_link, vault_moves),
        transfer_store=transfers.store if transfers is not None else _existing_transfer_store(settings),
        bag_store=bag_store, shortfall_store=shortfall_store, onboarding=onboarding, real=real, assistant_store=assistant,
        vault_in_flight=_vault_in_flight(vault_moves))
    container = Container(settings=settings, ledger=ledger, reader=reader, controls=belo, prices=prices,
                          guardian=guardian, pipeline=pipeline, clock=clock, seed_space=seed_space,
                          draft_mandate=draft, llm_status=llm.status, decider=decider, verification=verification,
                          invites=invites, telegram_updates=bot, telegram_runtime=runtime,
                          telegram_health=runtime.status if runtime else (lambda: "off"),
                          llm_model=lambda: getattr(llm, "served_model", None) or settings.llm_model,
                          notifier=notifier, verifier=verifier, identity=id_verifier, seed_owner_space=seed_owner,
                          expenses=expenses, belo_link=belo_link, real=real, vault_moves=vault_moves,
                          shortfall=shortfall, orders=orders, activity=activity, revocations=revocations, proposals=proposals,
                          bag=bag, twin=twin, transfers=transfers, write_access=write_access,
                          onboarding=onboarding, account=account, assistant=assistant)
    views.bind(container)
    jobs = [vault_moves.poll_open] if vault_moves is not None else []     # el sondeo no depende de que alguien mire la web
    if transfers is not None:
        jobs.append(transfers.poll_open)       # lo que belo aprueba o rechaza en su app se cierra aunque nadie mire
    return container, Scheduler(pipeline, ledger, settings, clock, expenses, jobs, shortfall, activity, bag)


def _on_disk(path: str) -> bool:
    return path != ":memory:" and os.path.exists(path)


def _moves_stores(settings: Settings, write_link, vault_moves) -> tuple:
    """Los archivos de dinero real donde puede haber un token de escritura o movimientos de la persona. Si nada los
    compuso pero el archivo existe en disco (la función se apagó después de usarse), se abre igual: borrar la cuenta no
    depende de qué esté encendido hoy."""
    stores = [s for s in (write_link.store if write_link is not None else None,
                          vault_moves.store if vault_moves is not None else None) if s is not None]
    if not stores and _on_disk(settings.belo_moves_db_path):
        from apoyo.vault_moves.store import MovesStore
        stores.append(MovesStore(settings.belo_moves_db_path))
    return tuple(stores)


def _vault_in_flight(vault_moves):
    """¿Algún movimiento a alcancía del espacio empezó y belo todavía no lo cerró? None si los movimientos están apagados."""
    if vault_moves is None:
        return None
    from apoyo.vault_moves.state import derive_from_store

    return lambda space_id, now: any(derive_from_store(vault_moves.store, m, now).in_flight
                                     for m in vault_moves.store.moves(space_id))


def _existing_transfer_store(settings: Settings):
    if not _on_disk(settings.orders_transfer_db_path):
        return None
    from apoyo.transfers.store import TransferStore
    return TransferStore(settings.orders_transfer_db_path)


def _signed_threshold_usd(ledger: Ledger, space_id: str | None) -> int | None:
    """Umbral de aprobación del plan firmado (USD enteros), o None si no hay plan: es el techo de lo que un borrador sugiere."""
    row = ledger.latest_mandate(space_id) if space_id else None
    if row is None:
        return None
    minor = json.loads(row["rules_json"]).get("approval_threshold_minor")
    return minor // 100 if isinstance(minor, int) and minor > 0 else None


def create_app(settings: Settings | None = None, **overrides) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.validate_for_startup()
    container, scheduler = build_container(settings, **overrides)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # precalienta el feed de precios sin bloquear el arranque si Belo no responde
        warm = asyncio.create_task(container.prices.refresh())
        scheduler.start()
        if container.telegram_runtime is not None:
            container.telegram_runtime.start()
        try:
            yield
        finally:
            warm.cancel()
            if container.telegram_runtime is not None:
                await container.telegram_runtime.stop()
            await scheduler.stop()

    app = FastAPI(title="Apoyo con propósito", lifespan=lifespan)
    app.state.container = container
    app.state.scheduler = scheduler
    install(app)

    @app.get("/api/health")
    def legacy_health() -> dict[str, str]:
        return {"status": "ok"}

    return app
