"""Esquema v2 (27 tablas), barrera por huella, semilla v2 y puertos con sus `Null*`."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from apoyo.app import build_container, create_app, guard_registry
from apoyo.belo import SimulatedBelo
from apoyo.config import ConfigError
from apoyo.domain import MandateRules
from apoyo.domain.ports import (
    NullInviteIssuer,
    NullNotifier,
    NullVerifier,
    TelegramActor,
    TelegramDisabled,
    TelegramStatus,
    WebActor,
)
from apoyo.ledger import APPEND_ONLY_TABLES, Ledger, SchemaMismatch, schema_fingerprint, tables_missing_append_only
from apoyo.ledger.barrier import check_registry
from apoyo.ledger.schema import TABLES_SQL, create_schema, expected_fingerprint

from .helpers import make, new_space

NOW = datetime(2026, 11, 28, 15, 0, tzinfo=UTC)
V2_TABLES = {
    "spaces", "sessions", "pause_events", "beneficiaries", "destinations", "destination_secrets",
    "verification_attempts", "destination_status_events", "mandate_versions", "observed_movements", "fx_quotes",
    "demo_cut_requests", "cut_runs", "cut_incomes", "plans", "intents", "policy_verdicts", "approval_requests",
    "telegram_invites", "telegram_links", "telegram_updates", "notifications", "mandate_drafts",
    "approval_decisions", "execution_starts", "execution_results", "expense_labels",
}


def _tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


# ---------------------------------------------------------------- esquema
def test_el_esquema_v2_tiene_las_27_tablas_y_todas_son_append_only(tmp_path):
    ledger = Ledger(str(tmp_path / "a.sqlite"))
    assert _tables(ledger.conn) == V2_TABLES and len(V2_TABLES) == 27
    assert set(APPEND_ONLY_TABLES) == V2_TABLES
    assert tables_missing_append_only(ledger.conn) == []


def test_las_tablas_retiradas_ya_no_existen(tmp_path):
    ledger = Ledger(str(tmp_path / "a.sqlite"))
    assert "quarantined_messages" not in _tables(ledger.conn) and "cycles" not in _tables(ledger.conn)
    cols = {r[1] for r in ledger.conn.execute("PRAGMA table_info(destinations)")}
    assert "source_message_id" not in cols and {"requires_verification", "replaces_destination_id"} <= cols
    assert "origin" not in {r[1] for r in ledger.conn.execute("PRAGMA table_info(intents)")}


def test_las_claves_foraneas_del_esquema_son_consistentes(tmp_path):
    ledger = Ledger(str(tmp_path / "a.sqlite"))
    assert ledger.conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert ledger.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_los_check_de_destinos_protegen_la_coherencia(tmp_path):
    ledger = Ledger(str(tmp_path / "a.sqlite"))
    sid = ledger.create_space(kind="demo", provider="simulated", persona_key="p", timezone="America/Lima",
                              ip_hash=None, now=NOW)
    ben = ledger.add_beneficiary(sid, "Ana", "hermana", NOW)
    ok = ledger.add_destination(space_id=sid, kind="bank_account", address="1", label="x", provenance="user_registered",
                                beneficiary_id=ben, now=NOW)
    assert ledger.conn.execute("SELECT requires_verification FROM destinations WHERE id=?", (ok,)).fetchone()[0] == 1
    with pytest.raises(sqlite3.IntegrityError):    # un biller no lleva beneficiario
        ledger.add_destination(space_id=sid, kind="biller", address="2", label="x", provenance="user_registered",
                               beneficiary_id=ben, now=NOW)
    with pytest.raises(sqlite3.IntegrityError):    # own_goal solo lo crea el sistema
        ledger.add_destination(space_id=sid, kind="own_goal", address="3", label="x", provenance="user_registered",
                               beneficiary_id=None, now=NOW)
    with pytest.raises(sqlite3.IntegrityError):    # un destino se reemplaza a lo sumo una vez
        for n in (1, 2):
            ledger.add_destination(space_id=sid, kind="bank_account", address=f"r{n}", label="x",
                                   provenance="user_registered", beneficiary_id=ben, now=NOW,
                                   replaces_destination_id=ok)


def test_un_corte_por_instante_y_un_cobro_se_reparte_una_vez(tmp_path):
    ledger = Ledger(str(tmp_path / "a.sqlite"))
    sid = ledger.create_space(kind="demo", provider="simulated", persona_key="p", timezone="America/Lima",
                              ip_hash=None, now=NOW)
    kw = dict(space_id=sid, scheduled_for=NOW, trigger="schedule", demo_request_id=None, mandate_version_id=None,
              outcome="no_income", base_minor=0, business_month="2026-11", error_code=None, started_at=NOW,
              recorded_at=NOW)
    cut = ledger.insert_cut_run(**kw)
    with pytest.raises(sqlite3.IntegrityError):
        ledger.insert_cut_run(**kw)
    ledger.insert_movement(space_id=sid, provider="simulated", external_id="e", direction="in", amount_minor=100,
                           currency="USD", counterparty=None, description=None, occurred_at=NOW, observed_at=NOW,
                           classification="income", provider_ref=None, raw_json="{}")
    mv = ledger.conn.execute("SELECT id FROM observed_movements").fetchone()[0]
    ledger.insert_cut_income(mv, cut, sid)
    with pytest.raises(sqlite3.IntegrityError):
        ledger.insert_cut_income(mv, cut, sid)
    assert ledger.unplanned_incomes(sid) == []


# ---------------------------------------------------------------- huella y barrera
def test_la_huella_es_estable_y_coincide_con_la_de_un_registro_nuevo(tmp_path):
    ledger = Ledger(str(tmp_path / "a.sqlite"))
    assert schema_fingerprint(ledger.conn) == expected_fingerprint()
    other = Ledger(str(tmp_path / "b.sqlite"))
    assert schema_fingerprint(other.conn) == schema_fingerprint(ledger.conn)


def test_la_huella_ignora_espacios_y_se_mueve_con_cualquier_cambio_de_esquema(tmp_path):
    a, b, c = (sqlite3.connect(":memory:") for _ in range(3))
    create_schema(a)
    b.executescript(TABLES_SQL.replace("CREATE TABLE spaces (\n  id TEXT PRIMARY KEY,",
                                       "CREATE TABLE spaces (\n    id    TEXT    PRIMARY KEY,"))
    from apoyo.ledger.schema import trigger_sql
    b.executescript("".join(trigger_sql(t) for t in APPEND_ONLY_TABLES))
    assert schema_fingerprint(a) == schema_fingerprint(b)             # solo espacios: misma huella
    create_schema(c)
    c.execute("CREATE INDEX ix_extra ON spaces(kind)")
    assert schema_fingerprint(c) != schema_fingerprint(a)             # un índice nuevo la mueve
    c.execute("DROP INDEX ix_extra")
    c.execute("DROP TRIGGER spaces_no_update")
    assert schema_fingerprint(c) != schema_fingerprint(a)             # y también un trigger menos


def _stale_registry(path: str) -> str:
    """Un registro con otro esquema (el v1: una tabla que v2 retira)."""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE quarantined_messages (id TEXT PRIMARY KEY) STRICT")
    conn.commit()
    conn.close()
    return path


def test_barrera_vacio_se_crea_y_huella_igual_sigue(tmp_path):
    db, sim = str(tmp_path / "apoyo.sqlite"), str(tmp_path / "sim_belo.sqlite")
    assert check_registry(db, sim, allow_recreate=False, now=NOW) == "created"
    Ledger(db).close()
    assert check_registry(db, sim, allow_recreate=False, now=NOW) == "same"


def test_barrera_en_dev_aparta_registro_y_simulador_y_crea_uno_nuevo(tmp_path, settings, clock):
    settings = replace(settings, app_env="dev")
    _stale_registry(settings.db_path)
    SimulatedBelo(settings.sim_db_path, clock).conn.close()
    assert guard_registry(settings, NOW) == "recreated"
    names = sorted(p.name for p in tmp_path.iterdir())
    assert not any(n in ("apoyo.sqlite", "sim.sqlite") for n in names)
    assert any(n.startswith("apoyo.old-") and n.endswith("-20261128T150000Z.sqlite") for n in names)
    assert any(n.startswith("sim.old-") and n.endswith("-20261128T150000Z.sqlite") for n in names)
    container, _ = build_container(settings, clock=clock)           # y arranca con el esquema v2
    assert schema_fingerprint(container.ledger.conn) == expected_fingerprint()
    old = next(p for p in tmp_path.iterdir() if p.name.startswith("apoyo.old-"))
    assert sqlite3.connect(old).execute("SELECT name FROM sqlite_master WHERE name='quarantined_messages'").fetchone()


def test_barrera_en_prod_no_arranca_y_no_toca_nada(tmp_path, settings, clock):
    settings = replace(settings, app_env="prod", session_salt="una-sal-propia")
    _stale_registry(settings.db_path)
    before = sorted(p.name for p in tmp_path.iterdir())
    with pytest.raises(ConfigError, match="hay que recrearlo"):
        create_app(settings, clock=clock)
    assert sorted(p.name for p in tmp_path.iterdir()) == before       # nunca se borra ni se migra en sitio


def test_abrir_a_mano_un_registro_con_otro_esquema_falla(tmp_path):
    path = _stale_registry(str(tmp_path / "x.sqlite"))
    with pytest.raises(SchemaMismatch):
        Ledger(path)


# ---------------------------------------------------------------- semilla v2
async def test_la_semilla_trae_cortes_plazo_y_cuentas_confirmadas(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c)
    rules = MandateRules.from_json(c.ledger.latest_mandate(sid)["rules_json"])
    assert [r.model_dump() for r in rules.cut_schedule.rules] == [
        {"kind": "monthly_day", "day": 15, "time": "18:00"}, {"kind": "month_end", "time": "18:00"}]
    assert rules.approval_window_minutes == 15
    states = {d["label"]: c.ledger.verification_state(d["id"]) for d in c.ledger.destinations(sid)}
    assert states == {"Alquiler · Lima": "not_required", "Celular e internet": "not_required",
                      "Graciela · Rosario": "verified", "Tomás · Rosario": "verified", "Arjun · belo": "verified",
                      "Viaje a Rosario": "not_required"}
    events = c.ledger.conn.execute("SELECT status, reason, secret_id FROM destination_status_events").fetchall()
    assert [(e["status"], e["reason"], e["secret_id"]) for e in events] == [("verified", "seed", None)] * 3


async def test_una_cuenta_de_familiar_sin_eventos_es_pendiente_fail_closed(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c, seed=False)
    ben = c.ledger.add_beneficiary(sid, "Ana", "hermana", clock())
    did = c.ledger.add_destination(space_id=sid, kind="bank_account", address="9", label="Ana", provenance="user_registered",
                                   beneficiary_id=ben, now=clock())
    assert c.ledger.verification_state(did) == "pending_verification"


async def test_el_destino_vigente_sigue_la_cadena_de_reemplazos(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c, seed=False)
    ben = c.ledger.add_beneficiary(sid, "Ana", "hermana", clock())
    add = lambda addr, repl=None: c.ledger.add_destination(  # noqa: E731
        space_id=sid, kind="bank_account", address=addr, label=addr, provenance="user_registered",
        beneficiary_id=ben, now=clock(), replaces_destination_id=repl)
    first = add("a")
    second = add("b", first)
    third = add("c", second)
    assert c.ledger.current_destination(first)["id"] == third
    assert c.ledger.current_destination(third)["id"] == third
    assert c.ledger.destination_view(first).replaced and not c.ledger.destination_view(third).replaced


# ---------------------------------------------------------------- puertos
async def test_los_null_hacen_lo_que_dice_el_contrato():
    assert await NullVerifier().attempt("s", "d", "palabra", channel="demo", telegram_link_id=None) == "ignored"
    assert NullVerifier().pending_round_for("s", "b") is None
    issuer = NullInviteIssuer()
    with pytest.raises(TelegramDisabled):
        issuer.issue("s", role="owner", beneficiary_id=None, session_id="x")
    assert issuer.is_linked("s", "b") is False
    assert issuer.telegram_status("s") == TelegramStatus("off", None, False)
    n = NullNotifier()
    assert await n.cut_recorded("s", "c") is None and await n.approval_closed("s", "a") is None
    assert await n.verification_changed("s", "d") is None and await n.verification_requested("s", "d") is None
    assert WebActor("x").session_id == "x" and TelegramActor("l").telegram_link_id == "l"


def test_el_container_cablea_los_null_mientras_no_haya_otras_piezas(settings, clock, prices):
    """La palabra secreta (F-13) no depende de Telegram: el verificador es el servicio real aun con Telegram apagado."""
    from apoyo.verification import VerificationService
    c = make(settings, clock, prices)
    assert isinstance(c.invites, NullInviteIssuer) and isinstance(c.verifier, VerificationService)
    assert isinstance(c.notifier, NullNotifier)
    mine = NullNotifier()
    assert make(replace(settings, db_path=settings.db_path + "2"), clock, prices, notifier=mine).notifier is mine
