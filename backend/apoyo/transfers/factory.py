"""Construcción del servicio de transferencias. Con `ORDERS_TRANSFER_ENABLED` apagado no se abre ningún archivo ni se
construye ningún cliente: devuelve None."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from apoyo.belo_write.mcp_adapter import SdkSessionFactory, SessionFactory
from apoyo.belo_write.transfer import McpTransferClient, TransferPort
from apoyo.config import Settings, orders_space_of
from apoyo.ledger import Ledger

from .service import TransferService
from .store import TransferStore


def real_clock() -> datetime:
    return datetime.now(UTC)


def build_transfers(settings: Settings, ledger: Ledger, write_link, *, clock: Callable[[], datetime] | None = None,
                    client: TransferPort | None = None, session_factory: SessionFactory | None = None,
                    band=None, read_linked=None, write_permitted=None) -> TransferService | None:
    """`write_link`: el vínculo de escritura (`present`, `expired`, `scope`, `access_token`), un token por espacio.
    `clock` es el reloj del SISTEMA por defecto: con dinero real la vigencia de una cotización o de un token no se mide con
    el reloj anclado de la demo. `band`: lee el bid/ask público de un par (los cambios de moneda se comparan con él)."""
    if not (settings.orders_transfer_enabled or settings.orders_swap_enabled) or write_link is None:
        return None
    clock = clock or real_clock
    transfer_space = orders_space_of(settings.orders_transfer_space_id) if settings.orders_transfer_enabled else ""
    swap_space = orders_space_of(settings.orders_swap_space_id) if settings.orders_swap_enabled else ""
    client = client or McpTransferClient(write_link.access_token, session_factory or SdkSessionFactory(), clock)
    return TransferService(store=TransferStore(settings.orders_transfer_db_path), client=client, link=write_link,
                           ledger=ledger, clock=clock, kill_switch_file=settings.kill_switch_file,
                           transfer_space_id=transfer_space, swap_space_id=swap_space,
                           transfer_cap_minor=settings.orders_transfer_cap_minor, band=band,
                           read_linked=read_linked, write_permitted=write_permitted)
