"""Dinero, planificador y política: funciones puras, con sondas para cada código y regla."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from apoyo.domain import Money, debit_for_pay, format_amount, pay_for_debit
from apoyo.domain import types as t
from apoyo.domain.types import (
    ApprovalView,
    DestinationView,
    FxRate,
    IntentView,
    PlannerState,
    PolicyState,
)
from apoyo.planner import build_menu
from apoyo.policy import evaluate

from .helpers import lucia_rules

NOW = datetime(2026, 11, 28, 14, 0, tzinfo=UTC)
ARS = FxRate(Decimal("1750"), "belo_public_api")
PEN = FxRate(Decimal("3.75"), "simulated_fixed")
FX = {"ARS": ARS, "PEN": PEN}


# ---------------------------------------------------------------- dinero
def test_formato_es_ar_siempre_con_simbolo_y_centavos():
    assert format_amount(180_000, "PEN") == "S/ 1.800,00"
    assert format_amount(9_000_000, "ARS") == "ARS 90.000,00"
    assert format_amount(48_000, "USD") == "USD 480,00"
    assert format_amount(304_280_000, "USDT") == "USD 304,28"
    assert format_amount(5, "USD") == "USD 0,05"
    assert format_amount(120_000_005, "USD") == "USD 1.200.000,05"


def test_redondeo_debito_hacia_arriba_y_pago_hacia_abajo():
    assert debit_for_pay(9_000_000, "ARS", Decimal("1750")) == 5143      # 51,428… -> 51,43 (arriba)
    assert debit_for_pay(20_000_000, "ARS", Decimal("1750")) == 11429    # 114,285… -> 114,29
    assert debit_for_pay(180_000, "PEN", Decimal("3.75")) == 48_000
    assert pay_for_debit(10_000, "ARS", Decimal("1750")) == 17_500_000
    assert pay_for_debit(30_428, "USDT", Decimal("1")) == 304_280_000
    # cotización real con 16 decimales: Decimal desde string, sin float
    assert debit_for_pay(20_000_000, "ARS", Decimal("1728.9999999999999998")) == 11568


# ---------------------------------------------------------------- planificador
def menu(state=None, income=200_000, rules=None, fx=FX, due="all"):
    """`due` = los pagos propios que tocan en el corte; por defecto, los dos de noviembre."""
    rules = rules or lucia_rules()
    st = state or PlannerState(income_month=income, buffer_current=0)
    due_obligations = [(ob, "2026-11") for ob in rules.obligations] if due == "all" else due
    return build_menu(rules, Money(income, "USD"), st, fx, due_obligations)


def test_planificador_cifras_de_lucia():
    m = menu()
    assert [o.option_key for o in m.options] == ["as_mandated"]
    moves = {mv.move_key: mv for mv in m.options[0].moves}
    assert [mv.move_key for mv in m.options[0].moves][:2] == ["ob:rent:2026-11", "ob:phone_internet:2026-11"]
    assert moves["ob:rent:2026-11"].obligation_month == "2026-11"
    assert [mv.debit.amount_minor for mv in m.options[0].moves] == [48_000, 4_000, 5_143, 11_429, 30_428]
    assert moves["sav:Viaje a Rosario"].pay == Money(304_280_000, "USDT")
    assert m.buffer_reserved == 30_000


def test_el_ahorro_no_cuenta_lo_pendiente_pero_si_lo_reservado():
    # sobrante = 2000 - 520 - 165,72 - 300 = 1014,28 ; 30 % hacia abajo = 304,28
    savings = next(mv for mv in menu().options[0].moves if mv.kind == "savings_conversion")
    assert savings.debit.amount_minor == 30_428


def test_ahorro_primero_aparta_antes_del_apoyo():
    rules = lucia_rules(priority_order=["savings", "obligations", "support", "buffer"])
    moves = menu(rules=rules).options[0].moves
    assert moves[0].kind == "savings_conversion" and moves[0].debit.amount_minor == 60_000   # 30 % de 2000


def test_faltante_ofrece_tres_opciones_y_la_segura_es_el_recorte_proporcional():
    m = menu(income=60_000, state=PlannerState(income_month=60_000))   # no alcanza para propios + apoyo
    assert [o.option_key for o in m.options] == ["support_prorata", "support_by_priority", "support_hold"]
    safe = [o.option_key for o in m.options if o.is_safe_default]
    assert safe == ["support_prorata"]
    assert {o.trim_reason for o in m.options} == {"not_enough"}
    hold = m.options[2]
    assert not [mv for mv in hold.moves if mv.kind == "support_transfer"]
    for o in m.options:      # los pagos propios se cubren íntegros en todas las opciones
        own = [mv.debit.amount_minor for mv in o.moves if mv.kind == "own_payment"]
        assert own == [48_000, 4_000]
        assert o.shortfall.amount_minor > 0
        support = sum(mv.debit.amount_minor for mv in o.moves if mv.kind == "support_transfer")
        assert support <= 60_000 - 52_000    # nunca toca lo reservado a pagos propios (H2)

def test_requerido_sin_recorte_es_el_debito_y_la_reserva_objetivo():
    m = menu()
    for mv in m.options[0].moves:
        assert mv.required == mv.debit
    assert m.buffer_required == 30_000 == m.buffer_reserved


def test_requerido_con_recorte_conserva_lo_que_pedia_el_plan_y_el_debito_baja():
    m = menu(income=60_000, state=PlannerState(income_month=60_000))
    prorata = m.options[0]
    own = [mv for mv in prorata.moves if mv.kind == "own_payment"]
    assert all(mv.required == mv.debit for mv in own)               # los pagos propios no se recortan
    support = [mv for mv in prorata.moves if mv.kind == "support_transfer"]
    assert support and all(mv.debit.amount_minor < mv.required.amount_minor for mv in support)
    assert sum(mv.required.amount_minor for mv in support) == prorata.support_wanted.amount_minor
    assert m.buffer_required == 30_000 and m.buffer_reserved < m.buffer_required   # la reserva tampoco alcanza


def test_tope_recorta_el_apoyo():
    rules = lucia_rules(support_cap_income_bps=500)    # 5 % de 2000 = USD 100 < 165,72
    m = menu(rules=rules)
    assert len(m.options) == 3
    assert {o.trim_reason for o in m.options} == {"support_cap"}
    prorata = sum(mv.debit.amount_minor for mv in m.options[0].moves if mv.kind == "support_transfer")
    assert 0 < prorata <= 10_000
    by_prio = [mv for mv in m.options[1].moves if mv.kind == "support_transfer"]
    assert by_prio[0].move_key.startswith("sup:b-graciela") and by_prio[0].debit.amount_minor == 5143


def test_lo_ya_cubierto_no_se_vuelve_a_planificar():
    st = PlannerState(support_committed_by_beneficiary={"b-graciela": 5143, "b-tomas": 11429},
                      third_party_committed_month=16572, income_month=400_000, buffer_current=30_000)
    moves = menu(income=200_000, state=st, due=[]).options[0].moves
    assert [mv.kind for mv in moves] == ["savings_conversion"]
    assert moves[0].debit.amount_minor == 60_000


def test_sin_cotizacion_el_debito_queda_en_cero_y_la_politica_lo_frena():
    moves = menu(fx={"PEN": PEN, "ARS": None}).options[0].moves
    sup = [m for m in moves if m.kind == "support_transfer"]
    assert sup and all(m.fx is None and m.debit.amount_minor == 0 for m in sup)


def test_sin_cotizacion_el_recorte_conserva_el_movimiento_con_debito_cero():
    m = menu(income=60_000, state=PlannerState(income_month=60_000), fx={"PEN": PEN, "ARS": None})
    for option in m.options:
        sup = [mv for mv in option.moves if mv.kind == "support_transfer"]
        assert len(sup) == 2 and all(mv.fx is None and mv.debit.amount_minor == 0 for mv in sup), option.option_key


def test_pagos_propios_de_dos_meses_en_el_mismo_corte():
    rules = lucia_rules()
    due = [(rules.obligations[0], "2026-11"), (rules.obligations[0], "2026-12")]
    keys = [mv.move_key for mv in menu(rules=rules, due=due).options[0].moves[:2]]
    assert keys == ["ob:rent:2026-11", "ob:rent:2026-12"]


# ---------------------------------------------------------------- política
RULES = lucia_rules()
DEST = DestinationView("d1", "s1", "bank_account", "user_registered", "verified")


def intent(**over) -> IntentView:
    base = dict(id="i1", space_id="s1", kind="support_transfer", obligation_key=None,
                destination=DEST, amount_minor=5_143, currency="USD", pay_amount_minor=9_000_000, pay_currency="ARS",
                fx_rate="1750", fx_source="belo_public_api")
    return IntentView(**{**base, **over})


def state(**over) -> PolicyState:
    base = dict(kill_switch=False, paused=False, balance=200_000, reserved=0, committed_third_party=0,
                income_month=200_000, pending_obligations=0, covered_obligations=frozenset())
    return PolicyState(**{**base, **over})


def ev(i=None, s=None, approval=None, stage="initial", rules=RULES):
    return evaluate(i or intent(), s or state(), rules, approval, stage, NOW)


def test_dentro_del_mandato():
    v = ev()
    assert (v.outcome, v.primary_code, v.codes) == ("auto", "WITHIN_MANDATE", ("WITHIN_MANDATE",))


@pytest.mark.parametrize("label,i,s,code,outcome", [
    ("kill", None, dict(kill_switch=True), t.KILL, "blocked"),
    ("pausa", None, dict(paused=True), t.PAUSED, "blocked"),
    ("monto cero", dict(amount_minor=0), None, t.INVALID_AMOUNT, "blocked"),
    ("monto negativo", dict(amount_minor=-5), None, t.INVALID_AMOUNT, "blocked"),
    ("pago cero", dict(pay_amount_minor=0), None, t.INVALID_AMOUNT, "blocked"),
    ("moneda", dict(currency="ARS"), None, t.INVALID_AMOUNT, "blocked"),
    ("sin destino", dict(destination=None), None, t.UNREGISTERED_DESTINATION, "blocked"),
    ("destino de otro espacio", dict(destination=DestinationView("d9", "otro", "bank_account", "user_registered")),
     None, t.UNREGISTERED_DESTINATION, "blocked"),
    ("destino reemplazado", dict(destination=DestinationView("d1", "s1", "bank_account", "user_registered",
                                                              "verified", replaced=True)),
     None, t.DESTINATION_REPLACED, "blocked"),
    ("cuenta pendiente de confirmar", dict(destination=DestinationView("d1", "s1", "bank_account", "user_registered",
                                                                       "pending_verification")),
     None, t.DESTINATION_NOT_VERIFIED, "blocked"),
    ("cuenta retenida", dict(destination=DestinationView("d1", "s1", "bank_account", "user_registered", "held")),
     None, t.DESTINATION_HELD, "blocked"),
    ("ya cubierto", dict(kind="own_payment", obligation_key="rent", obligation_month="2026-11", pay_currency="PEN",
                         fx_rate="3.75"),
     dict(covered_obligations=frozenset({("rent", "2026-11")})), t.OBLIGATION_ALREADY_COVERED, "blocked"),
    ("tope por movimiento", dict(amount_minor=25_001), None, t.OVER_PER_MOVE_CAP, "blocked"),
    ("tope mensual", None, dict(committed_third_party=29_000), t.OVER_MONTHLY_SUPPORT_CAP, "blocked"),
    ("saldo desconocido", None, dict(balance=None), t.BALANCE_UNKNOWN, "blocked"),
    ("saldo insuficiente propio", dict(kind="own_payment", obligation_key="rent", pay_currency="PEN", fx_rate="3.75",
                                       amount_minor=48_000), dict(balance=40_000), t.INSUFFICIENT_BALANCE, "blocked"),
    ("no alcanza tras obligaciones", None, dict(balance=10_000, pending_obligations=6_000),
     t.INSUFFICIENT_AFTER_OBLIGATIONS, "blocked"),
    ("sin cotización", dict(fx_rate=None, fx_source=None, amount_minor=0), None, t.FX_QUOTE_UNAVAILABLE, "blocked"),
    ("sobre umbral", dict(amount_minor=10_001), None, t.NEEDS_APPROVAL_ABOVE_THRESHOLD, "needs_approval"),
])
def test_cada_codigo_de_politica_tiene_su_sonda(label, i, s, code, outcome):
    v = ev(intent(**i) if i else None, state(**s) if s else None)
    assert code in v.codes, label
    assert v.outcome == outcome, label


def test_umbral_es_estrictamente_mayor():
    assert ev(intent(amount_minor=10_000)).outcome == "auto"
    assert ev(intent(amount_minor=10_001)).outcome == "needs_approval"


def test_sin_cotizacion_no_se_confunde_con_monto_invalido():
    v = ev(intent(fx_rate=None, fx_source=None, amount_minor=0))
    assert v.codes == (t.FX_QUOTE_UNAVAILABLE,)


def test_pagos_propios_y_ahorro_no_pasan_por_umbral_ni_topes_de_terceros():
    own = intent(kind="own_payment", obligation_key="rent", pay_currency="PEN", fx_rate="3.75", amount_minor=48_000)
    assert ev(own).outcome == "auto"
    sav = intent(kind="savings_conversion", amount_minor=30_428, pay_currency="USDT", fx_rate="1")
    assert ev(sav).outcome == "auto"


def test_el_peor_resultado_gana_y_se_guardan_todos_los_codigos_en_orden():
    v = ev(intent(amount_minor=26_000, destination=DestinationView("d2", "s1", "phone", "user_registered",
                                                                    "pending_verification", replaced=True)),
           state(paused=True))
    assert v.outcome == "blocked" and v.primary_code == t.PAUSED
    assert v.codes[:4] == (t.PAUSED, t.DESTINATION_REPLACED, t.DESTINATION_NOT_VERIFIED, t.OVER_PER_MOVE_CAP)
    assert t.NEEDS_APPROVAL_ABOVE_THRESHOLD in v.codes


def test_la_verificacion_solo_frena_el_apoyo_no_los_pagos_propios():
    own = intent(kind="own_payment", obligation_key="rent", obligation_month="2026-11", pay_currency="PEN",
                 fx_rate="3.75", amount_minor=48_000,
                 destination=DestinationView("d3", "s1", "biller", "user_registered", "not_required"))
    assert ev(own).outcome == "auto"
    assert ev(intent(destination=DestinationView("d1", "s1", "bank_account", "user_registered", "verified"))).outcome == "auto"


def test_la_aprobacion_satisface_solo_needs_approval_no_los_bloqueos():
    exp = NOW + timedelta(minutes=15)
    ok = ApprovalView("approved", exp, NOW + timedelta(minutes=1))
    over = intent(amount_minor=11_429)
    assert ev(over, stage="initial", approval=ok).outcome == "needs_approval"     # solo vale antes de ejecutar
    assert ev(over, stage="pre_execution", approval=ok).outcome == "auto"
    assert ev(over, stage="pre_execution", approval=None).outcome == "needs_approval"
    assert ev(over, stage="pre_execution", approval=ApprovalView("rejected", exp, NOW)).outcome == "needs_approval"
    late = ApprovalView("approved", exp, exp + timedelta(seconds=1))               # caducada = rechazada
    assert ev(over, stage="pre_execution", approval=late).outcome == "needs_approval"
    blocked = ev(over, state(paused=True), stage="pre_execution", approval=ok)
    assert blocked.outcome == "blocked" and blocked.primary_code == t.PAUSED


def test_politica_es_pura_mismo_insumo_mismo_resultado():
    i, s = intent(amount_minor=11_429), state(committed_third_party=1)
    assert evaluate(i, s, RULES, None, "initial", NOW) == evaluate(i, s, RULES, None, "initial", NOW)
    assert replace(s, balance=None) != s


@pytest.mark.parametrize("status", ["not_required", "pending_verification", "desconocido", ""])
def test_el_apoyo_solo_sale_a_una_cuenta_verified_cualquier_otro_estado_se_bloquea(status):
    dest = DestinationView("d1", "s1", "bank_account", "user_registered", status)
    v = ev(intent(destination=dest))
    assert v.outcome == "blocked" and v.primary_code == t.DESTINATION_NOT_VERIFIED


def test_sonda_negativa_una_cuenta_verified_sigue_en_auto_y_una_retenida_dice_held():
    assert ev(intent(destination=DestinationView("d1", "s1", "bank_account", "user_registered", "verified"))).outcome == "auto"
    held = ev(intent(destination=DestinationView("d1", "s1", "bank_account", "user_registered", "held")))
    assert (held.outcome, held.primary_code, held.codes) == ("blocked", t.DESTINATION_HELD, (t.DESTINATION_HELD,))
