"""Presupuesto de tiempo del «Simular corte en N»: el corte corre a su hora aunque otro espacio tenga al modelo lento.

La medición en producción (2026-11-28) mostró el corte entero en ~90 ms tras su hora; el riesgo es que un gasto con
comercio desconocido (categoría por LLM, hasta 8 s en serie) de OTRO espacio activo retrase la vuelta del scheduler.
"""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta

from apoyo.expenses import ExpenseService
from apoyo.scheduler import Scheduler

from .helpers import make, new_space

SLOW_LLM_S = 3.0              # un modelo lento (el tope real es 8 s por gasto)
CUT_BUDGET_S = 1.0            # el corte de demo debe quedar registrado en menos de esto, con el modelo lento


async def test_el_corte_de_demo_no_espera_al_modelo_lento_de_otro_espacio(settings, clock, prices):
    c = make(settings, clock, prices)
    other = await new_space(c)                                   # primero en la lista: su gasto se categoriza antes
    await c.controls.inject_income(other, 200_000, "USD", "fund")
    await c.controls.inject_card_purchase(other, merchant="Inversiones Delta S.A.C.", amount_minor=6_000,
                                          currency="PEN", usd_debit_minor=1_600, client_request_id="p1")
    mine = await new_space(c)
    sess = "s-demo"
    c.ledger.create_session(sid_hash=sess, space_id=mine, csrf_hash="x", now=clock(), expires=clock() + timedelta(hours=1))
    await c.controls.inject_income(mine, 200_000, "USD", "x")
    c.ledger.add_demo_cut_request(space_id=mine, scheduled_for=clock(), session_id=sess, now=clock())

    entered: list[int] = []

    async def slow_categorize(merchant: str, space_id: str | None) -> str | None:
        entered.append(c.ledger.conn.execute("SELECT COUNT(*) FROM cut_runs").fetchone()[0])
        await asyncio.sleep(SLOW_LLM_S)
        return "other"

    expenses = ExpenseService(c.ledger, prices, clock, categorize=slow_categorize)
    sched = Scheduler(c.pipeline, c.ledger, settings, clock, expenses)

    started = time.monotonic()
    tick = asyncio.create_task(sched.tick())
    try:
        while c.ledger.conn.execute("SELECT COUNT(*) FROM cut_runs WHERE trigger='demo'").fetchone()[0] == 0:
            assert time.monotonic() - started < CUT_BUDGET_S, "el corte de demo esperó al modelo lento"
            await asyncio.sleep(0.01)
    finally:
        tick.cancel()
        await asyncio.gather(tick, return_exceptions=True)
    cut = c.ledger.conn.execute("SELECT outcome, space_id FROM cut_runs WHERE trigger='demo'").fetchone()
    assert (cut["outcome"], cut["space_id"]) == ("planned", mine)
    assert time.monotonic() - started < CUT_BUDGET_S
