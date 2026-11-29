"""«Si el corte fuera ahora» con lo cobrado por debajo de lo pedido: lo proyectado nunca supera lo disponible.

Caso real del dueño: cobrado USD 27,34; apoyo USD 100; reserva objetivo USD 120. La vista mostraba 27,34 al apoyo Y 27,34 a la
reserva (suma 54,68): la reserva del menú era la de la ÚLTIMA opción (`support_hold`, que no mueve el apoyo).
"""

from __future__ import annotations

import pytest

from apoyo.agent import choose_option
from apoyo.domain import MandateRules, Money
from apoyo.domain.types import PlannerState
from apoyo.planner import build_menu

from .conftest import run_scheduler
from .helpers import lucia_rules

INCOME = 2_734
ORDER = ["obligations", "team", "support", "buffer", "savings"]
ROSA = {"beneficiary_id": "b-rosa", "destination_id": "d-rosa", "purpose": "apoyo", "pay_amount_minor": 10_000,
        "pay_currency": "USD"}
LUIS = {"beneficiary_id": "b-luis", "destination_id": "d-luis", "purpose": "luis", "pay_amount_minor": 30_000,
        "pay_currency": "USD"}


def rules(support, order=ORDER):
    return lucia_rules(priority_order=order, obligations=[], support_cap_income_bps=10_000, buffer_target_minor=12_000,
                       support=support)


def menu(r, income=INCOME):
    return build_menu(r, Money(income, "USD"), PlannerState(income_month=income, buffer_current=0), {}, [])


def spent(option) -> int:
    return sum(m.debit.amount_minor for m in option.moves) + option.buffer_reserved.amount_minor


def test_caso_del_dueno_27_34_cobrados_no_proyectan_mas_de_lo_cobrado():
    m = menu(rules([ROSA]))
    assert m.buffer_required == 12_000
    for o in m.options:
        assert spent(o) <= INCOME, o.option_key
    prorata = next(o for o in m.options if o.option_key == "support_prorata")
    assert [mv.debit.amount_minor for mv in prorata.moves] == [INCOME]
    assert prorata.buffer_reserved.amount_minor == 0
    assert m.buffer_reserved == 0                       # la del menú es la de la opción segura, no la de la última


def test_si_el_apoyo_se_retiene_el_resto_es_de_la_reserva():
    hold = next(o for o in menu(rules([ROSA])).options if o.option_key == "support_hold")
    assert hold.moves == () and hold.buffer_reserved.amount_minor == INCOME


def test_con_la_reserva_primero_el_apoyo_queda_sin_nada_y_se_muestra_en_0():
    m = menu(rules([ROSA], ["obligations", "team", "buffer", "support", "savings"]))
    for o in m.options:
        assert spent(o) <= INCOME
        assert o.buffer_reserved.amount_minor == INCOME
        assert o.moves == ()
        assert [(u.label, u.required.amount_minor) for u in o.unfunded] == [("Apoyo (apoyo)", 10_000)]


def test_sin_fondos_solo_se_listan_para_verlos_y_un_movimiento_de_0_no_existe():
    m = menu(rules([ROSA, LUIS]), income=1)              # 1 centavo para 2 personas
    for o in m.options:
        assert all(mv.debit.amount_minor > 0 and mv.pay.amount_minor > 0 for mv in o.moves)
        assert spent(o) <= 1
    prorata = m.options[0]
    assert prorata.moves == ()
    assert [u.move_key for u in prorata.unfunded] == ["sup:b-rosa", "sup:b-luis"]
    assert [u.required.amount_minor for u in prorata.unfunded] == [10_000, 30_000]


def test_por_orden_completo_el_primero_recibe_todo_y_el_segundo_queda_sin_nada():
    by_priority = next(o for o in menu(rules([ROSA, LUIS])).options if o.option_key == "support_by_priority")
    assert [(mv.move_key, mv.debit.amount_minor) for mv in by_priority.moves] == [("sup:b-rosa", INCOME)]
    assert [u.move_key for u in by_priority.unfunded] == ["sup:b-luis"]


def test_proporcional_reparte_por_monto_y_ninguna_opcion_supera_lo_disponible():
    m = menu(rules([ROSA, LUIS]))
    assert [mv.debit.amount_minor for mv in m.options[0].moves] == [683, 2_050]       # 25 % y 75 % (hacia abajo)
    assert all(spent(o) <= INCOME for o in m.options)


def test_choose_option_respeta_el_modo_firmado_y_cae_a_la_segura_si_no_existe():
    m = menu(rules([ROSA]))
    assert choose_option(m).option_key == "support_prorata"
    assert choose_option(m, "support_hold").option_key == "support_hold"
    assert choose_option(m, "support_by_priority").option_key == "support_by_priority"
    assert choose_option(m, "inventado").option_key == "support_prorata"
    assert choose_option(menu(rules([ROSA]), income=500_000), "support_hold").option_key == "as_mandated"


def test_el_modo_por_defecto_no_cambia_la_firma_de_un_plan_anterior():
    base = lucia_rules()
    assert base.shortfall_mode == "support_prorata" and "shortfall_mode" not in base.canonical_json()
    hold = lucia_rules(shortfall_mode="support_hold")
    assert '"shortfall_mode":"support_hold"' in hold.canonical_json()
    assert MandateRules.from_json(hold.canonical_json()).shortfall_mode == "support_hold"
    with pytest.raises(ValueError):
        lucia_rules(shortfall_mode="repartir_a_ojo")


# ---------------------------------------------------------------- de punta a punta (demo de Lucía)
def _libre(moves, buffer, income):
    """Lo que sale del cobro DESPUÉS de los pagos propios (esos se cubren íntegros, con lo que haya en la cuenta)."""
    own = sum(m["debit"]["amount_minor"] for m in moves if m["kind"] == "own_payment")
    rest = sum(m["debit"]["amount_minor"] for m in moves if m["kind"] != "own_payment") + buffer
    return rest, max(0, income - own)


def test_la_vista_previa_y_el_corte_real_no_reparten_mas_de_lo_cobrado(api, app, clock):
    api.collect("us_client", "c1", amount=INCOME)
    pv = api.get("/period").json()["preview"]
    assert "unfunded" in pv
    rest, libre = _libre(pv["moves"], pv["buffer_reserved"]["amount_minor"], INCOME)
    assert rest <= libre
    api.post("/demo/cut", {"in_seconds": 10})
    clock.advance(seconds=10)
    run_scheduler(app)
    cut = api.get(f"/cuts/{api.get('/cuts').json()['cuts'][0]['id']}").json()
    assert all(i["debit"]["amount_minor"] > 0 for i in cut["intents"])
    rest, libre = _libre(cut["intents"],
                         cut["buffer_reserved"]["amount_minor"], INCOME)
    assert rest <= libre
