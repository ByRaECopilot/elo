from datetime import timedelta
from apoyo.assistant import accept_text_for
from apoyo.scheduler import Scheduler
from tests.helpers import make
from tests.test_repartir_ahora import SESSION, cuts, owner_space
from tests.test_asistente_activo import go_real, executed

"""Una solicitud de corte de prueba guardada antes de vincular belo no reparte con belo real y el asistente activo."""


async def test_solicitud_de_prueba_guardada_no_reparte_con_belo_real_y_asistente(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    at = clock() + timedelta(seconds=600)
    c.ledger.add_demo_cut_request(space_id=sid, scheduled_for=at, session_id=SESSION, now=clock())  # creada sin vinculo real
    go_real(c)
    c.assistant.enable(sid, accept_text_for(1), 1, SESSION, clock())
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    await c.controls.inject_income(sid, 80_000, "USD", "i2", counterparty="Proyecto con agencia")
    await c.pipeline.observer.sync(sid)
    clock.advance(seconds=700)
    await Scheduler(c.pipeline, c.ledger, settings, clock)._run_due_demo_cut(sid)
    assert [(r["trigger"], r["outcome"], r["error_code"]) for r in cuts(c, sid)] == [("demo", "error", "DEMO_CUT_NOT_FOR_REAL")]
    assert executed(c, sid) == 0
