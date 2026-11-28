"""F-11 con F-12 y F-13 ya fusionados: el corte avisa por Telegram con las vistas reales y una cuenta sin confirmar no recibe apoyo."""

from __future__ import annotations

from datetime import timedelta

from .conftest import demo_cut
from .helpers import new_space
from .telegram_helpers import LUCIA_CHAT, link_chat, make_tg, press

WORD = "Mandarina"


# ---------------------------------------------------------------- la cuenta sin confirmar no recibe apoyo (extremo a extremo)
def test_corte_real_con_cuenta_nueva_pendiente_bloquea_el_apoyo_hasta_que_el_familiar_responde(api, app, clock):
    mv = api.get("/mandate").json()
    tomas = next(b for b in mv["beneficiaries"] if b["display_name"] == "Tomás")
    old = tomas["destinations"][0]
    assert old["verification"]["status"] == "verified"

    # Lucía cambia la cuenta de Tomás: nace pendiente de confirmar y el plan firmado no se toca
    r = api.post("/destinations", {"beneficiary_id": tomas["id"], "kind": "bank_account", "address": "0170000000000099887766",
                                   "label": "Tomás · cuenta nueva", "secret_word": WORD, "secret_shared_by_call": True,
                                   "replaces_destination_id": old["id"]})
    assert r.status_code == 200, r.text
    new = r.json()["destination"]
    assert new["verification"]["status"] == "pending_verification"

    api.two_collections()
    cut = demo_cut(api, app, clock)
    graciela, tomas_intent = cut["intents"][2], cut["intents"][3]
    assert graciela["status"] == "executed"
    assert tomas_intent["destination"]["id"] == new["id"]          # el corte usa la cuenta vigente
    assert tomas_intent["status"] == "blocked"
    assert tomas_intent["verdict"]["primary_code"] == "DESTINATION_NOT_VERIFIED"
    assert tomas_intent["execution"] is None and tomas_intent["approval"] is None     # nada salió ni espera OK
    assert tomas_intent["explanation"]["text"].startswith("Frené ARS 200.000,00 (USD 114,29) hacia Tomás · cuenta nueva: "
                                                          "Esa cuenta todavía no confirmó la palabra secreta")
    assert [i["status"] for i in cut["intents"]] == ["executed", "executed", "executed", "blocked", "executed"]
    assert api.get("/summary").json()["support"]["display"] == "USD 51,43"      # lo bloqueado no cuenta como apoyo

    # el familiar responde la palabra: la cuenta queda confirmada y el siguiente corte sí envía
    r = api.post("/demo/beneficiary-reply", {"destination_id": new["id"], "word": WORD})
    assert r.status_code == 200 and r.json()["result"] == "verified", r.text
    clock.advance(minutes=1)
    api.collect("us_client", "c9", amount=100_000)
    second = demo_cut(api, app, clock, seconds=20)
    tomas2 = next(i for i in second["intents"] if i["purpose"] == "cuota de la facultad")
    assert tomas2["destination"]["id"] == new["id"] and tomas2["status"] == "pending_approval"   # pasa a pedir OK


# ---------------------------------------------------------------- los avisos por Telegram con las vistas reales
async def test_el_corte_avisa_a_la_duena_por_telegram_con_el_resumen_las_lineas_y_los_botones(settings, clock, prices):
    c, tg, _verifier, _llm = make_tg(settings, clock, prices)
    space = await new_space(c)
    await link_chat(c, space, LUCIA_CHAT)
    await c.controls.inject_income(space, 120_000, "USD", "a", counterparty="Cliente de EE. UU.")
    await c.controls.inject_income(space, 80_000, "USD", "b", counterparty="Proyecto freelance")
    report = await c.pipeline.run_cut(space, clock() + timedelta(seconds=10), "schedule")
    assert report.outcome == "planned"
    texts = tg.texts_to(LUCIA_CHAT)
    summary = next(t for t in texts if t.startswith("Corte del "))
    assert summary.startswith("Corte del sáb 28-nov 10:00: repartí USD 2.000,00 que cobraste en el período. "
                              "Pagos propios USD 520,00, apoyo USD 165,72, reserva USD 300,00, ahorro USD 304,28. "
                              "Necesita tu OK: USD 114,29 para Tomás.")
    assert summary.count("\n• ") == 5 and "• Pagué S/ 1.800,00 (USD 480,00) de Alquiler · Lima" in summary
    ask = next(m for m in tg.sent if m["chat_id"] == LUCIA_CHAT and m["buttons"])
    assert ask["text"].startswith("Preparé ARS 200.000,00 (USD 114,29) para Tomás (cuota de la facultad).")
    assert [label for label, _ in ask["buttons"]] == ["Aprobar", "No enviar"]
    # «Aprobar» en Telegram pasa por el mismo guardián y ejecuta
    await press(c, LUCIA_CHAT, ask["buttons"][0][1])
    tomas = next(r for r in c.ledger.intents_with_status(space, clock()) if r["purpose"] == "cuota de la facultad")
    assert tomas["status"] == "executed"
    assert c.ledger.approval_for_intent(tomas["id"])["channel"] == "telegram"


async def test_las_vistas_del_motor_leen_el_corte_y_el_periodo(settings, clock, prices):
    c, tg, _verifier, _llm = make_tg(settings, clock, prices)
    space = await new_space(c)
    views = c.telegram_updates._views
    assert await views.period_text(space) == "Próximo corte: lun 30-nov 18:00. Todavía no hay cobros por repartir."
    await c.controls.inject_income(space, 120_000, "USD", "a")
    await c.pipeline.observer.sync(space)
    assert await views.period_text(space) == ("Próximo corte: lun 30-nov 18:00. Llevas USD 1.200,00 en 1 cobro por "
                                              "repartir; no muevo nada hasta el corte.")
    report = await c.pipeline.run_cut(space, clock() + timedelta(seconds=1), "schedule")
    notice = await views.cut_notice(space, report.cut_run_id)
    assert notice.text.startswith("Corte del sáb 28-nov 10:00: repartí USD 1.200,00")
    assert len(notice.lines) == len(report.intent_ids)
    assert await views.cut_notice("otro-espacio", report.cut_run_id) is None       # nunca el corte de otro espacio
    assert await views.cut_notice(space, "inexistente") is None
    no_mandate = await new_space(c, seed=False)
    assert await views.period_text(no_mandate) == "Falta tu firma en el plan: sin ella no hay cortes."
