"""Repositorio de `belo_moves.sqlite`. Una conexión por instancia con acceso serializado; las secciones que comprueban
topes y escriben el start van en `tx()` (BEGIN IMMEDIATE), que además serializa entre instancias que comparten el
archivo."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from apoyo.domain import iso
from apoyo.domain.purge import purge_rows
from apoyo.domain.sqlite_lock import LockedConnection

from .schema import SCHEMA_VERSION, create_schema


def new_id() -> str:
    return uuid.uuid4().hex


class Duplicate(Exception):
    """Una restricción UNIQUE del registro dijo que no (una fuente, un movimiento; una decisión; un start)."""


class MovesStore:
    def __init__(self, path: str) -> None:
        self.path = path
        raw = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        raw.row_factory = sqlite3.Row
        self.conn = LockedConnection(raw)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA busy_timeout=5000")
        create_schema(self.conn)
        self.conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        self._depth = 0

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def tx(self) -> Iterator[None]:
        with self.conn.lock:
            if self._depth:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            self.conn.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                self.conn.execute("COMMIT")
            finally:
                self._depth = 0

    def _one(self, sql: str, *params) -> sqlite3.Row | None:
        return self.conn.execute(sql, params).fetchone()

    def _all(self, sql: str, *params) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()

    def _insert(self, sql: str, params: tuple) -> None:
        try:
            self.conn.execute(sql, params)
        except sqlite3.IntegrityError as exc:
            if "UNIQUE" in str(exc):
                raise Duplicate(str(exc)) from None
            raise

    # ------------------------------------------------------------------------------------------ vínculo
    def link(self, space_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM write_link WHERE space_id=?", space_id)

    def save_link(self, space_id: str, tokens_enc: str, scope: str, now: datetime) -> None:
        with self.tx():
            self.conn.execute("INSERT OR REPLACE INTO write_link VALUES(?,?,?,?)", (space_id, tokens_enc, scope, iso(now)))
            self.add_link_event(space_id, "linked", scope, now)

    def delete_link(self, space_id: str, now: datetime) -> None:
        with self.tx():
            if self.link(space_id) is not None:
                self.conn.execute("DELETE FROM write_link WHERE space_id=?", (space_id,))
                self.add_link_event(space_id, "unlinked", None, now)

    def add_link_event(self, space_id: str, kind: str, scope: str | None, now: datetime) -> None:
        self.conn.execute("INSERT INTO link_events VALUES(?,?,?,?,?)", (new_id(), space_id, kind, scope, iso(now)))

    def purge_space(self, space_id: str) -> dict[str, int]:
        """Borrado de cuenta: vínculo de escritura con su token, alcancía fijada, movimientos y todo lo que cuelga de ellos."""
        s = (space_id,)
        mine = "vault_move_id IN (SELECT id FROM vault_moves WHERE space_id=?)"
        with self.tx():
            return purge_rows(self.conn, [
                ("vault_move_events", mine, s), ("vault_move_decisions", mine, s), ("vault_move_starts", mine, s),
                ("vault_move_verdicts", mine, s), ("vault_moves", "space_id=?", s),
                ("pinned_vaults", "space_id=?", s), ("vault_move_pauses", "space_id=?", s),
                ("link_events", "space_id=?", s), ("write_link", "space_id=?", s)], in_tx=True)

    def genesis_at(self, space_id: str) -> str | None:
        """Instante del último `linked`: reconectar lo mueve hacia adelante, nunca hacia atrás."""
        row = self._one("SELECT created_at FROM link_events WHERE space_id=? AND kind='linked' "
                        "ORDER BY created_at DESC, rowid DESC LIMIT 1", space_id)
        return row["created_at"] if row else None

    def link_events(self, space_id: str) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM link_events WHERE space_id=? ORDER BY created_at, rowid", space_id)

    # ------------------------------------------------------------------------------------------ alcancía fijada
    def add_pin(self, space_id: str, vault_ref: str, currency: str, label: str, session_id: str, now: datetime) -> str:
        pid = new_id()
        self.conn.execute("INSERT INTO pinned_vaults VALUES(?,?,?,?,?,?,?)",
                          (pid, space_id, vault_ref, currency, label, session_id, iso(now)))
        return pid

    def latest_pin(self, space_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM pinned_vaults WHERE space_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1", space_id)

    def pin(self, pin_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM pinned_vaults WHERE id=?", pin_id)

    # ------------------------------------------------------------------------------------------ movimientos
    def insert_move(self, *, space_id: str, source_intent_id: str, pinned_vault_id: str, source_amount_minor: int,
                    amount_minor: int, currency: str, first_time: bool, proposal_sha256: str, policy_version: str,
                    now: datetime, expires_at: datetime, move_id: str | None = None) -> str:
        mid = move_id or new_id()
        self._insert("INSERT INTO vault_moves VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                     (mid, space_id, source_intent_id, pinned_vault_id, source_amount_minor, amount_minor, currency,
                      1 if first_time else 0, proposal_sha256, policy_version, iso(now), iso(expires_at)))
        return mid

    def move(self, move_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM vault_moves WHERE id=?", move_id)

    def move_by_source(self, source_intent_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM vault_moves WHERE source_intent_id=?", source_intent_id)

    def moves(self, space_id: str) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM vault_moves WHERE space_id=? ORDER BY created_at, rowid", space_id)

    # ------------------------------------------------------------------------------------------ veredictos
    def insert_verdict(self, *, move_id: str, stage: str, outcome: str, primary_code: str, codes: tuple[str, ...],
                       state: dict, now: datetime) -> str:
        vid = new_id()
        self.conn.execute("INSERT INTO vault_move_verdicts VALUES(?,?,?,?,?,?,?,?)",
                          (vid, move_id, stage, outcome, primary_code, json.dumps(list(codes)),
                           json.dumps(state, sort_keys=True, default=str), iso(now)))
        return vid

    def latest_verdict(self, move_id: str, stage: str | None = None) -> sqlite3.Row | None:
        if stage:
            return self._one("SELECT * FROM vault_move_verdicts WHERE vault_move_id=? AND stage=? "
                             "ORDER BY evaluated_at DESC, rowid DESC LIMIT 1", move_id, stage)
        return self._one("SELECT * FROM vault_move_verdicts WHERE vault_move_id=? "
                         "ORDER BY evaluated_at DESC, rowid DESC LIMIT 1", move_id)

    # ------------------------------------------------------------------------------------------ decisión y start
    def insert_decision(self, *, move_id: str, decision: str, decided_by: str, session_id: str | None,
                        proposal_sha256: str, now: datetime) -> None:
        self._insert("INSERT INTO vault_move_decisions VALUES(?,?,?,?,?,?,?)",
                     (new_id(), move_id, decision, decided_by, session_id, proposal_sha256, iso(now)))

    def decision(self, move_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM vault_move_decisions WHERE vault_move_id=?", move_id)

    def insert_start(self, *, move_id: str, space_id: str, verdict_id: str, idempotency_key: str, now: datetime) -> str:
        sid = new_id()
        self._insert("INSERT INTO vault_move_starts VALUES(?,?,?,?,?,?)",
                     (sid, move_id, space_id, verdict_id, idempotency_key, iso(now)))
        return sid

    def start(self, move_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM vault_move_starts WHERE vault_move_id=?", move_id)

    # ------------------------------------------------------------------------------------------ eventos
    def add_event(self, move_id: str, kind: str, *, now: datetime, provider_ref: str | None = None,
                  provider_status: str | None = None, error_code: str | None = None, detail: dict | None = None) -> None:
        self.conn.execute("INSERT INTO vault_move_events VALUES(?,?,?,?,?,?,?,?)",
                          (new_id(), move_id, kind, provider_ref, provider_status, error_code,
                           json.dumps(detail or {}, sort_keys=True, default=str), iso(now)))

    def events(self, move_id: str) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM vault_move_events WHERE vault_move_id=? ORDER BY created_at, rowid", move_id)

    # ------------------------------------------------------------------------------------------ pausas
    def add_pause(self, space_id: str, paused: bool, reason: str, now: datetime) -> None:
        self.conn.execute("INSERT INTO vault_move_pauses VALUES(?,?,?,?,?)",
                          (new_id(), space_id, 1 if paused else 0, reason, iso(now)))

    def is_paused(self, space_id: str) -> bool:
        row = self._one("SELECT paused FROM vault_move_pauses WHERE space_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                        space_id)
        return bool(row and row["paused"])
