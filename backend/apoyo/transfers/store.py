"""Registro propio de las transferencias reales (`belo_transfers.sqlite`): una sola tabla de EVENTOS, append-only.

Vive aparte del registro principal (protegido por huella de esquema). Cada orden se cuenta como una secuencia de eventos
(cotizada, ligada a su intención, confirmación iniciada, resultado de la confirmación, cierre); el estado se DERIVA de
ellos, nunca se edita. Dos triggers abortan UPDATE y DELETE.

Lo que cuenta como gastado en el tope del día: toda orden cuya confirmación se INICIÓ (se escribe antes de llamar a belo)
y que no terminó en `failed`/`confirm_not_sent` afirmados. Lo desconocido cuenta.
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from apoyo.domain import iso, parse_iso
from apoyo.domain.purge import purge_rows
from apoyo.domain.sqlite_lock import LockedConnection

SCHEMA_VERSION = 1
_SCHEMA = """
CREATE TABLE IF NOT EXISTS transfer_events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  id TEXT NOT NULL UNIQUE,
  order_ref TEXT NOT NULL,
  space_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('previewed','linked','confirm_started','confirm_not_sent','confirm_result',
                                     'closed','expired_before_confirm')),
  detail_json TEXT NOT NULL,
  at TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS ix_transfer_events_order ON transfer_events(order_ref, seq);
CREATE INDEX IF NOT EXISTS ix_transfer_events_space ON transfer_events(space_id, at);
CREATE TRIGGER IF NOT EXISTS transfer_events_no_update BEFORE UPDATE ON transfer_events
BEGIN SELECT RAISE(ABORT, 'transfer_events es append-only'); END;
CREATE TRIGGER IF NOT EXISTS transfer_events_no_delete BEFORE DELETE ON transfer_events
BEGIN SELECT RAISE(ABORT, 'transfer_events es append-only'); END;
"""


def new_id() -> str:
    return uuid.uuid4().hex


@dataclass
class TransferOrder:
    """Estado derivado de los eventos de una orden."""

    ref: str
    space_id: str
    kind: str = "transfer"                    # "transfer" (belo→belo) o "swap" (USDT↔PERt)
    amount_minor: int = 0                     # lo que vale en USDT (centavos): es lo que cuenta contra el tope del día
    address: str = ""
    address_type: str = ""
    transaction_id: str = ""
    expires_at: datetime | None = None
    quote: dict[str, Any] = field(default_factory=dict)
    intent_id: str | None = None
    idempotency_key: str | None = None
    confirm_started_at: datetime | None = None
    not_sent_code: str | None = None
    ack_state: str | None = None
    ack_code: str | None = None
    approval_expires_at: datetime | None = None
    review_url: str | None = None
    closed: str | None = None                  # 'succeeded' | 'failed'
    closed_code: str | None = None
    expired_before_confirm: bool = False

    @property
    def started(self) -> bool:
        return self.confirm_started_at is not None and self.not_sent_code is None

    @property
    def open(self) -> bool:
        """Confirmación enviada (o dudosa) sin cierre afirmado por belo."""
        return self.started and self.closed is None

    @property
    def counts_as_spent(self) -> bool:
        """Confirmación iniciada y no descartada con certeza. `unknown` cuenta."""
        return self.started and self.closed != "failed"


def _fold(rows: list[sqlite3.Row]) -> TransferOrder | None:
    order: TransferOrder | None = None
    for row in rows:
        d = json.loads(row["detail_json"])
        if order is None:
            order = TransferOrder(row["order_ref"], row["space_id"])
        kind = row["kind"]
        if kind == "previewed":
            order.kind = d.get("kind", "transfer")
            order.amount_minor, order.address, order.address_type = d["amount_minor"], d["address"], d["address_type"]
            order.transaction_id = d["transaction_id"]
            order.expires_at, order.quote = parse_iso(d["expires_at"]), d["quote"]
        elif kind == "linked":
            order.intent_id, order.idempotency_key = d["intent_id"], d["idempotency_key"]
        elif kind == "confirm_started":
            order.confirm_started_at = parse_iso(row["at"])
        elif kind == "confirm_not_sent":
            order.not_sent_code = d["code"]
        elif kind == "confirm_result":
            order.ack_state, order.ack_code = d["state"], d.get("code")
            order.approval_expires_at = parse_iso(d["approval_expires_at"]) if d.get("approval_expires_at") else None
            order.review_url = d.get("review_url")
        elif kind == "closed":
            order.closed, order.closed_code = d["outcome"], d.get("code")
        elif kind == "expired_before_confirm":
            order.expired_before_confirm = True
    return order


class TransferStore:
    def __init__(self, path: str) -> None:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        raw = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        raw.row_factory = sqlite3.Row
        self.conn = LockedConnection(raw)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.executescript(_SCHEMA)
        self.conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def append(self, order_ref: str, space_id: str, kind: str, detail: dict, now: datetime) -> None:
        self.conn.execute("INSERT INTO transfer_events(id,order_ref,space_id,kind,detail_json,at) VALUES(?,?,?,?,?,?)",
                          (new_id(), order_ref, space_id, kind, json.dumps(detail, sort_keys=True, default=str), iso(now)))

    def order(self, order_ref: str) -> TransferOrder | None:
        rows = self.conn.execute("SELECT * FROM transfer_events WHERE order_ref=? ORDER BY seq", (order_ref,)).fetchall()
        return _fold(rows)

    def _ref_where(self, kind: str, key: str, value: str) -> str | None:
        row = self.conn.execute(
            "SELECT order_ref FROM transfer_events WHERE kind=? AND json_extract(detail_json, ?)=? ORDER BY seq DESC LIMIT 1",
            (kind, f"$.{key}", value)).fetchone()
        return row["order_ref"] if row else None

    def order_for_key(self, idempotency_key: str) -> TransferOrder | None:
        ref = self._ref_where("linked", "idempotency_key", idempotency_key)
        return self.order(ref) if ref else None

    def order_for_intent(self, intent_id: str) -> TransferOrder | None:
        ref = self._ref_where("linked", "intent_id", intent_id)
        return self.order(ref) if ref else None

    def orders(self, space_id: str, since: datetime) -> list[TransferOrder]:
        """Las órdenes con actividad desde `since` y todas las abiertas, sea cual sea su edad."""
        refs = self.conn.execute(
            "SELECT DISTINCT order_ref FROM transfer_events WHERE space_id=? AND (at>=? OR order_ref IN ("
            " SELECT order_ref FROM transfer_events WHERE space_id=? AND kind='confirm_started' AND order_ref NOT IN ("
            "  SELECT order_ref FROM transfer_events WHERE kind IN ('closed','confirm_not_sent'))))",
            (space_id, iso(since), space_id)).fetchall()
        out = [o for o in (self.order(r["order_ref"]) for r in refs) if o is not None]
        return out

    def spent_minor(self, space_id: str, now: datetime, window: timedelta = timedelta(hours=24), *,
                    kind: str | None = None) -> int:
        """Lo gastado en las últimas 24 horas móviles: confirmaciones iniciadas y no descartadas con certeza. Con `kind`
        (`transfer` o `swap`) cuenta solo las órdenes de ese tipo."""
        since = now - window
        return sum(o.amount_minor for o in self.orders(space_id, since)
                   if o.counts_as_spent and o.confirm_started_at is not None and o.confirm_started_at >= since
                   and (kind is None or o.kind == kind))

    def open_space_ids(self) -> list[str]:
        """Los espacios con alguna confirmación iniciada y sin cierre ni descarte (sea cual sea su edad): los que el sondeo
        debe leer."""
        rows = self.conn.execute(
            "SELECT DISTINCT space_id FROM transfer_events WHERE kind='confirm_started' AND order_ref NOT IN ("
            " SELECT order_ref FROM transfer_events WHERE kind IN ('closed','confirm_not_sent')) ORDER BY space_id").fetchall()
        return [r["space_id"] for r in rows]

    def open_orders(self, space_id: str, now: datetime) -> list[TransferOrder]:
        return [o for o in self.orders(space_id, now - timedelta(days=7)) if o.open]

    def purge_space(self, space_id: str) -> dict[str, int]:
        """Borrado de cuenta: todos los eventos de órdenes del espacio (la tabla es append-only)."""
        return purge_rows(self.conn, [("transfer_events", "space_id=?", (space_id,))])

