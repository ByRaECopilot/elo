"""Esquema de `belo_moves.sqlite` (database.md): dinero real, aparte del registro principal.

Todo STRICT, dinero en enteros (centavos de la moneda de la alcancía) y append-only por triggers, salvo `write_link`
(se borra al desconectar). Aparte del registro principal porque este está protegido por huella de esquema: agregarle
tablas obligaría a recrearlo (ADR-0002 D1).
"""

from __future__ import annotations

import sqlite3

SCHEMA_VERSION = 1

TABLES_SQL = """
CREATE TABLE IF NOT EXISTS write_link (
  space_id TEXT PRIMARY KEY,
  tokens_enc TEXT NOT NULL,
  scope TEXT NOT NULL,
  linked_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS link_events (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('linked','unlinked','scope_rejected')),
  scope TEXT,
  created_at TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS ix_link_events_space ON link_events(space_id, created_at);

CREATE TABLE IF NOT EXISTS pinned_vaults (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL,
  vault_ref TEXT NOT NULL,
  currency TEXT NOT NULL CHECK (currency IN ('USDT','USDC')),
  label TEXT NOT NULL,
  pinned_session_id TEXT NOT NULL,
  created_at TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS ix_pinned_vaults_space ON pinned_vaults(space_id, created_at);

CREATE TABLE IF NOT EXISTS vault_moves (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL,
  source_intent_id TEXT NOT NULL UNIQUE,
  pinned_vault_id TEXT NOT NULL REFERENCES pinned_vaults(id),
  source_amount_minor INTEGER NOT NULL CHECK (source_amount_minor > 0),
  amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
  currency TEXT NOT NULL CHECK (currency IN ('USDT','USDC')),
  first_time INTEGER NOT NULL CHECK (first_time IN (0,1)),
  proposal_sha256 TEXT NOT NULL,
  policy_version TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  CHECK (amount_minor <= source_amount_minor)
) STRICT;
CREATE INDEX IF NOT EXISTS ix_vault_moves_space ON vault_moves(space_id, created_at);

CREATE TABLE IF NOT EXISTS vault_move_verdicts (
  id TEXT PRIMARY KEY,
  vault_move_id TEXT NOT NULL REFERENCES vault_moves(id),
  stage TEXT NOT NULL CHECK (stage IN ('proposal','pre_initiate')),
  outcome TEXT NOT NULL CHECK (outcome IN ('allowed','blocked')),
  primary_code TEXT NOT NULL,
  codes_json TEXT NOT NULL,
  state_json TEXT NOT NULL,
  evaluated_at TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS ix_vault_move_verdicts ON vault_move_verdicts(vault_move_id, evaluated_at);

CREATE TABLE IF NOT EXISTS vault_move_decisions (
  id TEXT PRIMARY KEY,
  vault_move_id TEXT NOT NULL UNIQUE REFERENCES vault_moves(id),
  decision TEXT NOT NULL CHECK (decision IN ('approved','rejected','expired')),
  decided_by TEXT NOT NULL CHECK (decided_by IN ('user','system_ttl')),
  session_id TEXT,
  proposal_sha256 TEXT NOT NULL,
  decided_at TEXT NOT NULL,
  CHECK ((decided_by = 'user') = (session_id IS NOT NULL))
) STRICT;

CREATE TABLE IF NOT EXISTS vault_move_starts (
  id TEXT PRIMARY KEY,
  vault_move_id TEXT NOT NULL UNIQUE REFERENCES vault_moves(id),
  space_id TEXT NOT NULL,
  verdict_id TEXT NOT NULL REFERENCES vault_move_verdicts(id),
  idempotency_key TEXT NOT NULL UNIQUE,
  started_at TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS ix_vault_move_starts_space ON vault_move_starts(space_id, started_at);

CREATE TABLE IF NOT EXISTS vault_move_events (
  id TEXT PRIMARY KEY,
  vault_move_id TEXT NOT NULL REFERENCES vault_moves(id),
  kind TEXT NOT NULL CHECK (kind IN ('initiate_result','code_submitted','confirm_result','status_poll',
                                      'code_window_closed','reconciliation','operator_resolution')),
  provider_ref TEXT,
  provider_status TEXT CHECK (provider_status IN ('awaiting_code','pending','success','failed','unknown')),
  error_code TEXT,
  detail_json TEXT NOT NULL,
  created_at TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS ix_vault_move_events ON vault_move_events(vault_move_id, created_at);

CREATE TABLE IF NOT EXISTS vault_move_pauses (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL,
  paused INTEGER NOT NULL CHECK (paused IN (0,1)),
  reason TEXT NOT NULL CHECK (reason IN ('reconciliation_mismatch','operator')),
  created_at TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS ix_vault_move_pauses ON vault_move_pauses(space_id, created_at);
"""

APPEND_ONLY_TABLES = (
    "link_events", "pinned_vaults", "vault_moves", "vault_move_verdicts", "vault_move_decisions",
    "vault_move_starts", "vault_move_events", "vault_move_pauses",
)


def trigger_sql(table: str) -> str:
    return (
        f"CREATE TRIGGER IF NOT EXISTS {table}_no_update BEFORE UPDATE ON {table} "
        f"BEGIN SELECT RAISE(ABORT, 'append-only'); END;\n"
        f"CREATE TRIGGER IF NOT EXISTS {table}_no_delete BEFORE DELETE ON {table} "
        f"BEGIN SELECT RAISE(ABORT, 'append-only'); END;\n"
    )


def create_schema(conn) -> None:
    conn.executescript(TABLES_SQL + "".join(trigger_sql(t) for t in APPEND_ONLY_TABLES))


def tables_missing_append_only(conn: sqlite3.Connection) -> list[str]:
    """Tablas append-only sin alguno de sus dos triggers. Vacío = el registro de movimientos reales es append-only."""
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    return [t for t in APPEND_ONLY_TABLES
            if f"{t}_no_update" not in names or f"{t}_no_delete" not in names]
