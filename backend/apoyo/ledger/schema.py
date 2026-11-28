"""Esquema v2 del registro (database.md): 27 tablas STRICT, dinero entero, append-only por triggers.

Una sola dueña del esquema: lo que otros módulos necesiten leer o escribir se pide aquí. La barrera de versión
es la huella (`schema_fingerprint`), no un número.
"""

from __future__ import annotations

import hashlib
import sqlite3

TABLES_SQL = """
CREATE TABLE spaces (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('demo','owner')),
  provider TEXT NOT NULL CHECK (provider IN ('simulated','mcp')),
  persona_key TEXT NOT NULL,
  timezone TEXT NOT NULL,
  created_ip_hash TEXT,
  created_at TEXT NOT NULL,
  owner_uid TEXT UNIQUE,
  owner_name TEXT,
  CHECK (provider = 'simulated' OR kind = 'owner'),
  CHECK (kind = 'owner' OR (owner_uid IS NULL AND owner_name IS NULL))
) STRICT;

CREATE TABLE sessions (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  csrf_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
) STRICT;

CREATE TABLE pause_events (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  paused INTEGER NOT NULL CHECK (paused IN (0,1)),
  session_id TEXT REFERENCES sessions(id),
  created_at TEXT NOT NULL
) STRICT;
CREATE INDEX ix_pause_events_space ON pause_events(space_id, created_at);

CREATE TABLE beneficiaries (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  display_name TEXT NOT NULL,
  relationship TEXT NOT NULL,
  created_at TEXT NOT NULL
) STRICT;

CREATE TABLE destinations (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  beneficiary_id TEXT REFERENCES beneficiaries(id),
  kind TEXT NOT NULL CHECK (kind IN ('phone','belo_tag','bank_account','biller','own_goal')),
  address_normalized TEXT NOT NULL,
  label TEXT NOT NULL,
  provenance TEXT NOT NULL CHECK (provenance IN ('user_registered','system')),
  requires_verification INTEGER NOT NULL CHECK (requires_verification IN (0,1)),
  replaces_destination_id TEXT UNIQUE REFERENCES destinations(id),
  created_session_id TEXT REFERENCES sessions(id),
  created_at TEXT NOT NULL,
  CHECK ((beneficiary_id IS NOT NULL) = (requires_verification = 1)),
  CHECK ((kind IN ('biller','own_goal')) = (beneficiary_id IS NULL)),
  CHECK (kind <> 'own_goal' OR provenance = 'system')
) STRICT;
CREATE INDEX ix_destinations_space ON destinations(space_id, kind, address_normalized);

CREATE TABLE destination_secrets (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  destination_id TEXT NOT NULL REFERENCES destinations(id),
  kdf TEXT NOT NULL CHECK (kdf = 'scrypt'),
  kdf_params TEXT NOT NULL,
  salt_hex TEXT NOT NULL,
  hash_hex TEXT NOT NULL,
  shared_by_call INTEGER NOT NULL CHECK (shared_by_call = 1),
  set_session_id TEXT NOT NULL REFERENCES sessions(id),
  created_at TEXT NOT NULL
) STRICT;
CREATE INDEX ix_destination_secrets_dest ON destination_secrets(destination_id, created_at);

CREATE TABLE verification_attempts (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  destination_id TEXT NOT NULL REFERENCES destinations(id),
  secret_id TEXT NOT NULL REFERENCES destination_secrets(id),
  channel TEXT NOT NULL CHECK (channel IN ('telegram','demo')),
  telegram_link_id TEXT REFERENCES telegram_links(id),
  matched INTEGER NOT NULL CHECK (matched IN (0,1)),
  attempted_at TEXT NOT NULL,
  CHECK ((channel = 'telegram') = (telegram_link_id IS NOT NULL))
) STRICT;
CREATE INDEX ix_verification_attempts ON verification_attempts(destination_id, attempted_at);

CREATE TABLE destination_status_events (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  destination_id TEXT NOT NULL REFERENCES destinations(id),
  status TEXT NOT NULL CHECK (status IN ('pending_verification','verified','held')),
  reason TEXT NOT NULL CHECK (reason IN ('secret_set','secret_matched','too_many_attempts','seed')),
  secret_id TEXT REFERENCES destination_secrets(id),
  created_at TEXT NOT NULL,
  CHECK ((reason = 'seed') = (secret_id IS NULL)),
  CHECK (reason <> 'seed' OR status = 'verified')
) STRICT;
CREATE INDEX ix_destination_status ON destination_status_events(destination_id, created_at);

CREATE TABLE mandate_versions (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  version INTEGER NOT NULL CHECK (version >= 1),
  rules_json TEXT NOT NULL,
  rules_sha256 TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('preset','nl_draft','form')),
  signed_session_id TEXT REFERENCES sessions(id),
  signed_at TEXT NOT NULL,
  UNIQUE (space_id, version)
) STRICT;

CREATE TABLE observed_movements (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  provider TEXT NOT NULL CHECK (provider IN ('simulated','mcp')),
  external_id TEXT NOT NULL,
  direction TEXT NOT NULL CHECK (direction IN ('in','out')),
  amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
  currency TEXT NOT NULL,
  counterparty TEXT,
  description TEXT,
  occurred_at TEXT NOT NULL,
  observed_at TEXT NOT NULL,
  classification TEXT NOT NULL CHECK (classification IN ('income','own_execution','other')),
  provider_ref TEXT,
  raw_json TEXT NOT NULL,
  UNIQUE (space_id, provider, external_id)
) STRICT;

CREATE TABLE fx_quotes (
  id TEXT PRIMARY KEY,
  pair_code TEXT NOT NULL,
  bid TEXT,
  ask TEXT,
  spread TEXT,
  status TEXT NOT NULL CHECK (status IN ('ok','error')),
  error_type TEXT,
  fetched_at TEXT NOT NULL,
  CHECK (status = 'error' OR (bid IS NOT NULL AND ask IS NOT NULL))
) STRICT;
CREATE INDEX ix_fx_quotes_pair ON fx_quotes(pair_code, fetched_at);

CREATE TABLE demo_cut_requests (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  scheduled_for TEXT NOT NULL,
  session_id TEXT NOT NULL REFERENCES sessions(id),
  created_at TEXT NOT NULL
) STRICT;
CREATE INDEX ix_demo_cut_requests ON demo_cut_requests(space_id, created_at);

CREATE TABLE cut_runs (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  scheduled_for TEXT NOT NULL,
  trigger TEXT NOT NULL CHECK (trigger IN ('schedule','demo')),
  demo_request_id TEXT REFERENCES demo_cut_requests(id),
  mandate_version_id TEXT REFERENCES mandate_versions(id),
  outcome TEXT NOT NULL CHECK (outcome IN ('planned','no_income','no_mandate','paused','error')),
  base_minor INTEGER NOT NULL CHECK (base_minor >= 0),
  base_currency TEXT NOT NULL CHECK (base_currency = 'USD'),
  business_month TEXT NOT NULL,
  error_code TEXT,
  started_at TEXT NOT NULL,
  recorded_at TEXT NOT NULL,
  UNIQUE (space_id, scheduled_for),
  CHECK ((trigger = 'demo') = (demo_request_id IS NOT NULL)),
  CHECK ((outcome = 'error') = (error_code IS NOT NULL)),
  CHECK (outcome = 'planned' OR base_minor = 0)
) STRICT;
CREATE INDEX ix_cut_runs_space ON cut_runs(space_id, scheduled_for);

CREATE TABLE cut_incomes (
  movement_id TEXT PRIMARY KEY REFERENCES observed_movements(id),
  cut_run_id TEXT NOT NULL REFERENCES cut_runs(id),
  space_id TEXT NOT NULL REFERENCES spaces(id)
) STRICT;
CREATE INDEX ix_cut_incomes_run ON cut_incomes(cut_run_id);

CREATE TABLE plans (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  cut_run_id TEXT NOT NULL UNIQUE REFERENCES cut_runs(id),
  mandate_version_id TEXT NOT NULL REFERENCES mandate_versions(id),
  base_minor INTEGER NOT NULL CHECK (base_minor > 0),
  currency TEXT NOT NULL CHECK (currency = 'USD'),
  buffer_reserved_minor INTEGER NOT NULL CHECK (buffer_reserved_minor >= 0),
  options_json TEXT NOT NULL,
  chosen_option_key TEXT NOT NULL CHECK (chosen_option_key IN ('as_mandated','support_prorata','support_by_priority','support_hold')),
  chosen_by TEXT NOT NULL CHECK (chosen_by IN ('single_option','llm','safe_default')),
  reason_code TEXT NOT NULL CHECK (reason_code IN ('AS_MANDATED','SUPPORT_TRIMMED')),
  trim_reason TEXT CHECK (trim_reason IN ('support_cap','not_enough')),
  llm_outcome TEXT,
  llm_error_type TEXT,
  created_at TEXT NOT NULL,
  CHECK ((reason_code = 'SUPPORT_TRIMMED') = (trim_reason IS NOT NULL))
) STRICT;

CREATE TABLE intents (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  plan_id TEXT NOT NULL REFERENCES plans(id),
  mandate_version_id TEXT NOT NULL REFERENCES mandate_versions(id),
  kind TEXT NOT NULL CHECK (kind IN ('own_payment','support_transfer','savings_conversion')),
  obligation_key TEXT,
  obligation_month TEXT,
  beneficiary_id TEXT REFERENCES beneficiaries(id),
  destination_id TEXT REFERENCES destinations(id),
  amount_minor INTEGER NOT NULL,
  currency TEXT NOT NULL,
  pay_amount_minor INTEGER NOT NULL,
  pay_currency TEXT NOT NULL,
  fx_rate TEXT,
  fx_source TEXT CHECK (fx_source IN ('belo_public_api','belo_public_api_fallback','static_fallback','simulated_fixed')),
  fx_quote_id TEXT REFERENCES fx_quotes(id),
  purpose TEXT,
  business_month TEXT NOT NULL,
  idempotency_key TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  CHECK ((kind = 'own_payment') = (obligation_key IS NOT NULL AND obligation_month IS NOT NULL))
) STRICT;
CREATE INDEX ix_intents_space_month ON intents(space_id, business_month);
CREATE INDEX ix_intents_obligation ON intents(space_id, obligation_key, obligation_month);

CREATE TABLE policy_verdicts (
  id TEXT PRIMARY KEY,
  intent_id TEXT NOT NULL REFERENCES intents(id),
  stage TEXT NOT NULL CHECK (stage IN ('initial','pre_execution','reevaluation')),
  outcome TEXT NOT NULL CHECK (outcome IN ('auto','needs_approval','blocked')),
  primary_code TEXT NOT NULL,
  codes_json TEXT NOT NULL,
  state_json TEXT NOT NULL,
  policy_version TEXT NOT NULL,
  evaluated_at TEXT NOT NULL
) STRICT;
CREATE INDEX ix_verdicts_intent ON policy_verdicts(intent_id, evaluated_at);

CREATE TABLE approval_requests (
  id TEXT PRIMARY KEY,
  intent_id TEXT NOT NULL UNIQUE REFERENCES intents(id),
  verdict_id TEXT NOT NULL REFERENCES policy_verdicts(id),
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
) STRICT;

CREATE TABLE telegram_invites (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  role TEXT NOT NULL CHECK (role IN ('owner','beneficiary')),
  beneficiary_id TEXT REFERENCES beneficiaries(id),
  token_hash TEXT NOT NULL UNIQUE,
  created_session_id TEXT NOT NULL REFERENCES sessions(id),
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  CHECK ((role = 'beneficiary') = (beneficiary_id IS NOT NULL))
) STRICT;

CREATE TABLE telegram_links (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  role TEXT NOT NULL CHECK (role IN ('owner','beneficiary')),
  beneficiary_id TEXT REFERENCES beneficiaries(id),
  invite_id TEXT NOT NULL UNIQUE REFERENCES telegram_invites(id),
  telegram_user_id INTEGER NOT NULL,
  chat_id INTEGER NOT NULL,
  linked_at TEXT NOT NULL,
  CHECK ((role = 'beneficiary') = (beneficiary_id IS NOT NULL))
) STRICT;
CREATE INDEX ix_telegram_links_chat ON telegram_links(chat_id, linked_at);
CREATE INDEX ix_telegram_links_space ON telegram_links(space_id, role, linked_at);

CREATE TABLE telegram_updates (
  update_id INTEGER PRIMARY KEY,
  received_at TEXT NOT NULL
) STRICT;

CREATE TABLE notifications (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  telegram_link_id TEXT NOT NULL REFERENCES telegram_links(id),
  kind TEXT NOT NULL CHECK (kind IN ('cut_report','approval_request','approval_closed',
    'verification_prompt','verification_result','link_confirmed','draft_ready','expense_notice','expense_question')),
  subject_id TEXT,
  telegram_message_id INTEGER,
  outcome TEXT NOT NULL CHECK (outcome IN ('sent','failed')),
  error_type TEXT,
  created_at TEXT NOT NULL,
  CHECK ((outcome = 'sent') = (telegram_message_id IS NOT NULL))
) STRICT;
CREATE INDEX ix_notifications_subject ON notifications(kind, subject_id);

CREATE TABLE mandate_drafts (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  channel TEXT NOT NULL CHECK (channel = 'telegram'),
  telegram_link_id TEXT NOT NULL REFERENCES telegram_links(id),
  draft_json TEXT NOT NULL,
  created_at TEXT NOT NULL
) STRICT;
CREATE INDEX ix_mandate_drafts_space ON mandate_drafts(space_id, created_at);

CREATE TABLE approval_decisions (
  id TEXT PRIMARY KEY,
  approval_request_id TEXT NOT NULL UNIQUE REFERENCES approval_requests(id),
  decision TEXT NOT NULL CHECK (decision IN ('approved','rejected','expired')),
  decided_by TEXT NOT NULL CHECK (decided_by IN ('user','system_ttl')),
  channel TEXT NOT NULL CHECK (channel IN ('web','telegram','system')),
  session_id TEXT REFERENCES sessions(id),
  telegram_link_id TEXT REFERENCES telegram_links(id),
  decided_at TEXT NOT NULL,
  CHECK ((channel = 'web') = (session_id IS NOT NULL)),
  CHECK ((channel = 'telegram') = (telegram_link_id IS NOT NULL)),
  CHECK ((decided_by = 'system_ttl') = (channel = 'system')),
  CHECK (decided_by = 'user' OR decision = 'expired')
) STRICT;

CREATE TABLE execution_starts (
  id TEXT PRIMARY KEY,
  intent_id TEXT NOT NULL UNIQUE REFERENCES intents(id),
  verdict_id TEXT NOT NULL REFERENCES policy_verdicts(id),
  provider TEXT NOT NULL CHECK (provider IN ('simulated','mcp')),
  idempotency_key TEXT NOT NULL UNIQUE,
  started_at TEXT NOT NULL
) STRICT;

CREATE TABLE execution_results (
  id TEXT PRIMARY KEY,
  start_id TEXT NOT NULL REFERENCES execution_starts(id),
  outcome TEXT NOT NULL CHECK (outcome IN ('succeeded','failed','unknown')),
  provider_ref TEXT,
  received_minor INTEGER,
  received_currency TEXT,
  fx_quote_id TEXT REFERENCES fx_quotes(id),
  error_code TEXT,
  rail_json TEXT,
  raw_response_json TEXT,
  recorded_at TEXT NOT NULL
) STRICT;
CREATE INDEX ix_exec_results_start ON execution_results(start_id, recorded_at);

CREATE TABLE expense_labels (
  id TEXT PRIMARY KEY,
  space_id TEXT NOT NULL REFERENCES spaces(id),
  movement_id TEXT NOT NULL REFERENCES observed_movements(id),
  revision INTEGER NOT NULL CHECK (revision >= 1),
  category TEXT NOT NULL CHECK (category IN ('food','transport','housing','services','health','leisure','shopping',
    'education','other')),
  categorized_by TEXT NOT NULL CHECK (categorized_by IN ('rules','llm','user')),
  note TEXT CHECK (note IS NULL OR length(note) <= 60),
  usd_minor INTEGER NOT NULL CHECK (usd_minor > 0),
  fx_rate TEXT,
  fx_source TEXT CHECK (fx_source IN ('belo_public_api','belo_public_api_fallback','static_fallback','simulated_fixed')),
  channel TEXT NOT NULL CHECK (channel IN ('system','web','telegram')),
  session_id TEXT REFERENCES sessions(id),
  telegram_link_id TEXT REFERENCES telegram_links(id),
  created_at TEXT NOT NULL,
  UNIQUE (movement_id, revision),
  CHECK ((revision = 1) = (channel = 'system')),
  CHECK ((channel = 'web') = (session_id IS NOT NULL)),
  CHECK ((channel = 'telegram') = (telegram_link_id IS NOT NULL)),
  CHECK ((fx_rate IS NULL) = (fx_source IS NULL))
) STRICT;
CREATE INDEX ix_expense_labels_space ON expense_labels(space_id, created_at);
"""

APPEND_ONLY_TABLES = (
    "spaces", "sessions", "pause_events", "beneficiaries", "destinations", "destination_secrets",
    "verification_attempts", "destination_status_events", "mandate_versions", "observed_movements", "fx_quotes",
    "demo_cut_requests", "cut_runs", "cut_incomes", "plans", "intents", "policy_verdicts", "approval_requests",
    "telegram_invites", "telegram_links", "telegram_updates", "notifications", "mandate_drafts",
    "approval_decisions", "execution_starts", "execution_results", "expense_labels",
)


def trigger_sql(table: str) -> str:
    return (
        f"CREATE TRIGGER {table}_no_update BEFORE UPDATE ON {table} "
        f"BEGIN SELECT RAISE(ABORT, 'append-only'); END;\n"
        f"CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table} "
        f"BEGIN SELECT RAISE(ABORT, 'append-only'); END;\n"
    )


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(TABLES_SQL + "".join(trigger_sql(t) for t in APPEND_ONLY_TABLES))


def tables_missing_append_only(conn: sqlite3.Connection) -> list[str]:
    """Tablas de negocio sin AMBOS triggers (UPDATE y DELETE). Vacío = el registro es append-only."""
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    return [n for n in names if f"{n}_no_update" not in triggers or f"{n}_no_delete" not in triggers]


def schema_fingerprint(conn: sqlite3.Connection) -> str:
    """sha256 de (type, name, sql con espacios colapsados) de tablas, índices y triggers, sin `sqlite_%`.

    Cualquier cambio de esquema mueve la huella sin que nadie tenga que subir un número de versión.
    """
    rows = conn.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE type IN ('table','index','trigger') "
        "AND name NOT LIKE 'sqlite_%' ORDER BY type, name").fetchall()
    digest = hashlib.sha256()
    for typ, name, sql in rows:
        digest.update(f"{typ}|{name}|{' '.join((sql or '').split())}\n".encode("utf-8"))
    return digest.hexdigest()


_expected: str | None = None


def expected_fingerprint() -> str:
    """Huella del esquema v2, calculada creándolo en una base en memoria."""
    global _expected
    if _expected is None:
        conn = sqlite3.connect(":memory:")
        try:
            create_schema(conn)
            _expected = schema_fingerprint(conn)
        finally:
            conn.close()
    return _expected


def is_empty_registry(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchone()[0] == 0
