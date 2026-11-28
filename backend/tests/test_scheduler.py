"""Scheduler: dispara el MISMO motor, barre aprobaciones caducadas y despierta con `wake()`."""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from apoyo.app import create_app
from apoyo.domain import iso
from apoyo.scheduler import Scheduler

from .conftest import ORIGIN, Api
from .helpers import make, new_space

LIMA_END_OF_MONTH = datetime(2026, 11, 30, 23, 0, tzinfo=UTC)       # 30-nov 18:00 en Lima


async def test_el_corte_del_plan_corre_en_su_hora_y_una_sola_vez(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c, kind="owner")                                          # firmado el 28-nov 15:00Z
    await c.controls.inject_income(sid, 200_000, "USD", "x")
    sched = Scheduler(c.pipeline, c.ledger, settings, clock)
    assert await sched.tick() == 1
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM cut_runs").fetchone()[0] == 0       # aún no es la hora
    clock.now = LIMA_END_OF_MONTH - timedelta(seconds=1)
    await sched.tick()
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM cut_runs").fetchone()[0] == 0
    clock.now = LIMA_END_OF_MONTH + timedelta(seconds=30)
    await sched.tick()
    cut = c.ledger.conn.execute("SELECT * FROM cut_runs").fetchone()
    assert (cut["trigger"], cut["scheduled_for"], cut["outcome"]) == ("schedule", iso(LIMA_END_OF_MONTH), "planned")
    assert cut["business_month"] == "2026-11" and cut["base_minor"] == 200_000
    await sched.tick()                                                # segunda vuelta: idempotente
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM cut_runs").fetchone()[0] == 1
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM plans").fetchone()[0] == 1
    # el 30-nov paga también los pagos propios de diciembre (el siguiente corte, el 15, cae después de su vencimiento)
    months = {r["obligation_month"] for r in c.ledger.conn.execute("SELECT obligation_month FROM intents "
                                                                      "WHERE kind='own_payment'")}
    assert months == {"2026-11", "2026-12"}


async def test_un_servidor_apagado_varios_cortes_corre_uno_con_todo_lo_pendiente(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c, kind="owner")      # un espacio owner se revisa siempre; uno demo, solo con actividad < 12 h
    await c.controls.inject_income(sid, 200_000, "USD", "x")
    sched = Scheduler(c.pipeline, c.ledger, settings, clock)
    clock.now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)             # pasaron el 30-nov y el 15-dic
    await sched.tick()
    cuts = c.ledger.conn.execute("SELECT scheduled_for, base_minor FROM cut_runs").fetchall()
    assert [(r["scheduled_for"], r["base_minor"]) for r in cuts] == [(iso(datetime(2026, 12, 15, 23, 0, tzinfo=UTC)), 200_000)]


async def test_el_corte_de_demo_corre_a_su_hora_con_el_mismo_motor(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c)
    sess = "s-demo"
    c.ledger.create_session(sid_hash=sess, space_id=sid, csrf_hash="x", now=clock(), expires=clock() + timedelta(hours=1))
    await c.controls.inject_income(sid, 200_000, "USD", "x")
    c.ledger.add_demo_cut_request(space_id=sid, scheduled_for=clock() + timedelta(seconds=10), session_id=sess, now=clock())
    sched = Scheduler(c.pipeline, c.ledger, settings, clock)
    await sched.tick()
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM cut_runs").fetchone()[0] == 0
    clock.advance(seconds=10)
    await sched.tick()
    cut = c.ledger.conn.execute("SELECT * FROM cut_runs").fetchone()
    assert (cut["trigger"], cut["outcome"]) == ("demo", "planned") and cut["demo_request_id"]
    assert c.pipeline.next_cut(sid, clock())[1] == "schedule"          # la solicitud ya corrió


async def test_el_barrido_escribe_expired_y_no_reasigna_la_reserva(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c)
    await c.controls.inject_income(sid, 200_000, "USD", "x")
    await c.pipeline.run_cut(sid, clock(), "schedule")
    sched = Scheduler(c.pipeline, c.ledger, settings, clock)
    await sched.tick()
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM approval_decisions").fetchone()[0] == 0
    clock.advance(minutes=16)
    await sched.tick()
    row = c.ledger.conn.execute("SELECT decision, decided_by, channel, session_id FROM approval_decisions").fetchone()
    assert (row["decision"], row["decided_by"], row["channel"], row["session_id"]) == ("expired", "system_ttl", "system", None)
    statuses = {r["purpose"] or r["kind"]: r["status"] for r in c.ledger.intents_with_status(sid, clock())}
    assert statuses["cuota de la facultad"] == "expired"
    # la reserva quedó libre y NO se reasignó: ningún movimiento nuevo salió hacia otro destino
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM execution_starts").fetchone()[0] == 4
    await sched.tick()                                                # un barrido repetido no escribe dos veces
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM approval_decisions").fetchone()[0] == 1


def test_wake_hace_que_el_corte_de_demo_corra_menos_de_un_segundo_despues_de_su_hora(settings, prices):
    """El bucle real: intervalo largo (120 s) y reloj real; solo `wake()` hace que mire la solicitud de demo."""
    app = create_app(replace(settings, scheduler_enabled=True, scheduler_interval_seconds=120), prices=prices)
    with TestClient(app, base_url=ORIGIN) as client:
        api = Api(client)
        api.login()
        api.two_collections()
        started = time.monotonic()
        r = api.post("/demo/cut", {"in_seconds": 10})
        assert r.json()["next_cut"]["seconds_left"] == 10
        cut = None
        while time.monotonic() - started < 14:
            cuts = api.get("/cuts").json()["cuts"]
            if cuts:
                cut = cuts[0]
                break
            time.sleep(0.05)
        elapsed = time.monotonic() - started
        assert cut is not None and cut["outcome"] == "planned" and cut["trigger"] == "demo"
        assert 9.9 <= elapsed <= 11.5, elapsed
