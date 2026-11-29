"""Datos REALES de belo para un espacio `owner` con el vínculo de solo lectura activo.

Tres piezas, todas de lectura:
- `RealBelo`: movimientos, saldo, rendimiento de las alcancías, contactos, direcciones de depósito y el detalle de un
  movimiento reales (con caché de 60 s por espacio). Nada de aquí mueve dinero.
- `RoutedReader`: el `BeloReader` de la aplicación. Un espacio en modo real lee de belo; el resto, del simulador. La demo
  de Lucía y las cuentas sin vínculo nunca pasan por belo.
- `ProposalStore`: el corte sobre cobros reales NO ejecuta: cada línea del reparto queda como PROPUESTA. El estado vive
  en el archivo sqlite del vínculo (no en el registro append-only, cuya huella exigiría recrearlo).

Ciclo de una propuesta (la fase siguiente solo agrega las transiciones; hoy nada sale de `proposed`):

    proposed ──(vence el mes de negocio)──▶ se ve como `expired` (derivado, no se escribe)
    proposed ──(fase siguiente: la persona la confirma en belo)──▶ converted  ──▶ el registro manda (queued → executed)
    proposed ──(la persona la descarta)──▶ dismissed  ──▶ se ve como `rejected`

Mientras la fila está en `proposed`, `overlay` pinta como `proposed` a la intención que el registro ve `queued`; con eso
`Guardian.execute_intent` (que solo avanza lo `queued`) se niega a ejecutarla. Convertirla es cambiar su fila, sin tocar
el registro: la intención ya lleva su `idempotency_key`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any

from apoyo.domain import READ_CAPABILITIES, CapabilitySet, capabilities_of, iso, parse_iso
from apoyo.domain.purge import purge_rows
from apoyo.domain.sqlite_lock import LockedConnection

from . import mcp_normalize as norm
from .mcp_link import BeloLink, capabilities_from_scopes
from .port import Balance, GoalYield, ProviderMovement

log = logging.getLogger("apoyo.belo_real")

SYNC_TTL = timedelta(seconds=60)
PROPOSAL_STATES = ("proposed", "converted", "dismissed")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS belo_proposal_cut (cut_run_id TEXT PRIMARY KEY, space_id TEXT NOT NULL,
  created_at TEXT NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS belo_proposal (intent_id TEXT PRIMARY KEY, cut_run_id TEXT NOT NULL,
  space_id TEXT NOT NULL, state TEXT NOT NULL CHECK (state IN ('proposed','converted','dismissed')),
  valid_until TEXT NOT NULL, execution_ref TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL) STRICT;
CREATE INDEX IF NOT EXISTS ix_belo_proposal_cut ON belo_proposal(cut_run_id);
"""


class ProposalStore:
    """Cortes en modo propuesta y el estado de cada una de sus líneas."""

    def __init__(self, conn: LockedConnection) -> None:
        self._conn = conn
        conn.executescript(_SCHEMA)

    def add_cut(self, space_id: str, cut_run_id: str, intents: list[tuple[str, datetime]], now: datetime) -> None:
        """Marca el corte como propuesta y deja cada intención en `proposed` hasta `valid_until`. Todo o nada."""
        with self._conn.lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute("INSERT OR IGNORE INTO belo_proposal_cut VALUES(?,?,?)",
                                   (cut_run_id, space_id, iso(now)))
                for intent_id, valid_until in intents:
                    self._conn.execute(
                        "INSERT OR IGNORE INTO belo_proposal VALUES(?,?,?,'proposed',?,NULL,?,?)",
                        (intent_id, cut_run_id, space_id, iso(valid_until), iso(now), iso(now)))
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def purge_space(self, space_id: str) -> dict[str, int]:
        """Borrado de cuenta: los cortes en modo propuesta del espacio y el estado de cada línea."""
        s = (space_id,)
        return purge_rows(self._conn, [("belo_proposal", "space_id=?", s), ("belo_proposal_cut", "space_id=?", s)])

    def is_proposal_cut(self, cut_run_id: str) -> bool:
        return self._conn.execute("SELECT 1 FROM belo_proposal_cut WHERE cut_run_id=?", (cut_run_id,)).fetchone() is not None

    def overlay(self, statuses: dict[str, str], now: datetime) -> dict[str, str]:
        """Estado visible de cada intención: lo que el registro ve `queued` y es una propuesta abierta pasa a
        `proposed` (o `expired` si ya venció su mes, o `rejected` si la persona la descartó). Lo demás no cambia."""
        if "queued" not in statuses.values():
            return statuses
        rows = self._conn.execute("SELECT intent_id, state, valid_until FROM belo_proposal WHERE state<>'converted'").fetchall()
        if not rows:
            return statuses
        out, stamp = dict(statuses), iso(now)
        for r in rows:
            if out.get(r["intent_id"]) != "queued":
                continue
            out[r["intent_id"]] = "rejected" if r["state"] == "dismissed" else "expired" if stamp >= r["valid_until"] \
                else "proposed"
        return out


@dataclass
class _Cached:
    at: datetime
    since: datetime
    movements: list[ProviderMovement]


class RealBelo:
    """Lectura real de un espacio vinculado. `has_history` dice si el registro ya tiene movimientos reales del espacio:
    así un espacio sigue en modo real (y sus cortes en modo propuesta) aunque el vínculo se pierda o se desconecte."""

    def __init__(self, link: BeloLink, clock: Callable[[], datetime], has_history: Callable[[str], bool],
                 proposals: ProposalStore) -> None:
        self.link, self._clock, self._has_history, self.proposals = link, clock, has_history, proposals
        self._moves: dict[str, _Cached] = {}
        self._moves_failed: dict[str, datetime] = {}
        self._balances: dict[str, tuple[datetime, list[Balance]]] = {}
        self._reads: dict[tuple[str, str, str], tuple[datetime, Any]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        # Capacidades de ESCRITURA que suma la raíz de composición (hoy `transfer`, con el vínculo de escritura vigente y su
        # permiso). Sin ella, el vínculo de lectura nunca declara escrituras.
        self.write_capabilities: Callable[[str], CapabilitySet] | None = None

    # ------------------------------------------------------------------ modo
    def linked(self, space_id: str) -> bool:
        return self.link.is_connected(space_id)

    def active(self, space_id: str) -> bool:
        """¿Los datos de este espacio son reales? Con vínculo activo o con movimientos reales ya observados."""
        return self.linked(space_id) or self._has_history(space_id)

    def capabilities(self, space_id: str) -> CapabilitySet:
        """Lo que esta billetera puede hacer en el espacio: las lecturas que cubren los permisos concedidos de verdad.
        Sin vínculo no puede nada. El vínculo de lectura no trae escrituras: solo las suma `write_capabilities`."""
        if not self.linked(space_id):
            return frozenset()
        caps = capabilities_from_scopes(self.link.granted_scopes(space_id))
        return caps | self.write_capabilities(space_id) if self.write_capabilities is not None else caps

    def capabilities_on_connect(self, space_id: str) -> CapabilitySet:
        """Lecturas que belo ofrece pero que el vínculo actual no cubre (sin vincular, o vinculado antes de pedir ese
        permiso): conectar o reconectar las habilita."""
        return READ_CAPABILITIES - self.capabilities(space_id)

    def forget(self, space_id: str) -> None:
        """Borrado de cuenta: nada de lo leído de belo para este espacio queda en memoria."""
        self.expire(space_id)
        self._locks.pop(space_id, None)

    def expire(self, space_id: str) -> None:
        """Descarta la caché del espacio: la próxima lectura va a belo (antes de cada corte)."""
        self._moves.pop(space_id, None)
        self._moves_failed.pop(space_id, None)
        self._balances.pop(space_id, None)
        for key in [k for k in self._reads if k[0] == space_id]:
            del self._reads[key]

    # ------------------------------------------------------------------ movimientos
    async def movements(self, space_id: str, since: datetime) -> list[ProviderMovement]:
        """Movimientos desde `since`. Caché de 60 s por espacio; si belo falla, el fallo también se recuerda 60 s y se
        entrega lo último que se leyó (el llamador no reintenta en cada apertura del panel)."""
        if not self.linked(space_id):
            return []
        async with self._locks.setdefault(space_id, asyncio.Lock()):
            now = self._clock()
            cached = self._moves.get(space_id)
            if cached and now - cached.at < SYNC_TTL and cached.since <= since:
                return cached.movements
            failed = self._moves_failed.get(space_id)
            if failed and now - failed < SYNC_TTL:
                return cached.movements if cached else []
            try:
                batch = await self.link.movements_since(space_id, since)
            except Exception:
                self._moves_failed[space_id] = now
                raise
            self._moves_failed.pop(space_id, None)
            for name in sorted(batch.unknown_types):
                log.warning("belo_tipo_ignorado %s", name)               # solo el nombre del tipo, nada más
            for code in sorted(batch.ignored_currencies):
                log.info("belo_moneda_ignorada %s", code)
            moves = [self._provider_movement(m) for m in batch.movements]
            self._moves[space_id] = _Cached(now, since, moves)
            return moves

    @staticmethod
    def _provider_movement(m: norm.RealMovement) -> ProviderMovement:
        # El crudo guarda solo lo necesario (nunca la respuesta entera de belo): tipo, moneda de origen y monto exacto.
        raw = {"type": m.kind, "currency": m.raw_currency, "amount": f"{Decimal(m.amount_minor) / 100:.2f}"}
        return ProviderMovement(external_id=m.id, direction="in" if m.direction == "in" else "out",
                                amount_minor=m.amount_minor, currency=m.currency, counterparty=m.counterparty,
                                description=m.description, occurred_at=m.occurred_at, provider_ref=m.id, raw=raw)

    # ------------------------------------------------------------------ saldo
    async def balances(self, space_id: str) -> list[Balance]:
        """Saldo disponible en dólares (USD + USDT + USDC, a 1:1) como la cuenta principal. Lanza si belo no responde."""
        now = self._clock()
        hit = self._balances.get(space_id)
        if hit and now - hit[0] < SYNC_TTL:
            return hit[1]
        rows = await self.link.balances(space_id)
        total = Decimal(0)
        for r in rows:
            amount = norm.to_decimal(r.get("available"))
            if r.get("currency") in norm.DOLLAR_CURRENCIES and amount is not None and amount > 0:
                total += amount
        cents = int((total * 100).to_integral_value(rounding=ROUND_DOWN))
        out = [Balance("main", "USD", cents)]
        self._balances[space_id] = (now, out)
        return out

    # ------------------------------------------------------------------ lectura ampliada (caché de 60 s por espacio)
    async def _memo(self, space_id: str, tool: str, arg: str, load: Callable[[], Awaitable[Any]]) -> Any:
        """Lo leído se reutiliza 60 s; un fallo (sin permiso incluido) no se guarda: la próxima apertura vuelve a intentar."""
        now = self._clock()
        key = (space_id, tool, arg)
        hit = self._reads.get(key)
        if hit and now - hit[0] < SYNC_TTL:
            return hit[1]
        value = await load()
        self._reads[key] = (now, value)
        return value

    async def vault_yields(self, space_id: str) -> dict:
        """Rendimiento real de las alcancías (`belo_get_vault`). Solo con vínculo; lanza si falta el permiso o belo falla."""
        return await self._memo(space_id, "vault_yields", "", lambda: self.link.vault_yields(space_id))

    async def contacts(self, space_id: str, search: str = "") -> list[dict]:
        return await self._memo(space_id, "contacts", search.lower(), lambda: self.link.contacts(space_id, search))

    async def contact(self, space_id: str, contact_id: str) -> dict:
        return await self._memo(space_id, "contact", contact_id, lambda: self.link.contact(space_id, contact_id))

    async def deposit_addresses(self, space_id: str) -> list[dict]:
        return await self._memo(space_id, "deposit_addresses", "", lambda: self.link.deposit_addresses(space_id))

    async def transaction(self, space_id: str, transaction_id: str) -> dict:
        """Detalle y estado actual de un movimiento real. Caché corta: el estado cambia mientras se liquida."""
        return await self._memo(space_id, "transaction", transaction_id, lambda: self.link.transaction(space_id, transaction_id))


class RoutedReader:
    """`BeloReader` de la aplicación: lee de belo en un espacio real y del simulador en cualquier otro.

    `provider` sigue siendo «simulated»: es el del proveedor operador (el único que mueve dinero) y lo que la demo
    espera. Quien necesita el origen de un espacio concreto pregunta a `RealBelo.active`."""

    provider = "simulated"

    def __init__(self, sim, real: RealBelo) -> None:
        self._sim, self._real = sim, real

    def capabilities(self, space_id: str) -> CapabilitySet:
        if self._real.active(space_id):
            return self._real.capabilities(space_id)
        return capabilities_of(self._sim, space_id)

    async def list_movements(self, space_id: str, since: datetime) -> list[ProviderMovement]:
        if self._real.active(space_id):
            return await self._real.movements(space_id, since)
        return await self._sim.list_movements(space_id, since)

    async def get_balances(self, space_id: str) -> list[Balance]:
        if self._real.active(space_id):
            return await self._real.balances(space_id)
        return await self._sim.get_balances(space_id)

    async def get_goal_yield(self, space_id: str, month: str) -> GoalYield | None:
        if self._real.active(space_id):
            return None                     # el rendimiento es del simulador; con datos reales no se inventa uno
        return await self._sim.get_goal_yield(space_id, month)


__all__ = ["PROPOSAL_STATES", "ProposalStore", "RealBelo", "RoutedReader", "SYNC_TTL", "parse_iso"]
