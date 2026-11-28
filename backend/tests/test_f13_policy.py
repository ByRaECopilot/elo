"""F-13 · la política frena el apoyo a una cuenta sin confirmar, retenida o reemplazada (functional.md §5, reglas 5-7).

Parte pura (sondas por regla) y parte de registro (corte real: nada sale a una cuenta pendiente; reemplazar mientras
espera el OK bloquea al aprobar).
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from apoyo.domain import types as t
from apoyo.domain import iso
from apoyo.domain.ports import WebActor
from apoyo.domain.types import DestinationView
from apoyo.explain import rule_text

from .f13_helpers import WORD, build_env
from .helpers import lucia_rules
from .test_money_planner_policy import ev, intent


def dest(verification="verified", replaced=False, kind="bank_account"):
    return DestinationView("d1", "s1", kind, "user_registered", verification, replaced)


# ---------------------------------------------------------------- reglas puras
@pytest.mark.parametrize("verification,code", [("pending_verification", t.DESTINATION_NOT_VERIFIED),
                                               ("held", t.DESTINATION_HELD)])
def test_apoyo_a_cuenta_sin_confirmar_o_retenida_se_bloquea(verification, code):
    v = ev(intent(destination=dest(verification)))
    assert (v.outcome, v.primary_code) == ("blocked", code)


def test_apoyo_a_cuenta_confirmada_sigue_su_curso():
    assert ev(intent(destination=dest("verified"))).outcome == "auto"


def test_destino_reemplazado_se_bloquea_aunque_fuera_pago_propio():
    own = intent(kind="own_payment", obligation_key="rent", pay_currency="PEN", fx_rate="3.75", amount_minor=48_000,
                 destination=dest("not_required", replaced=True, kind="biller"))
    v = ev(own)
    assert (v.outcome, v.primary_code) == ("blocked", t.DESTINATION_REPLACED)


def test_la_verificacion_solo_frena_apoyo_no_pagos_propios_ni_ahorro():
    own = intent(kind="own_payment", obligation_key="rent", pay_currency="PEN", fx_rate="3.75", amount_minor=48_000,
                 destination=dest("pending_verification", kind="biller"))
    assert ev(own).outcome == "auto"


def test_reemplazada_y_pendiente_guarda_ambos_codigos_en_orden_de_la_tabla():
    v = ev(intent(destination=dest("pending_verification", replaced=True)))
    assert v.codes[:2] == (t.DESTINATION_REPLACED, t.DESTINATION_NOT_VERIFIED)
    assert v.primary_code == t.DESTINATION_REPLACED


def test_una_aprobacion_no_levanta_el_bloqueo_de_verificacion():
    from datetime import timedelta

    from apoyo.domain.types import ApprovalView
    from .test_money_planner_policy import NOW
    approval = ApprovalView("approved", NOW + timedelta(minutes=5), NOW)
    big = intent(amount_minor=10_001, destination=dest("held"))
    assert ev(big, approval=approval, stage="pre_execution").outcome == "blocked"
    big = intent(amount_minor=10_001, destination=dest("verified", replaced=True))
    assert ev(big, approval=approval, stage="pre_execution").primary_code == t.DESTINATION_REPLACED


def test_los_tres_codigos_tienen_texto_en_lenguaje_simple():
    rules = lucia_rules()
    assert rule_text(t.DESTINATION_REPLACED, rules) == (
        "Cambiaste esa cuenta después de preparar el envío; no envío a la anterior.")
    assert rule_text(t.DESTINATION_NOT_VERIFIED, rules) == (
        "Esa cuenta todavía no confirmó la palabra secreta: no envío nada ahí.")
    assert rule_text(t.DESTINATION_HELD, rules) == "Retuve esa cuenta: hubo 3 intentos fallidos de la palabra secreta."


# ---------------------------------------------------------------- contra el registro
@pytest.fixture
async def env(settings, clock, prices):
    return await build_env(settings, clock, prices)


async def sign_support_destination(env, beneficiary_id, new_dest_id):
    """Un plan firmado que apunta el apoyo de ese familiar a otra cuenta (el mandato acepta cuentas pendientes)."""
    from apoyo.domain import MandateRules
    r = MandateRules.from_json(env.L.latest_mandate(env.sid)["rules_json"]).model_dump()
    for sup in r["support"]:
        if sup["beneficiary_id"] == beneficiary_id:
            sup["destination_id"] = new_dest_id
    env.L.add_mandate(space_id=env.sid, rules=MandateRules.model_validate(r), source="form",
                      session_id=env.session_id, now=env.c.clock())


_seq = 0


async def support_intent(env, destination_id, beneficiary_id, purpose="cuota de la facultad"):
    """Un apoyo de Tomás (ARS 200.000 = USD 114,29) como lo dejaría un corte: corte planificado, plan e intención.
    Se crea a mano porque aquí se prueba la política y el guardián, no el motor de cortes."""
    global _seq
    _seq += 1
    c, L = env.c, env.L
    await c.controls.inject_income(env.sid, 200_000, "USD", f"inc-{_seq}")
    now = c.clock()
    mandate = L.latest_mandate(env.sid)
    cut = L.insert_cut_run(space_id=env.sid, scheduled_for=now + timedelta(seconds=_seq), trigger="schedule",
                           demo_request_id=None, mandate_version_id=mandate["id"], outcome="planned",
                           base_minor=200_000, business_month="2026-11", error_code=None, started_at=now,
                           recorded_at=now)
    plan = L.insert_plan(space_id=env.sid, cut_run_id=cut, mandate_version_id=mandate["id"], base_minor=200_000,
                         buffer_reserved=30_000, options=[], chosen_key="as_mandated", chosen_by="single_option",
                         reason_code="AS_MANDATED", trim_reason=None, llm_outcome=None, llm_error_type=None, now=now)
    iid = L.insert_intent(space_id=env.sid, plan_id=plan, mandate_version_id=mandate["id"], kind="support_transfer",
                          beneficiary_id=beneficiary_id, destination_id=destination_id, amount_minor=11_429,
                          currency="USD", pay_amount_minor=20_000_000, pay_currency="ARS", fx_rate="1750",
                          fx_source="belo_public_api", purpose=purpose, business_month="2026-11",
                          idempotency_key=f"{plan}:support:{beneficiary_id}", created_at=iso(now))
    await c.guardian.evaluate_initial(iid)
    return iid


def verdict_of(env, iid):
    return env.L.status_of(iid, env.c.clock()), env.L.latest_verdict(iid)["primary_code"]


async def test_apoyo_a_la_cuenta_pendiente_no_sale(env):
    new = (await env.register()).destination_id
    iid = await support_intent(env, new, env.tomas)
    assert verdict_of(env, iid) == ("blocked", "DESTINATION_NOT_VERIFIED")
    assert env.L.start_for_intent(iid) is None              # ni siquiera se inició una ejecución
    await env.c.guardian.execute_intent(iid)                # y forzar la ejecución tampoco la envía
    assert env.L.start_for_intent(iid) is None


async def test_confirmada_la_cuenta_el_apoyo_sigue_a_la_aprobacion(env):
    new = (await env.register()).destination_id
    blocked = await support_intent(env, new, env.tomas)
    assert await env.svc.attempt(env.sid, new, WORD, channel="demo", telegram_link_id=None) == "verified"
    again = await support_intent(env, new, env.tomas)
    assert env.L.status_of(again, env.c.clock()) == "pending_approval"      # pasa la verificación; falta el OK de Lucía
    assert env.L.status_of(blocked, env.c.clock()) == "blocked"             # lo ya bloqueado no se reevalúa solo


async def test_tres_fallos_retienen_y_el_apoyo_sigue_frenado(env):
    new = (await env.register()).destination_id
    for i in range(3):
        await env.svc.attempt(env.sid, new, f"mal{i}", channel="demo", telegram_link_id=None)
    iid = await support_intent(env, new, env.tomas)
    assert verdict_of(env, iid) == ("blocked", "DESTINATION_HELD")


async def test_la_cuenta_verificada_de_la_semilla_deja_pasar_el_apoyo(env):
    iid = await support_intent(env, env.seeded_destination(env.tomas), env.tomas)
    assert env.L.status_of(iid, env.c.clock()) == "pending_approval"


async def test_reemplazar_la_cuenta_mientras_espera_el_ok_bloquea_al_aprobar(env):
    old = env.seeded_destination(env.tomas)
    iid = await support_intent(env, old, env.tomas)
    assert env.L.status_of(iid, env.c.clock()) == "pending_approval"
    await env.register(replaces=old, address="0170000000000055556666", label="Tomás · cuenta nueva")
    approval = env.L.approval_for_intent(iid)
    await env.c.guardian.decide_approval(env.sid, WebActor(env.session_id), approval["id"], "approve")
    assert verdict_of(env, iid) == ("blocked", "DESTINATION_REPLACED")
    assert env.L.latest_verdict(iid)["stage"] == "pre_execution"
    assert env.L.start_for_intent(iid) is None


async def test_un_estado_retenido_escrito_mientras_espera_el_ok_se_relee_al_aprobar(env):
    """La relectura previa a ejecutar mira el registro, no lo que valía al proponer el envío."""
    new = (await env.register()).destination_id
    await env.svc.attempt(env.sid, new, WORD, channel="demo", telegram_link_id=None)          # confirmada
    iid = await support_intent(env, new, env.tomas)
    assert env.L.status_of(iid, env.c.clock()) == "pending_approval"
    secret = env.svc.repo.latest_secret(new)
    env.svc.repo.insert_status(env.sid, new, "held", "too_many_attempts", secret["id"], env.c.clock())
    approval = env.L.approval_for_intent(iid)
    await env.c.guardian.decide_approval(env.sid, WebActor(env.session_id), approval["id"], "approve")
    assert verdict_of(env, iid) == ("blocked", "DESTINATION_HELD")
    assert env.L.start_for_intent(iid) is None
