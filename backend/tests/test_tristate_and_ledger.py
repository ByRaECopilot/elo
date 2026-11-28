"""Tri-estado de ejecución, registro append-only, dinero entero y topes reconstruidos del registro."""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from apoyo.belo import SimulatedBelo
from apoyo.domain import MandateRules, Money
from apoyo.ledger import APPEND_ONLY_TABLES, Ledger, tables_missing_append_only

from .conftest import demo_cut
from .helpers import Flaky, lucia_rules, make, new_space, run_income


def flaky_container(settings, clock, prices, mode, only=None):
    belo = SimulatedBelo(settings.sim_db_path, clock)
    op = Flaky(belo, mode, only)
    return make(settings, clock, prices, belo=belo, operator=op), op


def statuses(c, sid):
    return {r["purpose"] or r["kind"]: r["status"] for r in c.ledger.intents_with_status(sid, c.clock())}


# ---------------------------------------------------------------- tri-estado
@pytest.mark.parametrize("mode", ["raise", "hang", "garbage"])
async def test_ambiguo_es_unknown_nunca_failed_y_cuenta_como_gastado(settings, clock, prices, mode):
    settings = replace(settings, operator_timeout_s=0.05)
    c, op = flaky_container(settings, clock, prices, mode, only={"send_transfer"})
    sid = await new_space(c)
    report = await run_income(c, sid)
    assert report.outcome == "planned"
    st = statuses(c, sid)
    assert st["luz y gas"] == "unknown"           # no `failed`
    assert st["cuota de la facultad"] == "pending_approval"
    assert "failed" not in st.values()
    # el cupo NO se reabre: lo desconocido y lo pendiente cuentan
    state = c.ledger.build_policy_state(
        space_id=sid, month="2026-11", now=clock(), mandate=lucia_rules(), rates={}, balance=None, kill_switch=False,
        exclude_intent_id=None)
    assert state.committed_third_party == 5143 + 11429
    assert state.reserved == 5143 + 11429       # Graciela (unknown) y Tomás (pendiente) siguen reservados
    # y el resultado quedó registrado con su código
    row = c.ledger.conn.execute("SELECT outcome, error_code FROM execution_results WHERE outcome='unknown'").fetchone()
    assert row["outcome"] == "unknown"
    assert row["error_code"] in ("TIMEOUT", "TRANSPORT_ERROR", None) or mode == "garbage"


async def test_matar_la_llamada_a_mitad_deja_un_start_sin_resultado_que_cuenta(settings, clock, prices):
    c, op = flaky_container(settings, clock, prices, "cancel", only={"send_transfer"})
    sid = await new_space(c)
    with pytest.raises(asyncio.CancelledError):
        await run_income(c, sid)
    graciela = c.ledger.conn.execute("SELECT i.id FROM intents i WHERE purpose='luz y gas'").fetchone()["id"]
    assert c.ledger.start_for_intent(graciela) is not None
    assert c.ledger.last_result_for_start(c.ledger.start_for_intent(graciela)["id"]) is None
    assert c.ledger.status_of(graciela, clock()) == "unknown"
    state = c.ledger.build_policy_state(space_id=sid, month="2026-11", now=clock(), mandate=lucia_rules(), rates={},
                                        balance=None, kill_switch=False, exclude_intent_id=None)
    assert state.committed_third_party >= 5143


async def test_failed_solo_si_el_proveedor_lo_afirma(settings, clock, prices):
    c, op = flaky_container(settings, clock, prices, "failed", only={"send_transfer"})
    sid = await new_space(c)
    await run_income(c, sid)
    st = statuses(c, sid)
    assert st["luz y gas"] == "failed"
    state = c.ledger.build_policy_state(space_id=sid, month="2026-11", now=clock(), mandate=lucia_rules(), rates={},
                                        balance=None, kill_switch=False, exclude_intent_id=None)
    assert state.committed_third_party == 11429   # solo Tomás (pendiente): lo fallido no cuenta


async def test_una_ejecucion_por_intencion_y_resultado_definitivo_no_se_pisa(settings, clock, prices):
    c, op = flaky_container(settings, clock, prices, "ok")
    sid = await new_space(c)
    await run_income(c, sid)
    calls = op.calls
    rent = c.ledger.conn.execute("SELECT id FROM intents WHERE obligation_key='rent'").fetchone()["id"]
    await c.guardian.execute_intent(rent)         # ya ejecutada: no vuelve a llamar al proveedor
    await c.guardian.execute_intent(rent)
    assert op.calls == calls
    start = c.ledger.start_for_intent(rent)
    with pytest.raises(RuntimeError):
        c.ledger.insert_result(start_id=start["id"], outcome="failed", provider_ref=None, received_minor=None,
                               received_currency=None, error_code="X", rail=None, raw=None, now=clock())
    with pytest.raises(sqlite3.IntegrityError):    # UNIQUE(execution_starts.intent_id)
        c.ledger.insert_start(intent_id=rent, verdict_id=start["verdict_id"], provider="simulated",
                              idempotency_key="otra", now=clock())


async def test_el_proveedor_es_idempotente_misma_clave_no_mueve_dos_veces(settings, clock, prices):
    from apoyo.belo import DestinationRef, Payment

    belo = SimulatedBelo(settings.sim_db_path, clock)
    await belo.seed_space("s", "demo_default")
    await belo.inject_income("s", 100_000, "USD", "x")
    pay = Payment(10_000, "USD", 37_500, "PEN", None, 100)
    dest = DestinationRef("biller", "b", "Alquiler")
    r1 = await belo.pay_bill("s", destination=dest, payment=pay, reference="r", idempotency_key="k1")
    r2 = await belo.pay_bill("s", destination=dest, payment=pay, reference="r", idempotency_key="k1")
    assert r1.provider_ref == r2.provider_ref
    main = next(b for b in await belo.get_balances("s") if b.pocket == "main")
    assert main.amount_minor == 90_000


# ---------------------------------------------------------------- append-only
def test_todas_las_tablas_de_negocio_tienen_triggers(tmp_path):
    assert tables_missing_append_only(Ledger(str(tmp_path / "a.sqlite")).conn) == []


def test_sonda_negativa_una_tabla_sin_triggers_se_detecta(tmp_path):
    ledger = Ledger(str(tmp_path / "b.sqlite"))
    ledger.conn.execute("CREATE TABLE rogue (id TEXT PRIMARY KEY, amount_minor INTEGER) STRICT")
    assert tables_missing_append_only(ledger.conn) == ["rogue"]
    ledger.conn.execute("INSERT INTO rogue VALUES ('a', 1)")
    ledger.conn.execute("UPDATE rogue SET amount_minor = 2")   # sin trigger: la historia SÍ se reescribe
    assert ledger.conn.execute("SELECT amount_minor FROM rogue").fetchone()[0] == 2


def test_update_y_delete_abortan_en_cada_tabla_con_filas(api, app, clock):
    api.two_collections()
    cut = demo_cut(api, app, clock)
    approval = cut["intents"][3]["approval"]["id"]
    api.post(f"/approvals/{approval}/decision", {"decision": "approve"})
    api.post("/pause", {"paused": True})
    assert api.post("/demo/card-purchase").status_code == 200       # una compra con la tarjeta: fila en expense_labels
    ledger: Ledger = app.state.container.ledger
    from apoyo.domain import QuoteRecord, now_utc
    ledger.insert_quote(QuoteRecord("q1", "USDT/ARS", "1750", "1760", None, "ok", None, now_utc()))
    _filas_de_telegram_y_palabra_secreta(ledger, cut["intents"][3]["destination"]["id"])
    for table in APPEND_ONLY_TABLES:
        before = ledger.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        assert before > 0, f"la prueba debe tener filas en {table}"
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            ledger.conn.execute(f"UPDATE {table} SET {_first_column(ledger, table)} = {_first_column(ledger, table)}")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            ledger.conn.execute(f"DELETE FROM {table}")
        assert ledger.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == before


def _first_column(ledger: Ledger, table: str) -> str:
    return ledger.conn.execute(f"PRAGMA table_info({table})").fetchall()[0][1]


def _filas_de_telegram_y_palabra_secreta(ledger: Ledger, destination_id: str) -> None:
    """Las tablas que llenan F-12 y F-13 también deben aceptar sus filas y proteger la historia."""
    c = ledger.conn
    sp, ses = (c.execute("SELECT space_id, id FROM sessions LIMIT 1").fetchone())
    ben = c.execute("SELECT beneficiary_id FROM destinations WHERE id=?", (destination_id,)).fetchone()[0]
    t = "2026-11-28T15:00:00.000Z"
    c.execute("INSERT INTO telegram_invites VALUES('i1',?,'owner',NULL,'h1',?,?,?)", (sp, ses, t, t))
    c.execute("INSERT INTO telegram_invites VALUES('i2',?,'beneficiary',?,'h2',?,?,?)", (sp, ben, ses, t, t))
    c.execute("INSERT INTO telegram_links VALUES('l1',?,'owner',NULL,'i1',11,11,?)", (sp, t))
    c.execute("INSERT INTO telegram_updates VALUES(1,?)", (t,))
    c.execute("INSERT INTO notifications VALUES('n1',?,'l1','cut_report','x',5,'sent',NULL,?)", (sp, t))
    c.execute("INSERT INTO mandate_drafts VALUES('d1',?,'telegram','l1','{}',?)", (sp, t))
    c.execute("INSERT INTO destination_secrets VALUES('s1',?,?,'scrypt','{}','aa','bb',1,?,?)",
              (sp, destination_id, ses, t))
    c.execute("INSERT INTO verification_attempts VALUES('v1',?,?,'s1','demo',NULL,0,?)", (sp, destination_id, t))
    c.execute("INSERT INTO destination_status_events VALUES('e9',?,?,'pending_verification','secret_set','s1',?)",
              (sp, destination_id, t))
