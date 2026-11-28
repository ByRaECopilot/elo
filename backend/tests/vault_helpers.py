"""Utilidades de los tests de movimientos reales: servicio armado sobre el escritor falso y un registro de fuentes falso."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

from cryptography.fernet import Fernet

from apoyo.belo_write.cipher import WriteTokenCipher
from apoyo.belo_write.fake import FakeVaultWriter
from apoyo.belo_write.port import VaultInfo
from apoyo.vault_moves.link import WriteLink, import_write_link
from apoyo.vault_moves.policy import Limits, SourceFacts
from apoyo.vault_moves.service import VaultConfig, VaultMoveService
from apoyo.vault_moves.store import MovesStore

SPACE = "space-owner"
WRITE_KEY = Fernet.generate_key().decode()
LIMITS = Limits(first_time_count=1, first_time_cap_minor=100, per_move_cap_minor=500, daily_cap_minor=1_000,
                monthly_cap_minor=3_000)
GOOD_SCOPE = "vaults:read vaults:write"


class FakeSources:
    """Registro principal falso: solo lo que el servicio lee."""

    def __init__(self, clock, kind: str = "owner") -> None:
        self.clock, self.kind, self.paused = clock, kind, False
        self.intents: dict[str, SourceFacts] = {}

    def space_kind(self, space_id):
        return self.kind if space_id == SPACE else None

    def timezone(self, space_id):
        return "America/Lima"

    def space_paused(self, space_id):
        return self.paused

    def add(self, intent_id: str, amount_minor: int = 6_000, status: str = "executed", kind: str = "savings_conversion",
            created_at: datetime | None = None, space_id: str = SPACE) -> str:
        self.intents[intent_id] = SourceFacts(space_id, kind, status, created_at or self.clock() + timedelta(minutes=1),
                                              amount_minor)
        return intent_id

    def source(self, space_id, intent_id):
        facts = self.intents.get(intent_id)
        return facts if facts and facts.space_id == space_id else None

    def eligible(self, space_id):
        return [(i, f) for i, f in self.intents.items()
                if f.kind == "savings_conversion" and f.status in ("executed", "proposed")]


class FakeBalances:
    def __init__(self, minor: int | None = 10_000, raises: bool = False) -> None:
        self.minor, self.raises, self.calls = minor, raises, 0

    async def balance_minor(self, space_id, currency):
        self.calls += 1
        if self.raises:
            raise ConnectionError("sin saldo")
        return self.minor


class YieldingWriter(FakeVaultWriter):
    """Cede el turno al bucle en cada llamada: así dos solicitudes concurrentes se intercalan de verdad."""

    async def list_vaults(self):
        await asyncio.sleep(0)
        return await super().list_vaults()

    async def initiate_deposit(self, **kw):
        await asyncio.sleep(0)
        return await super().initiate_deposit(**kw)


@dataclass
class Env:
    tmp: Path
    clock: object
    writer: FakeVaultWriter
    sources: FakeSources
    balances: FakeBalances
    store: MovesStore
    link: WriteLink
    service: VaultMoveService
    kill_file: str
    limits: Limits = LIMITS
    extra: list = field(default_factory=list)

    @property
    def db_path(self) -> str:
        return str(self.tmp / "belo_moves.sqlite")

    def kill(self) -> None:
        Path(self.kill_file).write_text("1")

    def make_service(self, writer=None, limits=None, store=None, balances=None) -> VaultMoveService:
        """Otra instancia del servicio sobre el MISMO archivo (dos procesos)."""
        store = store or MovesStore(self.db_path)
        link = WriteLink(store, WriteTokenCipher(WRITE_KEY), self.clock)
        cfg = replace(self.service.cfg, limits=limits or self.limits)
        svc = VaultMoveService(store=store, writer=writer or self.writer, sources=self.sources,
                               balances=balances or self.balances, link=link, config=cfg, clock=self.clock,
                               kill_switch_file=self.kill_file)
        self.extra.append(store)
        return svc

    def relink(self, scope: str = GOOD_SCOPE) -> None:
        import_write_link(self.store, WriteTokenCipher(WRITE_KEY), SPACE,
                          {"access_token": "tok-escritura", "expires_in": 3600, "scope": scope}, self.clock())


def make_env(tmp_path, clock, *, writer=None, variant: str = "code_in_elo", limits: Limits = LIMITS,
             balance: int | None = 10_000, vaults=None, link: bool = True) -> Env:
    vaults = vaults or [VaultInfo("vault-1", "Viaje", "USDT", 500)]
    writer = writer or YieldingWriter(second_factor=variant, vaults=list(vaults))
    sources = FakeSources(clock)
    balances = FakeBalances(balance)
    store = MovesStore(str(tmp_path / "belo_moves.sqlite"))
    wl = WriteLink(store, WriteTokenCipher(WRITE_KEY), clock)
    kill_file = str(tmp_path / "KILL_SWITCH")
    cfg = VaultConfig(enabled=True, space_id=SPACE, limits=limits, code_window=timedelta(minutes=10),
                      policy_version="test.1")
    svc = VaultMoveService(store=store, writer=writer, sources=sources, balances=balances, link=wl, config=cfg,
                           clock=clock, kill_switch_file=kill_file)
    env = Env(tmp_path, clock, writer, sources, balances, store, wl, svc, kill_file, limits)
    if link:
        env.relink()
    return env


async def propose_pinned(env: Env, intent_id: str = "sav-1", amount_minor: int = 6_000, vault_ref: str = "vault-1"):
    """Fija la alcancía (si falta) y propone el ahorro. Devuelve la vista de la propuesta."""
    if env.store.latest_pin(SPACE) is None or env.store.latest_pin(SPACE)["vault_ref"] != vault_ref:
        await env.service.pin_vault(SPACE, vault_ref, "sess-1")
    if intent_id not in env.sources.intents:
        env.sources.add(intent_id, amount_minor)
    return await env.service.propose(SPACE, intent_id)


async def approve(env: Env, view, service: VaultMoveService | None = None):
    return await (service or env.service).decide(SPACE, view.id, "approve", view.proposal_sha256, "sess-1")
