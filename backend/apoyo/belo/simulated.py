"""SimulatedBelo: imita al proveedor (cuenta USD, Visa virtual, pago transfronterizo, dólares digitales).

Su base es OTRA conexión/archivo que el registro del agente: el registro nunca es la verdad del proveedor.
Misma `idempotency_key` => misma respuesta, sin mover dinero dos veces.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal

from apoyo.domain import CapabilitySet, WalletCapabilities, iso, parse_iso
from apoyo.domain.purge import purge_rows
from apoyo.domain.sqlite_lock import LockedConnection

from .port import (
    Balance,
    CardDeclined,
    DestinationRef,
    GoalYield,
    OperationReceipt,
    Payment,
    ProviderMovement,
    RailInfo,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sim_balances (space_id TEXT, pocket TEXT CHECK (pocket IN ('main','goal')), currency TEXT,
  amount_minor INTEGER NOT NULL, PRIMARY KEY (space_id, pocket, currency)) STRICT;
CREATE TABLE IF NOT EXISTS sim_movements (external_id TEXT PRIMARY KEY, space_id TEXT NOT NULL, direction TEXT NOT NULL,
  amount_minor INTEGER NOT NULL, currency TEXT NOT NULL, counterparty TEXT, description TEXT, provider_ref TEXT,
  occurred_at TEXT NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS sim_operations (idempotency_key TEXT PRIMARY KEY, space_id TEXT NOT NULL,
  provider_ref TEXT NOT NULL, status TEXT NOT NULL, response_json TEXT NOT NULL, created_at TEXT NOT NULL) STRICT;
"""

_TOKEN = {"ARS": "ARGt", "PEN": "PERt", "USD": "USDT", "USDT": "USDT", "USDC": "USDC"}
# Lo que el simulador de la demo hace de verdad: lee saldo, movimientos y la alcancía de la meta con su rendimiento, y
# mueve dinero (pagos, transferencias y la conversión a dólares digitales). No simula libreta de contactos, direcciones de
# depósito, depósitos a una alcancía real ni congelar la tarjeta: esas funciones no existen en la demo.
SIMULATED_CAPABILITIES: CapabilitySet = frozenset({
    WalletCapabilities.READ_BALANCES, WalletCapabilities.READ_TRANSACTIONS, WalletCapabilities.READ_VAULTS,
    WalletCapabilities.READ_VAULT_YIELDS, WalletCapabilities.TRANSFER, WalletCapabilities.SWAP,
    WalletCapabilities.MOVE_BETWEEN_VAULTS,
})
PERSONAS = {"demo_default": {"goal_usdt_minor": 540_000_000}, "owner": {"goal_usdt_minor": 0}}


class SimulatedBelo:
    provider = "simulated"

    def __init__(self, path: str = ":memory:", clock: Callable[[], datetime] | None = None,
                 yield_month_bps: int = 30) -> None:
        raw = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        raw.row_factory = sqlite3.Row
        # Una sola conexión para endpoints, scheduler y observador: todo acceso va serializado por su candado, y las
        # secciones «comprobar → BEGIN → COMMIT» lo retienen enteras (sin él, dos hilos chocaban en el BEGIN).
        self.conn = LockedConnection(raw)
        self.conn.executescript(_SCHEMA)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._yield_bps = yield_month_bps

    def capabilities(self, space_id: str) -> CapabilitySet:
        return SIMULATED_CAPABILITIES

    def purge_space(self, space_id: str) -> dict[str, int]:
        """Borrado de cuenta: saldos, movimientos y operaciones simuladas del espacio."""
        s = (space_id,)
        return purge_rows(self.conn, [("sim_balances", "space_id=?", s), ("sim_movements", "space_id=?", s),
                                      ("sim_operations", "space_id=?", s)])

    # ------------------------------------------------------------------ DemoControls
    async def seed_space(self, space_id: str, persona_key: str) -> None:
        goal = PERSONAS[persona_key]["goal_usdt_minor"]
        self.conn.execute("INSERT OR IGNORE INTO sim_balances VALUES(?,?,?,?)", (space_id, "main", "USD", 0))
        self.conn.execute("INSERT OR IGNORE INTO sim_balances VALUES(?,?,?,?)", (space_id, "goal", "USDT", goal))

    async def inject_income(self, space_id: str, amount_minor: int, currency: str, client_request_id: str,
                            counterparty: str | None = None) -> str:
        ext = f"inc-{space_id}-{client_request_id}"
        with self.conn.lock:
            if self.conn.execute("SELECT 1 FROM sim_movements WHERE external_id=?", (ext,)).fetchone():
                return ext
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self._add_balance(space_id, "main", currency, amount_minor)
                self.conn.execute(
                    "INSERT INTO sim_movements VALUES(?,?,?,?,?,?,?,?,?)",
                    (ext, space_id, "in", amount_minor, currency, counterparty or "Cliente EE. UU. (simulado)",
                     "Cobro simulado", None, iso(self._clock())))
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            return ext

    async def inject_card_purchase(self, space_id: str, *, merchant: str, amount_minor: int, currency: str,
                                   usd_debit_minor: int, client_request_id: str) -> str:
        """Una compra con la Visa virtual: sale de la cuenta en USD y queda en la actividad con comercio y monto en la
        moneda del comercio. Sin saldo, la tarjeta la rechaza."""
        ext = f"card-{space_id}-{client_request_id}"
        with self.conn.lock:
            if self.conn.execute("SELECT 1 FROM sim_movements WHERE external_id=?", (ext,)).fetchone():
                return ext
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                if usd_debit_minor <= 0 or self._main_usd(space_id) < usd_debit_minor:
                    raise CardDeclined("saldo insuficiente (simulado)")
                self._add_balance(space_id, "main", "USD", -usd_debit_minor)
                self.conn.execute(
                    "INSERT INTO sim_movements VALUES(?,?,?,?,?,?,?,?,?)",
                    (ext, space_id, "out", amount_minor, currency, merchant, "Compra con la tarjeta (simulada)",
                     f"card_{uuid.uuid4().hex[:16]}", iso(self._clock())))
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            return ext

    # ------------------------------------------------------------------ BeloReader
    async def list_movements(self, space_id: str, since: datetime) -> list[ProviderMovement]:
        rows = self.conn.execute(
            "SELECT * FROM sim_movements WHERE space_id=? AND occurred_at>=? ORDER BY occurred_at, rowid",
            (space_id, iso(since))).fetchall()
        return [ProviderMovement(r["external_id"], r["direction"], r["amount_minor"], r["currency"], r["counterparty"],
                                 r["description"], parse_iso(r["occurred_at"]), r["provider_ref"], dict(r)) for r in rows]

    async def get_balances(self, space_id: str) -> list[Balance]:
        rows = self.conn.execute("SELECT * FROM sim_balances WHERE space_id=?", (space_id,)).fetchall()
        return [Balance(r["pocket"], r["currency"], r["amount_minor"]) for r in rows]

    async def get_goal_yield(self, space_id: str, month: str) -> GoalYield | None:
        """floor(saldo de la meta × bps / 10000) en USDT. Solo se muestra: no acredita nada."""
        try:
            row = self.conn.execute(
                "SELECT amount_minor FROM sim_balances WHERE space_id=? AND pocket='goal' AND currency='USDT'",
                (space_id,)).fetchone()
        except sqlite3.Error:
            return None
        if row is None:
            return None
        return GoalYield((row["amount_minor"] * self._yield_bps) // 10_000, "USDT", True, self._clock())

    # ------------------------------------------------------------------ BeloOperator
    async def pay_bill(self, space_id: str, *, destination: DestinationRef, payment: Payment,
                       reference: str, idempotency_key: str) -> OperationReceipt:
        return self._operate(space_id, payment, idempotency_key, f"Visa virtual · {destination.label}", None)

    async def send_transfer(self, space_id: str, *, destination: DestinationRef, payment: Payment,
                            reference: str, idempotency_key: str) -> OperationReceipt:
        return self._operate(space_id, payment, idempotency_key, f"Transferencia (simulada) · {destination.label}", None)

    async def convert_to_goal(self, space_id: str, *, payment: Payment, to_asset: str,
                              idempotency_key: str) -> OperationReceipt:
        return self._operate(space_id, payment, idempotency_key, f"Dólares digitales ({to_asset}) · meta", to_asset)

    async def get_operation(self, space_id: str, idempotency_key: str) -> OperationReceipt | None:
        row = self.conn.execute("SELECT * FROM sim_operations WHERE idempotency_key=? AND space_id=?",
                                (idempotency_key, space_id)).fetchone()
        return self._receipt_from(row["response_json"]) if row else None

    # ------------------------------------------------------------------ interno
    def _add_balance(self, space_id: str, pocket: str, currency: str, delta: int) -> None:
        self.conn.execute("INSERT OR IGNORE INTO sim_balances VALUES(?,?,?,0)", (space_id, pocket, currency))
        self.conn.execute("UPDATE sim_balances SET amount_minor=amount_minor+? WHERE space_id=? AND pocket=? AND currency=?",
                          (delta, space_id, pocket, currency))

    def _main_usd(self, space_id: str) -> int:
        r = self.conn.execute("SELECT amount_minor FROM sim_balances WHERE space_id=? AND pocket='main' AND currency='USD'",
                              (space_id,)).fetchone()
        return r["amount_minor"] if r else 0

    def _operate(self, space_id: str, payment: Payment, key: str, description: str,
                 goal_asset: str | None) -> OperationReceipt:
        with self.conn.lock:
            prev = self.conn.execute("SELECT * FROM sim_operations WHERE idempotency_key=?", (key,)).fetchone()
            if prev:
                return self._receipt_from(prev["response_json"])
            ref = f"sim_{uuid.uuid4().hex[:16]}"
            now = self._clock()
            rail = RailInfo(_TOKEN.get(goal_asset or payment.pay_currency, "USDT"), "arbitrum", True,
                            str(payment.rate) if payment.rate is not None else None, None, "simulated", None)
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                if payment.debit_minor <= 0 or self._main_usd(space_id) < payment.debit_minor:
                    receipt = OperationReceipt("failed", None, None, None, rail, "INSUFFICIENT_FUNDS",
                                               {"reason": "saldo insuficiente (simulado)"})
                    status = "failed"
                else:
                    self._add_balance(space_id, "main", "USD", -payment.debit_minor)
                    if goal_asset:
                        self._add_balance(space_id, "goal", goal_asset, payment.pay_minor)
                    self.conn.execute(
                        "INSERT INTO sim_movements VALUES(?,?,?,?,?,?,?,?,?)",
                        (f"out-{ref}", space_id, "out", payment.debit_minor, "USD", description, description, ref, iso(now)))
                    receipt = OperationReceipt("succeeded", ref, payment.pay_minor, goal_asset or payment.pay_currency,
                                               rail, None, {"simulated": True})
                    status = "succeeded"
                self.conn.execute("INSERT INTO sim_operations VALUES(?,?,?,?,?,?)",
                                  (key, space_id, ref, status, self._receipt_to(receipt), iso(now)))
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            return receipt

    @staticmethod
    def _receipt_to(r: OperationReceipt) -> str:
        d = {"outcome": r.outcome, "provider_ref": r.provider_ref, "received_minor": r.received_minor,
             "received_currency": r.received_currency, "error_code": r.error_code, "raw": r.raw,
             "rail": None if r.rail is None else {"token": r.rail.token, "simulated": r.rail.simulated,
                                                  "rate": r.rail.rate, "source": r.rail.source}}
        return json.dumps(d, sort_keys=True)

    @staticmethod
    def _receipt_from(text: str) -> OperationReceipt:
        d = json.loads(text)
        rail = None
        if d["rail"]:
            rail = RailInfo(d["rail"]["token"], "arbitrum", d["rail"]["simulated"], d["rail"]["rate"], None,
                            d["rail"]["source"], None)
        return OperationReceipt(d["outcome"], d["provider_ref"], d["received_minor"], d["received_currency"], rail,
                                d["error_code"], d["raw"])


__all__ = ["SimulatedBelo", "Decimal"]
