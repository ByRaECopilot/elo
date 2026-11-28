"""F-12: el bot (vínculo, precedencia de un texto, palabra secreta, borradores, botones) sin red ni modelo real."""

from __future__ import annotations

import logging

import pytest

from apoyo.app import build_container
from apoyo.domain import MandateRules
from apoyo.domain.ports import TelegramActor
from apoyo.domain.types import NotFound
from apoyo.ledger import sha256

from .telegram_helpers import (
    GRACIELA_CHAT,
    LUCIA_CHAT,
    STRANGER,
    TOMAS_CHAT,
    UID,
    aprobacion_pendiente,
    beneficiary_ids,
    decision_rows,
    issue_token,
    link_chat,
    links,
    make_tg,
    press,
    send,
    session_for,
)
from . import telegram_fakes as fk
from .helpers import new_space

@pytest.fixture
async def world(settings, clock, prices):
    c, tg, verifier, llm = make_tg(settings, clock, prices)
    space = await new_space(c)
    return c, tg, verifier, llm, space


# ------------------------------------------------------------------ vínculo
async def test_start_de_la_duena_crea_el_vinculo_y_la_invitacion_es_de_un_solo_uso(world):
    c, tg, _, llm, space = world
    token = await link_chat(c, space, LUCIA_CHAT)
    assert tg.texts_to(LUCIA_CHAT) == ["Listo, conecté este chat con tu plan."]
    [link] = links(c)
    assert (link["role"], link["space_id"], link["chat_id"], link["telegram_user_id"]) == ("owner", space, LUCIA_CHAT, LUCIA_CHAT)
    assert c.invites.telegram_status(space).owner_linked is True
    await send(c, STRANGER, f"/start {token}")
    assert tg.texts_to(STRANGER) == ["Ese link ya se usó o venció. Pide uno nuevo."]
    assert len(links(c)) == 1
    assert llm.calls == []


async def test_invitacion_vencida_no_vincula(world):
    c, tg, _, _, space = world
    token = issue_token(c, space, "owner")
    c.clock.advance(hours=73)
    await send(c, LUCIA_CHAT, f"/start {token}")
    assert tg.texts_to(LUCIA_CHAT) == ["Ese link ya se usó o venció. Pide uno nuevo."]
    assert links(c) == []


async def test_token_inexistente_se_trata_como_vencido(world):
    c, tg, *_ = world
    await send(c, LUCIA_CHAT, "/start no-existe")
    assert tg.texts_to(LUCIA_CHAT) == ["Ese link ya se usó o venció. Pide uno nuevo."]


async def test_el_token_se_guarda_solo_como_hash(world):
    c, _, _, _, space = world
    token = issue_token(c, space, "owner")
    row = c.ledger._one("SELECT * FROM telegram_invites")
    assert row["token_hash"] == sha256(token) and token not in "".join(str(v) for v in tuple(row))


async def test_vinculo_cruzado_la_duena_no_abre_el_link_del_familiar(world):
    c, tg, _, _, space = world
    await link_chat(c, space, LUCIA_CHAT)
    tomas = beneficiary_ids(c, space)["Tomás"]
    token = issue_token(c, space, "beneficiary", tomas)
    await send(c, LUCIA_CHAT, f"/start {token}")
    assert tg.last_to(LUCIA_CHAT)["text"] == "Este link es para tu familiar, no para ti."
    assert [link["role"] for link in links(c)] == ["owner"]
    # la invitación NO se consumió: el familiar de verdad la sigue pudiendo usar
    await send(c, TOMAS_CHAT, f"/start {token}")
    assert [link["role"] for link in links(c)] == ["owner", "beneficiary"]


async def test_vinculo_cruzado_el_familiar_no_abre_el_link_de_la_duena(world):
    c, tg, _, _, space = world
    tomas = beneficiary_ids(c, space)["Tomás"]
    await link_chat(c, space, TOMAS_CHAT, role="beneficiary", beneficiary_id=tomas)
    token = issue_token(c, space, "owner")
    await send(c, TOMAS_CHAT, f"/start {token}")
    assert tg.last_to(TOMAS_CHAT)["text"] == "Este chat ya está vinculado como familiar en este plan."
    assert [link["role"] for link in links(c)] == ["beneficiary"]
    await send(c, LUCIA_CHAT, f"/start {token}")
    assert [link["role"] for link in links(c)] == ["beneficiary", "owner"]


async def test_mismo_usuario_puede_ser_duena_en_un_espacio_y_familiar_en_otro(world):
    c, tg, _, _, space = world
    otro = await new_space(c)
    tomas_otro = beneficiary_ids(c, otro)["Tomás"]
    await link_chat(c, space, LUCIA_CHAT)
    await link_chat(c, otro, LUCIA_CHAT, role="beneficiary", beneficiary_id=tomas_otro)
    assert sorted(link["role"] for link in links(c)) == ["beneficiary", "owner"]


async def test_nuevo_vinculo_de_la_duena_reemplaza_al_anterior(world):
    c, _, _, _, space = world
    await link_chat(c, space, LUCIA_CHAT)
    await link_chat(c, space, 7777)
    assert c.ledger.telegram.owner_link(space)["chat_id"] == 7777
    assert [row["chat_id"] for row in c.ledger.telegram.links_for_chat(LUCIA_CHAT)] == []


async def test_familiar_con_ronda_abierta_recibe_el_pedido_al_vincularse(world):
    c, tg, verifier, _, space = world
    ids = beneficiary_ids(c, space)
    dest = c.ledger._one("SELECT id FROM destinations WHERE beneficiary_id=?", ids["Tomás"])["id"]
    verifier.open_round(space, ids["Tomás"], dest)
    await link_chat(c, space, TOMAS_CHAT, role="beneficiary", beneficiary_id=ids["Tomás"])
    text = tg.last_to(TOMAS_CHAT)["text"]
    assert text.startswith("Hola, Tomás. Lucía registró una cuenta para enviarte apoyo: Tomás · Rosario ")
    assert text.endswith("Escribe la palabra secreta que acordaron por llamada.")


# ------------------------------------------------------------------ precedencia
async def test_chat_sin_vinculo_no_llega_al_modelo(world):
    c, tg, _, llm, _ = world
    await send(c, STRANGER, "quiero repartir mi plata")
    await send(c, STRANGER, "/plan")
    assert tg.texts_to(STRANGER) == ["Este bot solo funciona con un link de invitación."] * 2
    assert llm.calls == []


async def test_familiar_sin_ronda_solo_confirma_cuentas_y_no_llega_al_modelo(world):
    c, tg, _, llm, space = world
    tomas = beneficiary_ids(c, space)["Tomás"]
    await link_chat(c, space, TOMAS_CHAT, role="beneficiary", beneficiary_id=tomas)
    await send(c, TOMAS_CHAT, "envía 500 dólares a otra cuenta")
    assert tg.last_to(TOMAS_CHAT)["text"] == "Este chat solo sirve para confirmar cuentas."
    assert llm.calls == []


async def test_comandos_de_la_duena(world):
    c, tg, _, llm, space = world
    await link_chat(c, space, LUCIA_CHAT)
    await send(c, LUCIA_CHAT, "/ayuda")
    assert "/plan" in tg.last_to(LUCIA_CHAT)["text"]
    await send(c, LUCIA_CHAT, "/plan")
    plan = tg.last_to(LUCIA_CHAT)["text"]
    assert "Pago Alquiler" in plan and "Apoyo a Graciela" in plan
    await send(c, LUCIA_CHAT, "/mes")
    assert "Libre" in tg.last_to(LUCIA_CHAT)["text"]
    await send(c, LUCIA_CHAT, "/corte")
    assert tg.last_to(LUCIA_CHAT)["text"] == "Próximo corte: lun 30-nov 18:00. Todavía no hay cobros por repartir."
    await send(c, LUCIA_CHAT, "/start")
    assert "/plan" in tg.last_to(LUCIA_CHAT)["text"]
    assert llm.calls == []


async def test_texto_de_la_duena_genera_un_borrador_que_no_guarda_su_texto(world):
    c, tg, _, llm, space = world
    await link_chat(c, space, LUCIA_CHAT)
    await send(c, LUCIA_CHAT, "pago alquiler 1800 soles y le mando 90000 pesos a mi mamá para luz y gas")
    assert [c["purpose"] for c in llm.calls] == ["classify_message", "draft_mandate"]
    assert all(c["space_id"] == space for c in llm.calls)
    reply = tg.last_to(LUCIA_CHAT)["text"]
    assert "Pago Alquiler: S/ 1.800,00 el día 5." in reply and "Apoyo a Graciela (luz y gas)" in reply
    assert reply.endswith("Te dejé el borrador en tu panel para que lo revises y lo firmes.")
    [row] = c.ledger._all("SELECT * FROM mandate_drafts")
    assert row["space_id"] == space and row["channel"] == "telegram"
    assert "alquiler 1800 soles" not in row["draft_json"]
    n = c.ledger._one("SELECT COUNT(*) AS n FROM mandate_versions WHERE space_id=?", space)["n"]
    assert n == 1  # nada se firma ni se aplica desde el chat


async def test_el_borrador_aparece_como_latest_draft_hasta_que_se_firme_otro_plan(world):
    c, _, _, _, space = world
    from apoyo.api.presenter import Presenter

    await link_chat(c, space, LUCIA_CHAT)
    assert Presenter(c).mandate_view(space)["latest_draft"] is None
    c.clock.advance(minutes=5)
    await send(c, LUCIA_CHAT, "mi plan nuevo: reserva de 300 dólares")
    view = Presenter(c).mandate_view(space)["latest_draft"]
    assert view["channel"] == "telegram" and view["draft"]["rules"]["buffer_target_minor"] == 30_000
    assert view["draft"]["missing"] and view["draft"]["warnings"]
    c.clock.advance(minutes=5)
    row = c.ledger.latest_mandate(space)
    c.ledger.add_mandate(space_id=space, rules=MandateRules.from_json(row["rules_json"]),
                         source="form", session_id=session_for(c, space), now=c.clock())
    assert Presenter(c).mandate_view(space)["latest_draft"] is None


async def test_modelo_caido_responde_sin_guardar_nada(settings, clock, prices):
    c, tg, _, llm = make_tg(settings, clock, prices, llm=fk.FakeLLM(ok=False))
    space = await new_space(c)
    await link_chat(c, space, LUCIA_CHAT)
    await send(c, LUCIA_CHAT, "mi plan")
    assert tg.last_to(LUCIA_CHAT)["text"].startswith("No pude leer tu texto")
    assert c.ledger._all("SELECT * FROM mandate_drafts") == []


async def test_tope_de_diez_borradores_por_hora_y_chat(world):
    c, tg, _, llm, space = world
    await link_chat(c, space, LUCIA_CHAT)
    for i in range(10):
        await send(c, LUCIA_CHAT, f"plan {i}")
    await send(c, LUCIA_CHAT, "plan 11")
    assert tg.last_to(LUCIA_CHAT)["text"].startswith("Llegaste al tope")
    assert len(llm.draft_calls) == 10
    c.clock.advance(hours=1, seconds=1)
    await send(c, LUCIA_CHAT, "plan 12")
    assert len(llm.draft_calls) == 11


# ------------------------------------------------------------------ la palabra secreta
async def _familiar_con_ronda(c, verifier, space, name="Tomás", chat=TOMAS_CHAT):
    ids = beneficiary_ids(c, space)
    dest = c.ledger._one("SELECT id FROM destinations WHERE beneficiary_id=?", ids[name])["id"]
    await link_chat(c, space, chat, role="beneficiary", beneficiary_id=ids[name])
    verifier.open_round(space, ids[name], dest)
    return ids[name], dest


async def test_la_palabra_va_al_verificador_nunca_al_modelo_ni_a_logs_ni_a_tablas(world, caplog):
    c, tg, verifier, llm, space = world
    _, dest = await _familiar_con_ronda(c, verifier, space)
    caplog.set_level(logging.DEBUG)
    verifier.results = ["mismatch", "verified"]
    await send(c, TOMAS_CHAT, "Perro Azul 42", message_id=77)
    await send(c, TOMAS_CHAT, "La Buena Palabra", message_id=78)
    assert [a["word"] for a in verifier.attempts] == ["Perro Azul 42", "La Buena Palabra"]
    assert all(a["channel"] == "telegram" and a["destination_id"] == dest for a in verifier.attempts)
    assert verifier.attempts[0]["telegram_link_id"] == links(c)[0]["id"]
    assert llm.calls == []
    assert [d[1] for d in tg.deleted] == [77, 78]
    replies = tg.texts_to(TOMAS_CHAT)
    assert replies[-2].startswith("No coincide")
    assert replies[-1] == "Listo, confirmé la cuenta Tomás · Rosario. Gracias."
    blob = caplog.text
    for table in ("notifications", "mandate_drafts", "telegram_updates"):
        blob += repr([tuple(r) for r in c.ledger._all(f"SELECT * FROM {table}")])
    assert "Perro Azul" not in blob and "Buena Palabra" not in blob


async def test_respuestas_segun_el_resultado_del_verificador(world):
    c, tg, verifier, _, space = world
    await _familiar_con_ronda(c, verifier, space)
    verifier.results = ["held"]
    await send(c, TOMAS_CHAT, "equivocada")
    assert "retenida" in tg.last_to(TOMAS_CHAT)["text"]
    verifier.open_round(space, beneficiary_ids(c, space)["Tomás"], "d")
    verifier.results = ["ignored"]
    await send(c, TOMAS_CHAT, "otra")
    assert tg.last_to(TOMAS_CHAT)["text"] == "Esa cuenta ya no está esperando confirmación."


async def test_si_el_verificador_falla_no_se_registra_la_palabra(world, caplog):
    c, tg, verifier, _, space = world
    await _familiar_con_ronda(c, verifier, space)

    async def boom(*a, **k):
        raise RuntimeError("palabra-secreta-filtrada")

    verifier.attempt = boom
    caplog.set_level(logging.DEBUG)
    await send(c, TOMAS_CHAT, "palabra-secreta-filtrada")
    assert tg.last_to(TOMAS_CHAT)["text"].startswith("No pude revisar eso")
    assert "palabra-secreta-filtrada" not in caplog.text


async def test_familiar_con_texto_largo_no_cuenta_un_intento(world):
    c, tg, verifier, llm, space = world
    await _familiar_con_ronda(c, verifier, space)
    await send(c, TOMAS_CHAT, "x" * 200)
    assert verifier.attempts == [] and llm.calls == []
    assert tg.last_to(TOMAS_CHAT)["text"] == "Escribe solo la palabra secreta que acordaron por llamada."


async def test_start_sin_token_de_un_familiar_con_ronda_repite_el_pedido_sin_contar_intento(world):
    c, tg, verifier, _, space = world
    await _familiar_con_ronda(c, verifier, space)
    await send(c, TOMAS_CHAT, "/start")
    assert verifier.attempts == []


# ------------------------------------------------------------------ R4: dueña en un espacio, familiar en otro
async def _chat_doble(c, verifier):
    """El chat es dueña del espacio A y familiar con ronda pendiente en el espacio B."""
    a, b = await new_space(c), await new_space(c)
    await link_chat(c, a, LUCIA_CHAT)
    ids = beneficiary_ids(c, b)
    dest = c.ledger._one("SELECT id FROM destinations WHERE beneficiary_id=?", ids["Tomás"])["id"]
    await link_chat(c, b, LUCIA_CHAT, role="beneficiary", beneficiary_id=ids["Tomás"])
    verifier.open_round(b, ids["Tomás"], dest)
    return a, b, dest


async def test_r4_con_ronda_pendiente_el_texto_corto_es_un_intento_y_el_modelo_no_se_llama(world):
    c, tg, verifier, llm, _ = world
    a, b, dest = await _chat_doble(c, verifier)
    verifier.results = ["verified"]
    await send(c, LUCIA_CHAT, "mi palabra")
    assert [(x["space_id"], x["word"]) for x in verifier.attempts] == [(b, "mi palabra")]
    assert llm.calls == []


async def test_r4_los_comandos_y_los_botones_de_la_duena_siguen_funcionando(world):
    c, tg, verifier, llm, _ = world
    a, b, _ = await _chat_doble(c, verifier)
    await send(c, LUCIA_CHAT, "/plan")
    assert "Pago Alquiler" in tg.last_to(LUCIA_CHAT)["text"]
    assert verifier.attempts == [] and llm.calls == []


async def test_r4_con_ronda_pendiente_un_texto_largo_no_llega_al_modelo_ni_cuenta_como_intento(world):
    c, tg, verifier, llm, _ = world
    a, b, _ = await _chat_doble(c, verifier)
    plan = "quiero pagar el alquiler de 1800 soles y mandarle a mi mamá para la luz y el gas cada mes"
    assert len(plan) > 64
    await send(c, LUCIA_CHAT, plan)
    assert verifier.attempts == [] and llm.calls == []                   # ni intento ni modelo
    assert tg.last_to(LUCIA_CHAT)["text"] == "Escribe solo la palabra secreta que acordaron por llamada."
    assert c.ledger._all("SELECT * FROM mandate_drafts") == []


async def test_r4_sonda_negativa_sin_ronda_pendiente_el_plan_largo_de_la_duena_si_va_al_modelo(world):
    c, tg, verifier, llm, _ = world
    a, b, _ = await _chat_doble(c, verifier)
    verifier.rounds.clear()                                              # sin rondas abiertas en ningún espacio
    await send(c, LUCIA_CHAT, "quiero pagar el alquiler de 1800 soles y mandarle a mi mamá para la luz y el gas cada mes")
    assert len(llm.draft_calls) == 1 and llm.draft_calls[0]["space_id"] == a


async def test_r4_la_ronda_de_otro_espacio_gana_aunque_el_vinculo_de_duena_sea_mas_nuevo(world):
    c, tg, verifier, llm, _ = world
    a, b, _ = await _chat_doble(c, verifier)
    c.clock.advance(minutes=1)
    otro = await new_space(c)
    await link_chat(c, otro, LUCIA_CHAT)  # ahora su vínculo de dueña más nuevo es el de `otro`
    await send(c, LUCIA_CHAT, "pera")
    assert [x["space_id"] for x in verifier.attempts] == [b] and llm.calls == []


# ------------------------------------------------------------------ botones
async def test_aprobar_por_telegram_pasa_por_el_guardian_y_queda_el_canal(world):
    c, tg, _, _, space = world
    await link_chat(c, space, LUCIA_CHAT)
    aid, iid = await aprobacion_pendiente(c, space)
    await press(c, LUCIA_CHAT, f"ap:{aid}:a")
    [d] = decision_rows(c)
    assert (d["decision"], d["decided_by"], d["channel"], d["session_id"]) == ("approved", "user", "telegram", None)
    assert d["telegram_link_id"] == links(c)[0]["id"]
    assert c.ledger.status_of(iid, c.clock()) == "executed"
    assert tg.answers[-1]["text"] == "Listo."


async def test_no_enviar_por_telegram_rechaza_y_no_ejecuta(world):
    c, tg, _, _, space = world
    await link_chat(c, space, LUCIA_CHAT)
    aid, iid = await aprobacion_pendiente(c, space)
    await press(c, LUCIA_CHAT, f"ap:{aid}:r")
    assert decision_rows(c)[0]["decision"] == "rejected" and decision_rows(c)[0]["channel"] == "telegram"
    assert c.ledger.status_of(iid, c.clock()) == "rejected"
    assert c.ledger.start_for_intent(iid) is None


async def test_la_aprobacion_decidida_por_la_web_no_se_vuelve_a_decidir_por_telegram(world):
    c, tg, _, _, space = world
    await link_chat(c, space, LUCIA_CHAT)
    aid, iid = await aprobacion_pendiente(c, space)
    from apoyo.domain.ports import WebActor

    await c.decider.decide(space, WebActor(session_for(c, space)), aid, "reject")
    await press(c, LUCIA_CHAT, f"ap:{aid}:a")
    assert tg.answers[-1]["text"] == "ya decidiste esto"
    assert [d["channel"] for d in decision_rows(c)] == ["web"]
    assert c.ledger.start_for_intent(iid) is None


async def test_la_aprobacion_decidida_por_telegram_responde_409_a_la_web(world):
    from apoyo.domain.ports import WebActor
    from apoyo.domain.types import ApprovalAlreadyDecided

    c, tg, _, _, space = world
    await link_chat(c, space, LUCIA_CHAT)
    aid, _ = await aprobacion_pendiente(c, space)
    await press(c, LUCIA_CHAT, f"ap:{aid}:r")
    with pytest.raises(ApprovalAlreadyDecided):
        await c.decider.decide(space, WebActor(session_for(c, space)), aid, "approve")


async def test_el_boton_de_otro_chat_no_decide_nada(world):
    c, tg, _, _, space = world
    await link_chat(c, space, LUCIA_CHAT)
    aid, iid = await aprobacion_pendiente(c, space)
    await press(c, STRANGER, f"ap:{aid}:a")
    assert tg.answers[-1]["text"] == "No puedo hacer eso desde este chat."
    assert decision_rows(c) == []


async def test_el_boton_de_la_duena_de_otro_espacio_no_decide_nada(world):
    c, tg, _, _, space = world
    otro = await new_space(c)
    await link_chat(c, space, LUCIA_CHAT)
    await link_chat(c, otro, 6001)
    aid, _ = await aprobacion_pendiente(c, space)
    await press(c, 6001, f"ap:{aid}:a")
    assert tg.answers[-1]["text"] == "No puedo hacer eso desde este chat." and decision_rows(c) == []


async def test_el_vinculo_de_un_familiar_no_decide_aprobaciones(world):
    c, tg, _, _, space = world
    tomas = beneficiary_ids(c, space)["Tomás"]
    await link_chat(c, space, TOMAS_CHAT, role="beneficiary", beneficiary_id=tomas)
    aid, _ = await aprobacion_pendiente(c, space)
    await press(c, TOMAS_CHAT, f"ap:{aid}:a")
    assert tg.answers[-1]["text"] == "No puedo hacer eso desde este chat." and decision_rows(c) == []


async def test_un_vinculo_de_duena_reemplazado_ya_no_decide(world):
    c, tg, _, _, space = world
    await link_chat(c, space, LUCIA_CHAT)
    aid, _ = await aprobacion_pendiente(c, space)
    await link_chat(c, space, 7777)
    await press(c, LUCIA_CHAT, f"ap:{aid}:a")
    assert tg.answers[-1]["text"] == "No puedo hacer eso desde este chat." and decision_rows(c) == []


async def test_la_decision_se_autentica_por_el_vinculo_no_por_el_chat_del_mensaje(world):
    c, tg, _, _, space = world
    await link_chat(c, space, LUCIA_CHAT)
    aid, _ = await aprobacion_pendiente(c, space)
    await press(c, LUCIA_CHAT, f"ap:{aid}:a", user_id=STRANGER)  # `from.id` distinto del usuario del vínculo
    assert decision_rows(c) == []


async def test_el_guardian_rechaza_un_actor_telegram_que_no_es_la_duena_vigente(world):
    c, _, _, _, space = world
    await link_chat(c, space, LUCIA_CHAT)
    tomas = beneficiary_ids(c, space)["Tomás"]
    await link_chat(c, space, TOMAS_CHAT, role="beneficiary", beneficiary_id=tomas)
    aid, _ = await aprobacion_pendiente(c, space)
    familiar_link = c.ledger.telegram.beneficiary_link(space, tomas)["id"]
    with pytest.raises(NotFound):
        await c.guardian.decide_approval(space, TelegramActor(familiar_link), aid, "approve")
    assert decision_rows(c) == []


@pytest.mark.parametrize("bad", ["ap:xx:a", "ap:" + "a" * 32 + ":z", "otra-cosa", "ap:" + "0" * 32 + ":a"])
async def test_callbacks_mal_formados_o_de_aprobaciones_inexistentes_no_hacen_nada(world, bad):
    c, tg, _, _, space = world
    await link_chat(c, space, LUCIA_CHAT)
    await press(c, LUCIA_CHAT, bad)
    assert tg.answers[-1]["text"] == "No puedo hacer eso desde este chat." and decision_rows(c) == []


async def test_sin_respuesta_en_plazo_no_se_envia_y_el_boton_tardio_lo_dice(world):
    c, tg, _, _, space = world
    await link_chat(c, space, LUCIA_CHAT)
    aid, iid = await aprobacion_pendiente(c, space)
    c.clock.advance(minutes=16)
    await press(c, LUCIA_CHAT, f"ap:{aid}:a")
    assert "pasó el plazo sin tu OK" in tg.answers[-1]["text"]
    [d] = decision_rows(c)
    assert (d["decision"], d["channel"]) == ("expired", "system")
    assert c.ledger.start_for_intent(iid) is None and c.ledger.status_of(iid, c.clock()) == "expired"


async def test_con_el_agente_en_pausa_el_boton_avisa_y_no_decide(world):
    c, tg, _, _, space = world
    await link_chat(c, space, LUCIA_CHAT)
    aid, _ = await aprobacion_pendiente(c, space)
    c.ledger.add_pause(space, True, None, c.clock())
    await press(c, LUCIA_CHAT, f"ap:{aid}:a")
    assert "pausa" in tg.answers[-1]["text"] and decision_rows(c) == []


# ------------------------------------------------------------------ robustez
async def test_cada_update_se_procesa_una_vez(world):
    c, tg, _, _, space = world
    upd = fk.message(4242, STRANGER, "hola")
    await c.telegram_updates.handle_update(upd)
    await c.telegram_updates.handle_update(upd)
    assert len(tg.texts_to(STRANGER)) == 1


async def test_grupos_bots_y_updates_raros_se_ignoran(world):
    c, tg, _, llm, space = world
    await link_chat(c, space, LUCIA_CHAT)
    n = len(tg.sent)
    await c.telegram_updates.handle_update(fk.message(next(UID), LUCIA_CHAT, "hola", chat_type="group"))
    await c.telegram_updates.handle_update(fk.message(next(UID), LUCIA_CHAT, "hola", is_bot=True))
    await c.telegram_updates.handle_update({"update_id": next(UID), "edited_message": {}})
    await c.telegram_updates.handle_update({"update_id": next(UID), "message": {"chat": {"id": 1, "type": "private"}}})
    await c.telegram_updates.handle_update({"message": {}})
    await c.telegram_updates.handle_update({"update_id": "no"})
    assert len(tg.sent) == n and llm.calls == []


async def test_handle_update_nunca_lanza_aunque_telegram_este_caido(world):
    c, tg, _, _, space = world
    tg.fail = {"send_message", "answer_callback", "delete_message"}
    await send(c, STRANGER, "hola")
    await link_chat(c, space, LUCIA_CHAT)  # el vínculo se crea aunque la confirmación no salga
    assert len(links(c)) == 1
    n = c.ledger._one("SELECT COUNT(*) AS n FROM notifications WHERE outcome='failed'")["n"]
    assert n == 1


async def test_con_telegram_apagado_no_hay_bot_y_los_puertos_son_nulos(settings, clock, prices):
    c, _ = build_container(settings, clock=clock, prices=prices)
    assert c.telegram_updates is None and c.telegram_runtime is None
    assert c.invites.telegram_status("x").mode == "off"
    assert c.telegram_health() == "off"
