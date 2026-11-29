"""Registro append-only (SQLite WAL). Repositorios + reconstrucción de `PolicyState` desde el registro."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal

from apoyo.domain.sqlite_lock import LockedConnection
from apoyo.domain import MandateRules, business_month, debit_for_pay, is_team_role, iso, month_bounds_utc, parse_iso
from apoyo.domain.orders import ORDER_MARK
from apoyo.domain.types import (
    COUNTING_STATUSES,
    ApprovalView,
    DestinationView,
    IntentView,
    PlannerState,
    PolicyState,
    QuoteRecord,
)

from .barrier import SchemaMismatch, check_registry
from .schema import (
    APPEND_ONLY_TABLES,
    create_schema,
    expected_fingerprint,
    is_empty_registry,
    schema_fingerprint,
    tables_missing_append_only,
)
from .expense_repo import ExpenseRepo
from .status import intent_status_query
from .telegram_repo import TelegramRepo



def _not_order(alias: str = "cut_runs") -> str:
    """Filtro SQL: el corte `alias` no es el corte propio de un pedido por chat o voz (su plan no lleva `ORDER_MARK`)."""
    return f"NOT EXISTS (SELECT 1 FROM plans op WHERE op.cut_run_id={alias}.id AND op.llm_outcome='{ORDER_MARK}')"


_NOT_ORDER = _not_order()

__all__ = ["Ledger", "new_id", "sha256", "tables_missing_append_only", "APPEND_ONLY_TABLES", "intent_status_query",
           "SchemaMismatch", "check_registry", "schema_fingerprint", "expected_fingerprint"]


def new_id() -> str:
    return uuid.uuid4().hex


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Ledger:
    """Una conexión por instancia, con acceso serializado (`LockedConnection`). Las secciones que comprueban topes y reservan van en `tx()` (BEGIN IMMEDIATE)."""

    def __init__(self, path: str) -> None:
        self.path = path
        raw = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        raw.row_factory = sqlite3.Row
        self.conn = LockedConnection(raw)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA busy_timeout=5000")
        if is_empty_registry(self.conn):
            create_schema(self.conn)
        elif schema_fingerprint(self.conn) != expected_fingerprint():
            self.conn.close()
            raise SchemaMismatch("el registro no coincide con el esquema v2: hay que recrearlo")
        self._depth = 0
        # Estado que no vive en el registro (las propuestas de un corte sobre datos reales) se superpone al derivado.
        self.status_overlay: Callable[[dict[str, str], datetime], dict[str, str]] | None = None
        self.telegram = TelegramRepo(self)
        self.expenses = ExpenseRepo(self)

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def tx(self) -> Iterator[None]:
        with self.conn.lock:        # el hilo dueño retiene el candado hasta COMMIT/ROLLBACK; los demás esperan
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

    # ---------------------------------------------------------------- espacios y sesiones
    def create_space(self, *, kind: str, provider: str, persona_key: str, timezone: str,
                     ip_hash: str | None, now: datetime, space_id: str | None = None,
                     owner_uid: str | None = None, owner_name: str | None = None) -> str:
        sid = space_id or new_id()
        self.conn.execute(
            "INSERT INTO spaces(id,kind,provider,persona_key,timezone,created_ip_hash,created_at,owner_uid,owner_name) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (sid, kind, provider, persona_key, timezone, ip_hash, iso(now), owner_uid, owner_name))
        return sid

    def space_of_owner(self, owner_uid: str) -> sqlite3.Row | None:
        """El espacio `owner` de una cuenta (uid de Firebase); None si todavía no entró nunca."""
        return self._one("SELECT * FROM spaces WHERE owner_uid=?", owner_uid)

    def space(self, space_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM spaces WHERE id=?", space_id)

    def active_space_ids(self, since: datetime) -> list[str]:
        """Espacios `owner` (siempre) y los demo con trabajo en curso desde `since`: intenciones recientes o un corte de
        demo pendiente. Haber sido creado o sembrado no cuenta: el uso de la sesión lo aporta `SessionActivity`."""
        rows = self._all(
            "SELECT DISTINCT s.id FROM spaces s WHERE s.kind='owner' OR EXISTS "
            "(SELECT 1 FROM intents i WHERE i.space_id=s.id AND i.created_at >= ?) "
            "OR EXISTS (SELECT 1 FROM demo_cut_requests d WHERE d.space_id=s.id AND d.scheduled_for >= ? AND NOT EXISTS "
            "(SELECT 1 FROM cut_runs c WHERE c.space_id=d.space_id AND c.scheduled_for=d.scheduled_for))",
            iso(since), iso(since))
        return [r["id"] for r in rows]

    def create_session(self, *, sid_hash: str, space_id: str, csrf_hash: str, now: datetime, expires: datetime) -> None:
        self.conn.execute("INSERT INTO sessions(id,space_id,csrf_hash,created_at,expires_at) VALUES(?,?,?,?,?)",
                          (sid_hash, space_id, csrf_hash, iso(now), iso(expires)))

    def get_session(self, sid_hash: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM sessions WHERE id=?", sid_hash)

    def is_paused(self, space_id: str) -> bool:
        row = self._one("SELECT paused FROM pause_events WHERE space_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                        space_id)
        return bool(row["paused"]) if row else False

    def add_pause(self, space_id: str, paused: bool, session_id: str | None, now: datetime) -> None:
        self.conn.execute("INSERT INTO pause_events(id,space_id,paused,session_id,created_at) VALUES(?,?,?,?,?)",
                          (new_id(), space_id, int(paused), session_id, iso(now)))

    # ---------------------------------------------------------------- beneficiarios, destinos, mandato
    def add_beneficiary(self, space_id: str, display_name: str, relationship: str, now: datetime) -> str:
        bid = new_id()
        self.conn.execute("INSERT INTO beneficiaries(id,space_id,display_name,relationship,created_at) VALUES(?,?,?,?,?)",
                          (bid, space_id, display_name, relationship, iso(now)))
        return bid

    def beneficiaries(self, space_id: str) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM beneficiaries WHERE space_id=? ORDER BY rowid", space_id)

    def beneficiary(self, bid: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM beneficiaries WHERE id=?", bid)

    def team_beneficiary_ids(self, space_id: str) -> frozenset[str]:
        """Los destinatarios con rol «equipo» (colaboradores): sus pagos no gastan el tope del apoyo familiar."""
        return frozenset(b["id"] for b in self.beneficiaries(space_id) if is_team_role(b["relationship"]))

    def is_team_intent(self, row, team_ids: frozenset[str] | None = None) -> bool:
        """¿Esta intención (fila) paga a un colaborador? Siempre es de tipo apoyo; lo decide su destinatario."""
        if row["kind"] != "support_transfer" or not row["beneficiary_id"]:
            return False
        ids = self.team_beneficiary_ids(row["space_id"]) if team_ids is None else team_ids
        return row["beneficiary_id"] in ids

    def add_destination(self, *, space_id: str, kind: str, address: str, label: str, provenance: str,
                        beneficiary_id: str | None, now: datetime, created_session_id: str | None = None,
                        replaces_destination_id: str | None = None) -> str:
        """Inserta un destino. `requires_verification` sale de tener beneficiario: solo los de un familiar se confirman."""
        did = new_id()
        self.conn.execute(
            "INSERT INTO destinations(id,space_id,beneficiary_id,kind,address_normalized,label,provenance,"
            "requires_verification,replaces_destination_id,created_session_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (did, space_id, beneficiary_id, kind, address, label, provenance, int(beneficiary_id is not None),
             replaces_destination_id, created_session_id, iso(now)))
        return did

    def destination(self, did: str | None) -> sqlite3.Row | None:
        return self._one("SELECT * FROM destinations WHERE id=?", did) if did else None

    def destinations(self, space_id: str, provenance: str | None = None) -> list[sqlite3.Row]:
        if provenance:
            return self._all("SELECT * FROM destinations WHERE space_id=? AND provenance=? ORDER BY rowid",
                             space_id, provenance)
        return self._all("SELECT * FROM destinations WHERE space_id=? ORDER BY rowid", space_id)

    def own_goal_destination(self, space_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM destinations WHERE space_id=? AND kind='own_goal' AND provenance='system' "
                         "ORDER BY rowid LIMIT 1", space_id)

    def replacement_of(self, did: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM destinations WHERE replaces_destination_id=?", did)

    def current_destination(self, did: str | None) -> sqlite3.Row | None:
        """Vigente(d) = d si nadie lo reemplaza; si no, el vigente de su reemplazo (functional.md §7.3)."""
        row = self.destination(did)
        seen: set[str] = set()
        while row is not None and row["id"] not in seen:
            seen.add(row["id"])
            nxt = self.replacement_of(row["id"])
            if nxt is None:
                return row
            row = nxt
        return row

    def add_destination_status(self, *, space_id: str, destination_id: str, status: str, reason: str,
                               secret_id: str | None, now: datetime) -> str:
        eid = new_id()
        self.conn.execute(
            "INSERT INTO destination_status_events(id,space_id,destination_id,status,reason,secret_id,created_at) "
            "VALUES(?,?,?,?,?,?,?)", (eid, space_id, destination_id, status, reason, secret_id, iso(now)))
        return eid

    def verification_state(self, destination_id: str) -> str:
        """`not_required` si el destino no pide confirmación; si no, el estado de la última fila del destino.
        Sin filas se trata como `pending_verification` (fail-closed)."""
        d = self.destination(destination_id)
        if d is None or not d["requires_verification"]:
            return "not_required"
        row = self._one("SELECT status FROM destination_status_events WHERE destination_id=? "
                        "ORDER BY created_at DESC, rowid DESC LIMIT 1", destination_id)
        return row["status"] if row else "pending_verification"

    def add_mandate(self, *, space_id: str, rules: MandateRules, source: str, session_id: str | None,
                    now: datetime) -> tuple[str, int]:
        cur = self.latest_mandate(space_id)
        version = (cur["version"] if cur else 0) + 1
        mid = new_id()
        text = rules.canonical_json()
        self.conn.execute(
            "INSERT INTO mandate_versions(id,space_id,version,rules_json,rules_sha256,source,signed_session_id,signed_at) "
            "VALUES(?,?,?,?,?,?,?,?)", (mid, space_id, version, text, sha256(text), source, session_id, iso(now)))
        return mid, version

    def latest_mandate(self, space_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM mandate_versions WHERE space_id=? ORDER BY version DESC LIMIT 1", space_id)

    def first_mandate(self, space_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM mandate_versions WHERE space_id=? ORDER BY version ASC LIMIT 1", space_id)

    def mandate_history(self, space_id: str) -> list[sqlite3.Row]:
        """Todas las versiones del plan del espacio, de la primera a la última."""
        return self._all("SELECT version, rules_json, source, signed_at FROM mandate_versions WHERE space_id=? "
                         "ORDER BY version ASC", space_id)

    def mandate_by_id(self, mid: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM mandate_versions WHERE id=?", mid)

    # ---------------------------------------------------------------- lo observado
    def insert_movement(self, *, space_id: str, provider: str, external_id: str, direction: str, amount_minor: int,
                        currency: str, counterparty: str | None, description: str | None, occurred_at: datetime,
                        observed_at: datetime, classification: str, provider_ref: str | None, raw_json: str) -> bool:
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO observed_movements(id,space_id,provider,external_id,direction,amount_minor,currency,"
            "counterparty,description,occurred_at,observed_at,classification,provider_ref,raw_json) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (new_id(), space_id, provider, external_id, direction, amount_minor, currency, counterparty, description,
             iso(occurred_at), iso(observed_at), classification, provider_ref, raw_json))
        return cur.rowcount == 1

    def last_occurred_at(self, space_id: str) -> datetime | None:
        row = self._one("SELECT MAX(occurred_at) AS m FROM observed_movements WHERE space_id=?", space_id)
        return parse_iso(row["m"]) if row and row["m"] else None

    def our_provider_refs(self, space_id: str) -> set[str]:
        rows = self._all(
            "SELECT r.provider_ref FROM execution_results r JOIN execution_starts s ON s.id=r.start_id "
            "JOIN intents i ON i.id=s.intent_id WHERE i.space_id=? AND r.provider_ref IS NOT NULL", space_id)
        return {r["provider_ref"] for r in rows}

    def has_provider_movements(self, space_id: str, provider: str) -> bool:
        """¿El espacio ya observó algún movimiento de este proveedor? (`mcp` = datos reales de belo)."""
        return self._one("SELECT 1 FROM observed_movements WHERE space_id=? AND provider=? LIMIT 1",
                         space_id, provider) is not None

    def movement_by_external_id(self, space_id: str, external_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM observed_movements WHERE space_id=? AND external_id=?", space_id, external_id)

    def unplanned_incomes(self, space_id: str, until: datetime | None = None) -> list[sqlite3.Row]:
        """Cobros sin repartir (sin fila en `cut_incomes`), el más viejo primero; con `until`, hasta ese instante."""
        sql = ("SELECT m.* FROM observed_movements m LEFT JOIN cut_incomes ci ON ci.movement_id=m.id "
               "WHERE m.space_id=? AND m.classification='income' AND ci.movement_id IS NULL")
        params: list = [space_id]
        if until is not None:
            sql += " AND m.occurred_at<=?"
            params.append(iso(until))
        return self._all(sql + " ORDER BY m.occurred_at, m.rowid", *params)

    def unplanned_income_month_total(self, space_id: str, month: str, tz: str) -> int:
        """Cobros del mes (por `occurred_at`) que ningún corte repartió todavía."""
        lo, hi = month_bounds_utc(month, tz)
        row = self._one(
            "SELECT COALESCE(SUM(m.amount_minor),0) AS s FROM observed_movements m "
            "LEFT JOIN cut_incomes ci ON ci.movement_id=m.id WHERE m.space_id=? AND m.classification='income' "
            "AND ci.movement_id IS NULL AND m.occurred_at>=? AND m.occurred_at<?", space_id, lo, hi)
        return int(row["s"])

    def buffer_reserved_month(self, space_id: str, month: str) -> int:
        """Σ de la reserva que reservaron los cortes `planned` del mes de negocio."""
        row = self._one(
            "SELECT COALESCE(SUM(p.buffer_reserved_minor),0) AS s FROM plans p JOIN cut_runs c ON c.id=p.cut_run_id "
            "WHERE p.space_id=? AND c.business_month=?", space_id, month)
        return int(row["s"])

    def income_month_total(self, space_id: str, month: str, tz: str) -> int:
        lo, hi = month_bounds_utc(month, tz)
        row = self._one(
            "SELECT COALESCE(SUM(amount_minor),0) AS s FROM observed_movements WHERE space_id=? AND "
            "classification='income' AND occurred_at>=? AND occurred_at<?", space_id, lo, hi)
        return int(row["s"])

    def insert_quote(self, rec: QuoteRecord) -> None:
        self.conn.execute(
            "INSERT INTO fx_quotes(id,pair_code,bid,ask,spread,status,error_type,fetched_at) VALUES(?,?,?,?,?,?,?,?)",
            (rec.id, rec.pair_code, rec.bid, rec.ask, rec.spread, rec.status, rec.error_type, iso(rec.fetched_at)))

    def latest_ok_quote(self, pair_code: str) -> QuoteRecord | None:
        r = self._one("SELECT * FROM fx_quotes WHERE pair_code=? AND status='ok' ORDER BY fetched_at DESC, rowid DESC LIMIT 1",
                      pair_code)
        if not r:
            return None
        return QuoteRecord(r["id"], r["pair_code"], r["bid"], r["ask"], r["spread"], "ok", r["error_type"],
                           parse_iso(r["fetched_at"]))

    # ---------------------------------------------------------------- cortes, plan, intención
    def add_demo_cut_request(self, *, space_id: str, scheduled_for: datetime, session_id: str, now: datetime) -> str:
        rid = new_id()
        self.conn.execute("INSERT INTO demo_cut_requests(id,space_id,scheduled_for,session_id,created_at) VALUES(?,?,?,?,?)",
                          (rid, space_id, iso(scheduled_for), session_id, iso(now)))
        return rid

    def pending_demo_request(self, space_id: str) -> sqlite3.Row | None:
        """La solicitud vigente: la última del espacio, siempre que ningún corte registrado tenga su instante."""
        return self._one(
            "SELECT r.* FROM demo_cut_requests r WHERE r.space_id=? AND r.rowid = ("
            "SELECT r2.rowid FROM demo_cut_requests r2 WHERE r2.space_id=r.space_id "
            "ORDER BY r2.created_at DESC, r2.rowid DESC LIMIT 1) AND NOT EXISTS ("
            f"SELECT 1 FROM cut_runs c WHERE c.space_id=r.space_id AND c.scheduled_for=r.scheduled_for AND {_not_order('c')})", space_id)

    def pending_demo_requests(self) -> list[sqlite3.Row]:
        """La vigente de cada espacio, la más próxima primero."""
        return self._all(
            "SELECT r.* FROM demo_cut_requests r WHERE r.rowid = ("
            "SELECT r2.rowid FROM demo_cut_requests r2 WHERE r2.space_id=r.space_id "
            "ORDER BY r2.created_at DESC, r2.rowid DESC LIMIT 1) AND NOT EXISTS ("
            f"SELECT 1 FROM cut_runs c WHERE c.space_id=r.space_id AND c.scheduled_for=r.scheduled_for AND {_not_order('c')}) "
            "ORDER BY r.scheduled_for")

    def insert_cut_run(self, *, space_id: str, scheduled_for: datetime, trigger: str, demo_request_id: str | None,
                       mandate_version_id: str | None, outcome: str, base_minor: int, business_month: str,
                       error_code: str | None, started_at: datetime, recorded_at: datetime) -> str:
        cid = new_id()
        self.conn.execute(
            "INSERT INTO cut_runs(id,space_id,scheduled_for,trigger,demo_request_id,mandate_version_id,outcome,"
            "base_minor,base_currency,business_month,error_code,started_at,recorded_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, space_id, iso(scheduled_for), trigger, demo_request_id, mandate_version_id, outcome, base_minor,
             "USD", business_month, error_code, iso(started_at), iso(recorded_at)))
        return cid

    def insert_cut_income(self, movement_id: str, cut_run_id: str, space_id: str) -> None:
        self.conn.execute("INSERT INTO cut_incomes(movement_id,cut_run_id,space_id) VALUES(?,?,?)",
                          (movement_id, cut_run_id, space_id))

    def cut_run(self, cid: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM cut_runs WHERE id=?", cid)

    def cut_run_at(self, space_id: str, scheduled_for: datetime) -> sqlite3.Row | None:
        """El corte del plan o de demo de ese instante. El corte propio de un pedido (`_NOT_ORDER`) nunca cuenta: no
        puede tapar un corte programado ni una solicitud de demo."""
        return self._one(f"SELECT * FROM cut_runs WHERE space_id=? AND scheduled_for=? AND {_NOT_ORDER}",
                         space_id, iso(scheduled_for))

    def instant_taken(self, space_id: str, at: datetime) -> bool:
        """¿Algún corte (de pedido o no) o solicitud de demo del espacio usa ya este instante? Los cortes son únicos por
        instante, así que un pedido elige uno libre."""
        stamp = iso(at)
        return (self._one("SELECT 1 FROM cut_runs WHERE space_id=? AND scheduled_for=?", space_id, stamp) is not None
                or self._one("SELECT 1 FROM demo_cut_requests WHERE space_id=? AND scheduled_for=?", space_id, stamp)
                is not None)

    def cut_runs(self, space_id: str, limit: int) -> list[sqlite3.Row]:
        """Los cortes del espacio. Un pedido por chat o voz guarda su intención bajo un corte propio que no es un corte
        del plan (`_NOT_ORDER`): no cuenta como corte ni mueve el calendario."""
        return self._all(f"SELECT * FROM cut_runs WHERE space_id=? AND {_NOT_ORDER} "
                         "ORDER BY scheduled_for DESC, rowid DESC LIMIT ?", space_id, limit)

    def latest_cut_run(self, space_id: str) -> sqlite3.Row | None:
        rows = self.cut_runs(space_id, 1)
        return rows[0] if rows else None

    def last_planned_cut_at(self, space_id: str) -> datetime | None:
        row = self._one(f"SELECT MAX(scheduled_for) AS m FROM cut_runs WHERE space_id=? AND outcome='planned' AND {_NOT_ORDER}", space_id)
        return parse_iso(row["m"]) if row and row["m"] else None

    def manual_cuts_between(self, space_id: str, start: datetime, end: datetime) -> list[sqlite3.Row]:
        """Los cortes «Repartir ahora» (los que pidió la persona, `trigger='demo'`, en una cuenta `owner`) con instante en
        `[start, end)`, cuenten o no (también los vacíos, pausados o con error): son los que gastan el límite diario."""
        return self._all(
            "SELECT c.* FROM cut_runs c JOIN spaces s ON s.id=c.space_id WHERE c.space_id=? AND s.kind='owner' "
            f"AND c.trigger='demo' AND c.scheduled_for>=? AND c.scheduled_for<? AND {_not_order('c')} "
            "ORDER BY c.scheduled_for, c.rowid", space_id, iso(start), iso(end))

    def last_manual_planned_cut(self, space_id: str, month: str) -> sqlite3.Row | None:
        """El último «Repartir ahora» que repartió algo (`planned`) en ese mes de negocio."""
        return self._one(
            "SELECT c.* FROM cut_runs c JOIN spaces s ON s.id=c.space_id WHERE c.space_id=? AND s.kind='owner' "
            f"AND c.trigger='demo' AND c.outcome='planned' AND c.business_month=? AND {_not_order('c')} "
            "ORDER BY c.scheduled_for DESC, c.rowid DESC LIMIT 1", space_id, month)

    def last_schedule_cut_at(self, space_id: str) -> datetime | None:
        row = self._one(f"SELECT MAX(scheduled_for) AS m FROM cut_runs WHERE space_id=? AND trigger='schedule' AND {_NOT_ORDER}", space_id)
        return parse_iso(row["m"]) if row and row["m"] else None

    def cut_income_rows(self, cut_run_id: str) -> list[sqlite3.Row]:
        return self._all(
            "SELECT m.* FROM cut_incomes ci JOIN observed_movements m ON m.id=ci.movement_id "
            "WHERE ci.cut_run_id=? ORDER BY m.occurred_at, m.rowid", cut_run_id)

    def planned_base_month(self, space_id: str, month: str, through: str | None = None) -> int:
        """Σ de lo cobrado y repartido por los cortes `planned` del mes de negocio (con `through`, hasta ese instante)."""
        sql = "SELECT COALESCE(SUM(base_minor),0) AS s FROM cut_runs WHERE space_id=? AND business_month=? AND outcome='planned'"
        params: list = [space_id, month]
        if through is not None:
            sql += " AND scheduled_for<=?"
            params.append(through)
        return int(self._one(sql, *params)["s"])

    def insert_plan(self, *, space_id: str, cut_run_id: str, mandate_version_id: str, base_minor: int,
                    buffer_reserved: int, options: list[dict], chosen_key: str, chosen_by: str, reason_code: str,
                    trim_reason: str | None, llm_outcome: str | None, llm_error_type: str | None,
                    now: datetime) -> str:
        pid = new_id()
        self.conn.execute(
            "INSERT INTO plans(id,space_id,cut_run_id,mandate_version_id,base_minor,currency,buffer_reserved_minor,"
            "options_json,chosen_option_key,chosen_by,reason_code,trim_reason,llm_outcome,llm_error_type,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, space_id, cut_run_id, mandate_version_id, base_minor, "USD", buffer_reserved,
             json.dumps(options, sort_keys=True), chosen_key, chosen_by, reason_code, trim_reason, llm_outcome,
             llm_error_type, iso(now)))
        return pid

    def plan(self, pid: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM plans WHERE id=?", pid)

    def plan_for_cut(self, cut_run_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM plans WHERE cut_run_id=?", cut_run_id)

    def insert_intent(self, **f) -> str:
        """Único punto que crea intenciones; solo lo llama `apoyo.pipeline` (test AST)."""
        iid = new_id()
        self.conn.execute(
            "INSERT INTO intents(id,space_id,plan_id,mandate_version_id,kind,obligation_key,obligation_month,"
            "beneficiary_id,destination_id,amount_minor,currency,pay_amount_minor,pay_currency,fx_rate,fx_source,"
            "fx_quote_id,purpose,business_month,idempotency_key,created_at) "
            "VALUES(:id,:space_id,:plan_id,:mandate_version_id,:kind,:obligation_key,:obligation_month,"
            ":beneficiary_id,:destination_id,:amount_minor,:currency,:pay_amount_minor,:pay_currency,:fx_rate,"
            ":fx_source,:fx_quote_id,:purpose,:business_month,:idempotency_key,:created_at)",
            {"id": iid, "obligation_key": None, "obligation_month": None, "beneficiary_id": None, "fx_rate": None,
             "fx_source": None, "fx_quote_id": None, "purpose": None, **f})
        return iid

    def intent(self, iid: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM intents WHERE id=?", iid)

    def plan_intent_ids(self, plan_id: str) -> list[str]:
        return [r["id"] for r in self._all("SELECT id FROM intents WHERE plan_id=? ORDER BY rowid", plan_id)]

    def feed_intent_ids(self, space_id: str, limit: int) -> list[str]:
        return [r["id"] for r in self._all("SELECT id FROM intents WHERE space_id=? ORDER BY rowid DESC LIMIT ?",
                                           space_id, limit)]

    def insert_verdict(self, *, intent_id: str, stage: str, outcome: str, primary_code: str, codes: tuple[str, ...],
                       state: PolicyState, policy_version: str, now: datetime) -> str:
        vid = new_id()
        self.conn.execute(
            "INSERT INTO policy_verdicts(id,intent_id,stage,outcome,primary_code,codes_json,state_json,policy_version,"
            "evaluated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (vid, intent_id, stage, outcome, primary_code, json.dumps(list(codes)),
             json.dumps(state.to_json_dict(), sort_keys=True), policy_version, iso(now)))
        return vid

    def latest_verdict(self, intent_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM policy_verdicts WHERE intent_id=? ORDER BY evaluated_at DESC, rowid DESC LIMIT 1",
                         intent_id)

    def insert_approval_request(self, intent_id: str, verdict_id: str, now: datetime, expires: datetime) -> str:
        aid = new_id()
        self.conn.execute("INSERT INTO approval_requests(id,intent_id,verdict_id,created_at,expires_at) VALUES(?,?,?,?,?)",
                          (aid, intent_id, verdict_id, iso(now), iso(expires)))
        return aid

    def approval_request(self, aid: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM approval_requests WHERE id=?", aid)

    def approval_for_intent(self, intent_id: str) -> sqlite3.Row | None:
        return self._one(
            "SELECT ar.id AS id, ar.intent_id, ar.expires_at, ar.created_at, d.decision AS decision, "
            "d.decided_at AS decided_at, d.decided_by AS decided_by, d.channel AS channel FROM approval_requests ar "
            "LEFT JOIN approval_decisions d ON d.approval_request_id=ar.id WHERE ar.intent_id=?", intent_id)

    def insert_decision(self, *, approval_request_id: str, decision: str, decided_by: str, session_id: str | None,
                        now: datetime, channel: str | None = None, telegram_link_id: str | None = None) -> None:
        """La primera decisión gana: el UNIQUE hace fallar la segunda (sqlite3.IntegrityError).
        `channel` por defecto: `system` si la decide el plazo, `telegram` si trae vínculo, si no `web`."""
        if channel is None:
            channel = "system" if decided_by == "system_ttl" else ("telegram" if telegram_link_id else "web")
        self.conn.execute(
            "INSERT INTO approval_decisions(id,approval_request_id,decision,decided_by,channel,session_id,"
            "telegram_link_id,decided_at) VALUES(?,?,?,?,?,?,?,?)",
            (new_id(), approval_request_id, decision, decided_by, channel, session_id, telegram_link_id, iso(now)))

    def expired_open_requests(self, space_id: str, now: datetime) -> list[str]:
        rows = self._all(
            "SELECT ar.id FROM approval_requests ar JOIN intents i ON i.id=ar.intent_id "
            "LEFT JOIN approval_decisions d ON d.approval_request_id=ar.id "
            "WHERE i.space_id=? AND d.id IS NULL AND ar.expires_at < ?", space_id, iso(now))
        return [r["id"] for r in rows]

    def insert_start(self, *, intent_id: str, verdict_id: str, provider: str, idempotency_key: str, now: datetime) -> str:
        sid = new_id()
        self.conn.execute(
            "INSERT INTO execution_starts(id,intent_id,verdict_id,provider,idempotency_key,started_at) VALUES(?,?,?,?,?,?)",
            (sid, intent_id, verdict_id, provider, idempotency_key, iso(now)))
        return sid

    def start_for_intent(self, intent_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM execution_starts WHERE intent_id=?", intent_id)

    def last_result_for_start(self, start_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM execution_results WHERE start_id=? ORDER BY recorded_at DESC, rowid DESC LIMIT 1",
                         start_id)

    def insert_result(self, *, start_id: str, outcome: str, provider_ref: str | None, received_minor: int | None,
                      received_currency: str | None, error_code: str | None, rail: dict | None, raw: dict | None,
                      now: datetime) -> str:
        """Tras `succeeded` o `failed` no se inserta nada más (el tri-estado solo avanza de `unknown` a definitivo)."""
        prev = self.last_result_for_start(start_id)
        if prev is not None and prev["outcome"] in ("succeeded", "failed"):
            raise RuntimeError("resultado definitivo ya registrado")
        rid = new_id()
        self.conn.execute(
            "INSERT INTO execution_results(id,start_id,outcome,provider_ref,received_minor,received_currency,error_code,"
            "rail_json,raw_response_json,recorded_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (rid, start_id, outcome, provider_ref, received_minor, received_currency, error_code,
             json.dumps(rail, sort_keys=True) if rail else None, json.dumps(raw, sort_keys=True, default=str) if raw else None,
             iso(now)))
        return rid

    # ---------------------------------------------------------------- estado y agregados (siempre desde el registro)
    def intent_statuses(self, now: datetime, *, space_id: str | None = None, intent_id: str | None = None) -> dict[str, str]:
        sql, params = intent_status_query(now)
        sql = f"SELECT intent_id, status FROM ({sql}) WHERE 1=1"
        if space_id:
            sql += " AND space_id=:space_id"
            params["space_id"] = space_id
        if intent_id:
            sql += " AND intent_id=:intent_id"
            params["intent_id"] = intent_id
        statuses = {r["intent_id"]: r["status"] for r in self.conn.execute(sql, params)}
        return self.status_overlay(statuses, now) if self.status_overlay else statuses

    def status_of(self, intent_id: str, now: datetime) -> str:
        return self.intent_statuses(now, intent_id=intent_id)[intent_id]

    def intents_with_status(self, space_id: str, now: datetime, month: str | None = None) -> list[dict]:
        statuses = self.intent_statuses(now, space_id=space_id)
        sql = "SELECT * FROM intents WHERE space_id=?"
        params: list = [space_id]
        if month:
            sql += " AND business_month=?"
            params.append(month)
        out = []
        for r in self._all(sql + " ORDER BY rowid", *params):
            d = dict(r)
            d["status"] = statuses[r["id"]]
            out.append(d)
        return out

    def destination_view(self, did: str | None) -> DestinationView | None:
        d = self.destination(did)
        if d is None:
            return None
        return DestinationView(d["id"], d["space_id"], d["kind"], d["provenance"], self.verification_state(d["id"]),
                               self.replacement_of(d["id"]) is not None)

    def is_order_intent(self, row) -> bool:
        """¿Esta intención la pidió la persona por chat o voz? Lo dice el plan de una sola intención donde nació."""
        plan = self.plan(row["plan_id"])
        return plan is not None and plan["llm_outcome"] == ORDER_MARK

    def intent_view(self, intent_id: str) -> IntentView:
        r = self.intent(intent_id)
        return IntentView(r["id"], r["space_id"], r["kind"], r["obligation_key"], self.destination_view(r["destination_id"]),
                          r["amount_minor"], r["currency"], r["pay_amount_minor"], r["pay_currency"],
                          r["fx_rate"], r["fx_source"], r["obligation_month"], self.is_team_intent(r),
                          self.is_order_intent(r))

    def approval_view(self, intent_id: str) -> ApprovalView | None:
        a = self.approval_for_intent(intent_id)
        if not a:
            return None
        return ApprovalView(a["decision"], parse_iso(a["expires_at"]),
                            parse_iso(a["decided_at"]) if a["decided_at"] else None)

    def reserved_minor(self, space_id: str, now: datetime) -> int:
        """USD ya comprometidos y todavía dentro de la cuenta: intenciones en cola, propuestas, esperando OK o sin resultado."""
        return sum(r["amount_minor"] for r in self.intents_with_status(space_id, now)
                   if r["status"] in ("queued", "proposed", "pending_approval", "unknown"))

    def covered_obligations(self, space_id: str, now: datetime) -> frozenset[tuple[str, str]]:
        """Pares (obligation_key, obligation_month) de las intenciones que cuentan (queued/pending/unknown/executed)."""
        return frozenset(
            (r["obligation_key"], r["obligation_month"]) for r in self.intents_with_status(space_id, now)
            if r["status"] in COUNTING_STATUSES and r["kind"] == "own_payment")

    def planner_state(self, space_id: str, month: str, now: datetime, *, balance: int | None,
                      income_month: int, unplanned_income_total: int, mandate: MandateRules) -> PlannerState:
        """Estado para planificar. reserva actual = clamp(saldo − cobros sin repartir − reservado, 0, objetivo)."""
        rows = [r for r in self.intents_with_status(space_id, now) if r["status"] in COUNTING_STATUSES]
        month_rows = [r for r in rows if r["business_month"] == month]
        team_ids = self.team_beneficiary_ids(space_id)
        family = [r for r in month_rows if r["kind"] == "support_transfer" and not self.is_team_intent(r, team_ids)]
        by_ben: dict[str, int] = {}
        for r in family:
            if r["beneficiary_id"]:
                by_ben[r["beneficiary_id"]] = by_ben.get(r["beneficiary_id"], 0) + r["amount_minor"]
        third = sum(r["amount_minor"] for r in family)
        reserved = sum(r["amount_minor"] for r in rows if r["status"] != "executed")
        before = (balance if balance is not None else 0) - unplanned_income_total
        buffer_current = max(0, min(before - reserved, mandate.buffer_target_minor))
        return PlannerState(
            support_committed_by_beneficiary=by_ben,
            third_party_committed_month=third,
            buffer_current=buffer_current,
            income_month=income_month,
        )

    def build_policy_state(self, *, space_id: str, month: str, now: datetime, mandate: MandateRules,
                           rates: dict[str, Decimal], balance: int | None, kill_switch: bool,
                           exclude_intent_id: str | None) -> PolicyState:
        """Reconstruye TODO del registro (nada en memoria). Se llama dentro de `tx()`.

        reservado = comprometido (queued/pending/unknown) sin `succeeded`: lo ejecutado ya bajó el saldo del
        proveedor; lo pendiente o desconocido cuenta como gastado. Se excluye la propia intención.
        """
        rows = [r for r in self.intents_with_status(space_id, now)
                if r["status"] in COUNTING_STATUSES and r["id"] != exclude_intent_id]
        month_rows = [r for r in rows if r["business_month"] == month]
        reserved = sum(r["amount_minor"] for r in rows if r["status"] != "executed")
        team_ids = self.team_beneficiary_ids(space_id)
        third = sum(r["amount_minor"] for r in month_rows
                    if r["kind"] == "support_transfer" and not self.is_team_intent(r, team_ids))
        covered = frozenset((r["obligation_key"], r["obligation_month"]) for r in rows if r["kind"] == "own_payment")
        pending = 0
        for ob in mandate.obligations:
            if (ob.key, month) in covered:
                continue
            rate = Decimal(1) if ob.pay_currency == "USD" else rates.get(ob.pay_currency)
            if rate:
                pending += debit_for_pay(ob.pay_amount_minor, ob.pay_currency, rate)
        return PolicyState(
            kill_switch=kill_switch,
            paused=self.is_paused(space_id),
            balance=balance,
            reserved=reserved,
            committed_third_party=third,
            income_month=self.planned_base_month(space_id, month),
            pending_obligations=pending,
            covered_obligations=covered,
        )

    def month_of(self, space_id: str, dt: datetime) -> str:
        return business_month(dt, self.space(space_id)["timezone"])
