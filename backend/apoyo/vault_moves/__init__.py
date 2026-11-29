"""Movimientos reales del ahorro a una alcancía de belo (ADR-0002, diseño en spec/features/002-mover-a-alcancia).

Es el único paquete que importa `apoyo.belo_write`. Lo construye la raíz de composición (`apoyo.app`) mediante
`build_vault_moves`; la API solo conoce el puerto de `apoyo.vault_contract`.
"""

from .factory import build_vault_moves, build_write_access, build_write_link
from .service import VaultConfig, VaultMoveService

__all__ = ["build_vault_moves", "build_write_access", "build_write_link", "VaultConfig", "VaultMoveService"]
