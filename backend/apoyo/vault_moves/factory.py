"""Construcción del servicio de movimientos reales. Es el único sitio que ata `belo_write` con el resto de la app.

Con `VAULT_MOVES_ENABLED` apagado no se abre ningún archivo ni se construye ningún cliente: devuelve None.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime, timedelta

from apoyo.belo_write.cipher import WriteTokenCipher
from apoyo.belo_write.mcp_adapter import McpVaultWriter, SdkSessionFactory, SessionFactory
from apoyo.belo_write.port import VaultWriter
from apoyo.belo_write.tools import ToolsConfigError, WriteToolsConfig
from apoyo.config import ConfigError, Settings

from .link import WriteLink
from .policy import Limits
from .ports import BalanceSource, LedgerSources, LinkBalances
from .service import VaultConfig, VaultMoveService
from .store import MovesStore


class _NoBalances:
    async def balance_minor(self, space_id: str, currency: str) -> int | None:
        return None


def limits_from(settings: Settings) -> Limits:
    return Limits(first_time_count=settings.vault_first_time_count,
                  first_time_cap_minor=settings.vault_first_time_cap_minor,
                  per_move_cap_minor=settings.vault_per_move_cap_minor,
                  daily_cap_minor=settings.vault_daily_cap_minor,
                  monthly_cap_minor=settings.vault_monthly_cap_minor)


def build_vault_moves(settings: Settings, ledger, clock: Callable[[], datetime], belo_link=None, *,
                      writer: VaultWriter | None = None, session_factory: SessionFactory | None = None,
                      balances: BalanceSource | None = None) -> VaultMoveService | None:
    if not settings.vault_moves_enabled:
        return None
    cipher = WriteTokenCipher.build(settings.belo_write_token_key)
    if cipher is None:
        raise ConfigError("BELO_WRITE_TOKEN_KEY no es una llave Fernet válida.")
    try:
        tools = WriteToolsConfig.parse(settings.belo_write_tools)
    except ToolsConfigError as exc:
        raise ConfigError(str(exc)) from None
    parent = os.path.dirname(settings.belo_moves_db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    store = MovesStore(settings.belo_moves_db_path)
    link = WriteLink(store, cipher, clock)
    space_id = settings.vault_moves_space_id
    writer = writer or McpVaultWriter(tools, lambda: link.access_token(space_id), session_factory or SdkSessionFactory(),
                                      clock)
    config = VaultConfig(enabled=True, space_id=space_id, limits=limits_from(settings),
                         code_window=timedelta(minutes=settings.vault_code_window_minutes),
                         policy_version=settings.policy_version)
    return VaultMoveService(store=store, writer=writer, sources=LedgerSources(ledger, clock),
                            balances=balances or (LinkBalances(belo_link) if belo_link is not None else _NoBalances()),
                            link=link, config=config, clock=clock, kill_switch_file=settings.kill_switch_file)
