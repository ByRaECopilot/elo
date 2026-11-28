"""F-12: avisos (cortes, aprobaciones, verificación), edición del mensaje al cerrarse y las vistas reales del bot."""

from __future__ import annotations

import logging

import pytest

from apoyo.domain import iso
from apoyo.domain.ports import WebActor
from apoyo.telegram import TelegramNotifier
from apoyo.telegram.views import (
    ApprovalNotice,
    CutNotice,
    VerificationOutcome,
    VerificationPrompt,
)

from . import telegram_fakes as fk
from .helpers import new_space
from .telegram_helpers import (
    LUCIA_CHAT,
    TOMAS_CHAT,
    aprobacion_pendiente,
    beneficiary_ids,
    link_chat,
    make_tg,
    press,
    session_for,
)

AID = "a" * 32


@pytest.fixture
async def world(settings, clock, prices):
    c, tg, verifier, llm = make_tg(settings, clock, prices)
    space = await new_space(c)
    views = fk.FakeViews()
    notifier = TelegramNotifier(c.ledger, tg, views, c.clock)
    return c, tg, space, views, notifier


def notifications(c, kind=None):
    sql = "SELECT * FROM notifications" + (" WHERE kind=?" if kind else "") + " ORDER BY rowid"
    return [dict(r) for r in c.ledger._all(sql, *([kind] if kind else []))]


# ------------------------------------------------------------------ corte registrado
async def test_corte_registrado_avisa_el_resumen_una_linea_por_movimiento_y_botones_por_aprobacion(world):
    c, tg, space, views, notifier = world
    await link_chat(c, space, LUCIA_CHAT)
    views.cut = CutNotice("Corte del vie 28-nov 18:00: repartí USD 2.000,00.",
                          ["Pagué S/ 1.800,00 de Alquiler.", "Preparé ARS 200.000,00 para Tomás."],
                          [ApprovalNotice(AID, "open", "Preparé ARS 200.000,00 para Tomás. Queda reservado.")])
    await notifier.cut_recorded(space, "cut-1")
    to_owner = [m for m in tg.sent if m["chat_id"] == LUCIA_CHAT][1:]  # el primero es la confirmación del vínculo
    assert to_owner[0]["text"] == ("Corte del vie 28-nov 18:00: repartí USD 2.000,00.\n"
                                   "• Pagué S/ 1.800,00 de Alquiler.\n• Preparé ARS 200.000,00 para Tomás.")
    assert to_owner[0]["buttons"] is None
    assert to_owner[1]["buttons"] == [("Aprobar", f"ap:{AID}:a"), ("No enviar", f"ap:{AID}:r")]
    assert all(len(data.encode()) <= 64 for _, data in to_owner[1]["buttons"])
    assert [(n["kind"], n["subject_id"], n["outcome"]) for n in notifications(c)][1:] == [
        ("cut_report", "cut-1", "sent"), ("approval_request", AID, "sent")]


async def test_corte_sin_chat_vinculado_o_sin_datos_no_envia_nada(world):
    c, tg, space, views, notifier = world
    views.cut = CutNotice("texto", [], [])
    await notifier.cut_recorded(space, "cut-1")  # sin vínculo
    await link_chat(c, space, LUCIA_CHAT)
    n = len(tg.sent)
    views.cut = None
    await notifier.cut_recorded(space, "cut-1")  # sin datos del corte
    assert len(tg.sent) == n


async def test_un_aviso_que_falla_queda_registrado_no_se_reintenta_y_no_lanza(world, caplog):
    c, tg, space, views, notifier = world
    await link_chat(c, space, LUCIA_CHAT)
    views.cut = CutNotice("texto", [], [ApprovalNotice(AID, "open", "t")])
    tg.fail = {"send_message"}
    caplog.set_level(logging.WARNING)
    await notifier.cut_recorded(space, "cut-1")
    failed = [n for n in notifications(c) if n["outcome"] == "failed"]
    assert [(n["kind"], n["error_type"], n["telegram_message_id"]) for n in failed] == [
        ("cut_report", "RuntimeError", None), ("approval_request", "RuntimeError", None)]
    assert tg.calls.count("send_message") == 2 + 1  # los dos avisos (1 intento cada uno) y la confirmación del vínculo
    assert "telegram_send_failed" in caplog.text


async def test_el_notificador_nunca_lanza_aunque_las_vistas_fallen(world):
    c, tg, space, views, notifier = world
    await link_chat(c, space, LUCIA_CHAT)

    async def boom(*a):
        raise RuntimeError("vistas rotas")

    views.cut_notice = boom
    views.approval_notice = boom
    await notifier.cut_recorded(space, "c")
    await notifier.approval_closed(space, AID)
    await notifier.verification_changed(space, "d")
    await notifier.verification_requested(space, "d")


# ------------------------------------------------------------------ aprobación cerrada
async def _abierta(c, notifier, views, space, owner_chat=LUCIA_CHAT):
    await link_chat(c, space, owner_chat)
    views.cut = CutNotice("c", [], [ApprovalNotice(AID, "open", "t")])
    await notifier.cut_recorded(space, "cut-1")
    return [m for m in notifications(c, "approval_request")][0]["telegram_message_id"]


async def test_aprobacion_cerrada_edita_el_mensaje_una_sola_vez(world):
    c, tg, space, views, notifier = world
    message_id = await _abierta(c, notifier, views, space)
    views.approvals[AID] = ApprovalNotice(AID, "open", "t")
    await notifier.approval_closed(space, AID)
    assert tg.edits == []  # sigue abierta: nada que editar
    views.approvals[AID] = ApprovalNotice(AID, "rejected", "No envié ARS 200.000,00 a Tomás: lo rechazaste.")
    await notifier.approval_closed(space, AID)
    await notifier.approval_closed(space, AID)
    assert tg.edits == [{"chat_id": LUCIA_CHAT, "message_id": message_id,
                         "text": "No envié ARS 200.000,00 a Tomás: lo rechazaste."}]
    assert [n["kind"] for n in notifications(c)][-1] == "approval_closed"


async def test_aprobacion_que_nunca_se_aviso_no_edita_nada(world):
    c, tg, space, views, notifier = world
    await link_chat(c, space, LUCIA_CHAT)
    views.approvals[AID] = ApprovalNotice(AID, "expired", "x")
    await notifier.approval_closed(space, AID)
    assert tg.edits == []


async def test_un_edit_que_falla_se_registra_y_se_puede_volver_a_intentar_al_cerrar_de_nuevo(world):
    c, tg, space, views, notifier = world
    await _abierta(c, notifier, views, space)
    views.approvals[AID] = ApprovalNotice(AID, "expired", "x")
    tg.fail = {"edit_message"}
    await notifier.approval_closed(space, AID)
    assert notifications(c, "approval_closed")[0]["outcome"] == "failed"
    tg.fail = set()
    await notifier.approval_closed(space, AID)
    assert len(tg.edits) == 1


async def test_decidida_en_la_web_edita_el_mensaje_de_telegram(world):
    c, tg, space, _, _ = world
    await link_chat(c, space, LUCIA_CHAT)
    aid, _ = await aprobacion_pendiente(c, space)
    owner = c.ledger.telegram.owner_link(space)
    message_id = await c.notifier._out.send(space, owner, "approval_request", aid, "Preparé...", [("Aprobar", "x")])
    await c.decider.decide(space, WebActor(session_for(c, space)), aid, "reject")
    [edit] = tg.edits
    assert edit["message_id"] == message_id and edit["text"].startswith("No envié ARS 200.000,00 a Tomás")


async def test_decidida_por_telegram_edita_el_mensaje_una_sola_vez(world):
    c, tg, space, _, _ = world
    await link_chat(c, space, LUCIA_CHAT)
    aid, _ = await aprobacion_pendiente(c, space)
    await c.notifier._out.send(space, c.ledger.telegram.owner_link(space), "approval_request", aid, "Preparé...",
                               [("Aprobar", "x")])
    await press(c, LUCIA_CHAT, f"ap:{aid}:r")
    assert len(tg.edits) == 1 and tg.edits[0]["text"].startswith("No envié")


async def test_vencida_sin_respuesta_el_barrido_cierra_y_edita_el_mensaje(world):
    c, tg, space, _, _ = world
    await link_chat(c, space, LUCIA_CHAT)
    aid, iid = await aprobacion_pendiente(c, space)
    await c.notifier._out.send(space, c.ledger.telegram.owner_link(space), "approval_request", aid, "Preparé...", [])
    c.clock.advance(minutes=16)
    assert await c.guardian.sweep_expired(space) == 1
    assert await c.guardian.sweep_expired(space) == 0
    [edit] = tg.edits
    assert "pasó el plazo de 15 min" in edit["text"]
    assert c.ledger.start_for_intent(iid) is None
    row = c.ledger._one("SELECT * FROM approval_decisions")
    assert (row["decision"], row["channel"], row["telegram_link_id"]) == ("expired", "system", None)


# ------------------------------------------------------------------ verificación
PROMPT = VerificationPrompt("b1", "Tomás", "Lucía", "Tomás · cuenta nueva", "****8899", 3)


async def test_destino_nuevo_con_chat_vinculado_el_bot_le_pregunta_la_palabra_al_familiar(world):
    c, tg, space, views, notifier = world
    ids = beneficiary_ids(c, space)
    await link_chat(c, space, TOMAS_CHAT, role="beneficiary", beneficiary_id=ids["Tomás"])
    views.prompt = VerificationPrompt(ids["Tomás"], "Tomás", "Lucía", "Tomás · cuenta nueva", "****8899", 3)
    await notifier.verification_requested(space, "dest-1")
    assert tg.last_to(TOMAS_CHAT)["text"] == ("Hola, Tomás. Lucía registró una cuenta para enviarte apoyo: "
                                              "Tomás · cuenta nueva ****8899. Escribe la palabra secreta que "
                                              "acordaron por llamada.")
    assert notifications(c, "verification_prompt")[0]["subject_id"] == "dest-1"


async def test_destino_nuevo_sin_chat_del_familiar_no_envia_nada(world):
    c, tg, space, views, notifier = world
    views.prompt = VerificationPrompt(beneficiary_ids(c, space)["Tomás"], "Tomás", "Lucía", "x", "y", 3)
    await notifier.verification_requested(space, "dest-1")
    assert tg.sent == []


async def test_confirmada_o_retenida_avisa_a_la_duena_con_las_frases_del_contrato(world):
    c, tg, space, views, notifier = world
    await link_chat(c, space, LUCIA_CHAT)
    views.outcome = VerificationOutcome("verified", "Tomás", "Tomás · cuenta nueva")
    await notifier.verification_changed(space, "d")
    assert tg.last_to(LUCIA_CHAT)["text"] == "Tomás confirmó la cuenta Tomás · cuenta nueva. Ya puede recibir tu apoyo."
    views.outcome = VerificationOutcome("held", "Tomás", "Tomás · cuenta nueva")
    await notifier.verification_changed(space, "d")
    assert tg.last_to(LUCIA_CHAT)["text"] == (
        "Retuve la cuenta Tomás · cuenta nueva de Tomás: 3 intentos fallidos de la palabra secreta en 24 h. No le "
        "enviaré nada ahí. Llama a Tomás y define una palabra nueva en tu panel.")


# ------------------------------------------------------------------ vistas reales (AppViews) sobre el registro
async def test_vista_del_pedido_de_palabra_lee_cuenta_enmascarada_e_intentos_restantes(world):
    c, tg, space, _, _ = world
    from apoyo.views import AppViews

    views = AppViews()
    views.bind(c)
    ids = beneficiary_ids(c, space)
    dest = c.ledger._one("SELECT id FROM destinations WHERE beneficiary_id=?", ids["Tomás"])
    session = session_for(c, space)
    now = c.clock()
    c.ledger.conn.execute(
        "INSERT INTO destination_secrets(id,space_id,destination_id,kdf,kdf_params,salt_hex,hash_hex,shared_by_call,"
        "set_session_id,created_at) VALUES('s1',?,?,'scrypt','{}','00','00',1,?,?)", (space, dest["id"], session, iso(now)))
    for i, matched in enumerate((0, 0)):
        c.ledger.conn.execute(
            "INSERT INTO verification_attempts(id,space_id,destination_id,secret_id,channel,telegram_link_id,matched,"
            "attempted_at) VALUES(?,?,?,'s1','demo',NULL,?,?)", (f"v{i}", space, dest["id"], matched, iso(now)))
    prompt = views.verification_prompt(space, dest["id"])
    assert (prompt.beneficiary_name, prompt.owner_name, prompt.attempts_left) == ("Tomás", "Lucía", 1)
    assert prompt.label == "Tomás · Rosario" and prompt.masked_address.endswith("4321")
    c.ledger.conn.execute(
        "INSERT INTO destination_status_events(id,space_id,destination_id,status,reason,secret_id,created_at) "
        "VALUES('e1',?,?,'held','too_many_attempts','s1',?)", (space, dest["id"], iso(now)))
    outcome = views.verification_outcome(space, dest["id"])
    assert (outcome.status, outcome.beneficiary_name) == ("held", "Tomás")
    assert views.verification_prompt("otro-espacio", dest["id"]) is None


async def test_vista_de_la_aprobacion_distingue_abierta_y_cerrada(world):
    c, tg, space, _, _ = world
    from apoyo.views import AppViews

    views = AppViews()
    views.bind(c)
    aid, _ = await aprobacion_pendiente(c, space)
    opened = await views.approval_notice(space, aid)
    assert opened.state == "open" and opened.text.startswith("Preparé ARS 200.000,00")
    await c.decider.decide(space, WebActor(session_for(c, space)), aid, "reject")
    closed = await views.approval_notice(space, aid)
    assert closed.state == "rejected" and closed.text.startswith("No envié")
    assert await views.approval_notice("otro-espacio", aid) is None


# ------------------------------------------------------------------ pentest 2026-11-28 · B-4 (texto libre con la voz del bot)
@pytest.mark.parametrize("label", [
    "Gana premio https://evil.example/cobra", "escríbeme a t.me/estafa ya", "llama +51 987 654 321 ahora",
    "visita www.evil.com", "contacta @estafador_bot", "evil.com/login"])
async def test_el_aviso_al_familiar_no_lleva_enlaces_usuarios_ni_telefonos_del_label(world, label):
    c, tg, space, views, notifier = world
    ids = beneficiary_ids(c, space)
    await link_chat(c, space, TOMAS_CHAT, role="beneficiary", beneficiary_id=ids["Tomás"])
    views.prompt = VerificationPrompt(ids["Tomás"], "Tomás", "Lucía", label, "****8899", 3)
    await notifier.verification_requested(space, "dest-1")
    text = tg.last_to(TOMAS_CHAT)["text"]
    for forbidden in ("http", "t.me", "www", "evil", "@", "+51", "987", "login"):
        assert forbidden not in text.split(": ", 1)[1].split(". Escribe")[0]
    assert text.startswith("Hola, Tomás. Lucía registró una cuenta para enviarte apoyo: ")


async def test_el_label_del_aviso_se_acota_y_nunca_queda_vacio(world):
    from apoyo.telegram import texts

    assert len(texts.verification_request("Lucía", "Tomás", "palabra " * 30, "****1")) < 200
    assert "una cuenta ****1" in texts.verification_request("Lucía", "Tomás", "https://evil.example", "****1")
    assert "Hola, quien recibe." in texts.verification_request("Lucía", "http://evil.example", "x", "****1")
