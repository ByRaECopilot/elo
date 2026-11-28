"""Aviso de faltante: «Tu alquiler vence el 5 y tu cobro esperado llega el 8: te faltarían USD 480».

Reloj fijo `2026-11-28T15:00:00Z` (sáb 28-nov 10:00 en Lima): el próximo alquiler (S/ 1.800 = USD 480,00) vence el
sáb 5-dic y el celular (USD 40,00), el 10-dic. La demo de Lucía NO trae fechas de cobro esperadas: solo «Simular cobro
atrasado» las crea, y sin ese botón la demo y `build-in-public/pitch/tomas/cifras.md` quedan exactamente como estaban.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from apoyo.app import build_container
from apoyo.domain import DuePayment, ExpectedCollection, find_shortfalls, next_collection
from apoyo.prices import FixedPriceFeed

from . import telegram_fakes as fk
from . import test_belo_real as real_mod
from .conftest import demo_cut, run_scheduler
from .helpers import make, new_space
from .telegram_helpers import LUCIA_CHAT, link_chat
from .test_belo_real import FakeMcp, link, real_settings  # noqa: F401  (fixture y ayuda del vínculo real)

D = Decimal


@pytest.fixture
def prices() -> FixedPriceFeed:
    return FixedPriceFeed(ars=Decimal("1730"))        # la tasa de las tomas del pitch (cifras.md)


TODAY = date(2026, 11, 28)
RENT = DuePayment("rent", "Alquiler", date(2026, 12, 5), D("480.00"))
PHONE = DuePayment("phone", "Celular + internet", date(2026, 12, 10), D("40.00"))
COBRO_8 = ExpectedCollection("Cliente de EE. UU.", date(2026, 12, 8))


# ---------------------------------------------------------------- cálculo puro
def test_el_alquiler_del_5_con_cobro_el_8_y_cuenta_en_cero_faltan_480():
    got = find_shortfalls(today=TODAY, payments=[RENT, PHONE], collections=[COBRO_8], free=D(0), reserve=D(0))
    assert [(s.payment.key, s.amount, s.reserve_covers) for s in got] == [("rent", D("480.00"), False)]
    assert got[0].collection == COBRO_8 and got[0].key == "rent:2026-12-05:2026-12-08"


def test_sin_fechas_de_cobro_esperadas_no_hay_aviso_ni_se_inventa_un_horizonte():
    assert find_shortfalls(today=TODAY, payments=[RENT, PHONE], collections=[], free=D(0), reserve=D(0)) == []
    assert next_collection([], TODAY) is None


def test_un_cobro_esperado_que_ya_paso_no_es_un_horizonte():
    ayer = ExpectedCollection("Cliente", TODAY - timedelta(days=1))
    assert find_shortfalls(today=TODAY, payments=[RENT], collections=[ayer], free=D(0), reserve=D(0)) == []


def test_un_pago_que_vence_despues_del_cobro_o_el_mismo_dia_no_cuenta():
    got = find_shortfalls(today=TODAY, payments=[PHONE, replace(RENT, due_on=COBRO_8.expected_on)],
                          collections=[COBRO_8], free=D(0), reserve=D(0))
    assert got == []


def test_lo_libre_cubre_en_orden_de_fecha_y_el_faltante_suma_lo_que_falta_en_total():
    pagos = [RENT, replace(PHONE, due_on=date(2026, 12, 6))]           # 480 el 5 y 40 el 6, cobro el 8
    got = find_shortfalls(today=TODAY, payments=pagos, collections=[COBRO_8], free=D("500.00"), reserve=D(0))
    assert [(s.payment.key, s.amount) for s in got] == [("phone", D("20.00"))]      # 500 cubre el alquiler y la mitad
    got = find_shortfalls(today=TODAY, payments=pagos, collections=[COBRO_8], free=D("100.00"), reserve=D(0))
    assert [(s.payment.key, s.amount) for s in got] == [("rent", D("380.00")), ("phone", D("40.00"))]
    assert sum(s.amount for s in got) == D("420.00")


def test_la_reserva_cubre_solo_si_alcanza_para_todo_lo_que_falta_hasta_ese_pago():
    pagos = [RENT, replace(PHONE, due_on=date(2026, 12, 6))]
    got = find_shortfalls(today=TODAY, payments=pagos, collections=[COBRO_8], free=D("100.00"), reserve=D("400.00"))
    assert [(s.payment.key, s.reserve_covers) for s in got] == [("rent", True), ("phone", False)]


def test_el_proximo_cobro_manda_aunque_haya_otro_mas_lejano():
    lejano = ExpectedCollection("Otro", date(2026, 12, 20))
    assert next_collection([lejano, COBRO_8], TODAY) == COBRO_8
    got = find_shortfalls(today=TODAY, payments=[RENT, PHONE], collections=[lejano, COBRO_8], free=D(0), reserve=D(0))
    assert [s.payment.key for s in got] == ["rent"]


# ---------------------------------------------------------------- la demo de Lucía sin el botón NO cambia
def test_sin_el_boton_la_demo_no_tiene_aviso_y_el_corte_da_las_cifras_de_cifras_md(api, app, clock):
    assert api.get("/period").json()["shortfall"] == []
    api.collect("us_client", "c1")
    period = api.get("/period").json()
    assert period["shortfall"] == [] and period["collected"]["display"] == "USD 1.200,00"
    assert period["month_progress"]["expected_month"]["display"] == "USD 2.000,00"      # «USD 2.000,00 esperados este mes»
    assert period["next_cut"]["scheduled_local"] == "lun 30-nov 18:00"                  # «faltan 2 d 10 h»
    cut = demo_cut(api, app, clock)
    rent, phone, *_ = cut["intents"]
    assert (rent["debit"]["display"], phone["debit"]["display"]) == ("USD 480,00", "USD 40,00")
    assert cut["buffer_reserved"]["display"] == "USD 300,00"
    assert api.get("/summary").json()["free"]["display"] == "USD 148,66"
    assert api.get("/period").json()["shortfall"] == []
    assert app.state.container.shortfall.store.expected(api.get("/state").json()["space_id"]) == []


def test_el_boton_atrasa_el_cobro_al_dia_8_y_aparece_el_aviso_con_el_texto_de_la_ficha(api):
    r = api.post("/demo/late-collection")
    assert r.status_code == 200, r.text
    assert r.json()["expected_collection"] == {"label": "Cliente de EE. UU.", "expected_on": "2026-12-08"}
    (notice,) = r.json()["period"]["shortfall"]
    assert notice["headline"] == "Ojo: te faltarían USD 480,00 para tu alquiler del día 5"
    assert notice["detail"] == ("Tu alquiler vence el 5 de diciembre y tu cobro esperado llega el 8 de diciembre: "
                                "te faltarían USD 480,00.")
    assert notice["shortfall"]["amount_minor"] == 48_000 and notice["payment"]["display"] == "USD 480,00"
    assert (notice["due_on"], notice["collection_on"], notice["proposal_mode"]) == ("2026-12-05", "2026-12-08", False)
    assert api.get("/period").json()["shortfall"] == [notice]


def test_las_opciones_son_solo_texto_y_sin_saldo_no_ofrecen_la_reserva(api):
    (notice,) = api.post("/demo/late-collection").json()["period"]["shortfall"]
    assert [o["key"] for o in notice["options"]] == ["ask_client_advance", "move_cut"]
    ask, move = notice["options"]
    assert "Elo no lo envía por ti" in ask["detail"] and ask["draft"].startswith("Hola, ¿cómo estás?")
    assert "Nada se mueve sin tu OK" in move["detail"] and move["draft"] is None
    assert api.get("/feed").json()["intents"] == []                       # el aviso no crea ninguna intención


def test_con_saldo_parcial_la_reserva_alcanza_y_se_ofrece_como_opcion(api):
    api.collect("us_client", "c1", amount=65_000)                          # USD 650: libre 350 (650 - reserva objetivo 300)
    (notice,) = api.post("/demo/late-collection").json()["period"]["shortfall"]
    assert notice["shortfall"]["display"] == "USD 130,00"
    assert [o["key"] for o in notice["options"]] == ["use_reserve", "ask_client_advance", "move_cut"]
    assert "Tu reserva tiene USD 300,00 y alcanza" in notice["options"][0]["detail"]


def test_el_cobro_que_entra_o_el_pago_hecho_apagan_el_aviso(api, app, clock):
    assert len(api.post("/demo/late-collection").json()["period"]["shortfall"]) == 1
    assert api.collect("us_client", "c1").json()["period"]["shortfall"] == []      # 1.200 libres alcanzan para el alquiler


def test_atrasar_el_cobro_otra_vez_mueve_la_fecha_en_vez_de_sumar_otro(api, app):
    api.post("/demo/late-collection")
    api.post("/demo/late-collection")
    sid = api.get("/state").json()["space_id"]
    assert [(c.label, c.expected_on) for c in app.state.container.shortfall.store.expected(sid)] == [
        ("Cliente de EE. UU.", date(2026, 12, 8))]


def test_el_boton_exige_sesion_y_token_csrf(api):
    url, origin = "/api/v1/demo/late-collection", {"Origin": "http://testserver"}
    assert api.client.post(url, headers=origin).status_code == 403                        # sin X-CSRF-Token
    api.client.cookies.clear()
    assert api.client.post(url, headers=origin).status_code == 401                        # sin sesión


async def test_sin_plan_o_sin_pagos_proximos_no_hay_pago_que_atrasar(settings, clock, prices):
    c = make(settings, clock, prices)
    sin_plan = await new_space(c, seed=False)
    assert await c.shortfall.simulate_late_collection(sin_plan) is None
    assert c.shortfall.store.expected(sin_plan) == []


# ---------------------------------------------------------------- Telegram: una vez por faltante, N días antes
@pytest.fixture
async def tg_world(settings, clock, prices):
    s = replace(settings, telegram_mode="polling", telegram_bot_token="123456:FAKE-TOKEN-VALUE",
                telegram_bot_username="belo_bot", public_base_url="https://apoyo.example")
    tg = fk.FakeTelegram()
    c, scheduler = build_container(s, clock=clock, prices=prices, llm=fk.FakeLLM(), telegram_api=tg,
                                   verifier=fk.FakeVerifier())
    space = await new_space(c, kind="owner")      # una cuenta propia siempre está activa para el scheduler
    await link_chat(c, space, LUCIA_CHAT)
    return c, scheduler, tg, space


def _avisos(tg):
    return [m for m in tg.sent if m["chat_id"] == LUCIA_CHAT and m["text"].startswith("Tu alquiler vence")]


async def test_telegram_avisa_3_dias_antes_del_pago_una_sola_vez(tg_world, clock):
    c, scheduler, tg, space = tg_world
    await c.shortfall.simulate_late_collection(space)
    await scheduler.tick()
    assert _avisos(tg) == []                                               # faltan 7 días para el 5: todavía no
    clock.advance(days=4)                                                   # jue 2-dic: faltan 3 días
    await scheduler.tick()
    (msg,) = _avisos(tg)
    assert msg["text"] == (
        "Tu alquiler vence el 5 y tu cobro esperado llega el 8: te faltarían USD 480,00.\n\n"
        "Opciones (nada se mueve sin tu OK):\n• Pedirle al cliente que adelante el pago\n"
        "• Mover la fecha del corte\n\nAbre Elo para decidir.")
    for _ in range(3):
        await scheduler.tick()
        clock.advance(hours=1)
    assert len(_avisos(tg)) == 1                                            # sin repetir, ni en otro tick ni otro día


async def test_si_el_faltante_se_resuelve_antes_de_la_ventana_no_se_avisa(tg_world, clock):
    c, scheduler, tg, space = tg_world
    await c.shortfall.simulate_late_collection(space)
    await c.controls.inject_income(space, 120_000, "USD", "r1")
    clock.advance(days=4)
    await scheduler.tick()
    assert _avisos(tg) == []


async def test_una_nueva_fecha_de_cobro_es_otro_faltante_y_se_avisa_de_nuevo(tg_world, clock):
    c, scheduler, tg, space = tg_world
    await c.shortfall.simulate_late_collection(space)
    clock.advance(days=4)
    await scheduler.tick()
    c.shortfall.store.set_expected(space, "Cliente de EE. UU.", date(2026, 12, 9), clock())
    await scheduler.tick()
    assert len(_avisos(tg)) == 2


async def test_sin_chat_vinculado_no_se_marca_enviado_y_se_avisa_cuando_lo_haya(settings, clock, prices):
    s = replace(settings, telegram_mode="polling", telegram_bot_token="123456:FAKE-TOKEN-VALUE",
                telegram_bot_username="belo_bot", public_base_url="https://apoyo.example")
    tg = fk.FakeTelegram()
    c, scheduler = build_container(s, clock=clock, prices=prices, llm=fk.FakeLLM(), telegram_api=tg,
                                   verifier=fk.FakeVerifier())
    space = await new_space(c, kind="owner")
    await c.shortfall.simulate_late_collection(space)
    clock.advance(days=4)
    await scheduler.tick()
    assert tg.sent == []
    await link_chat(c, space, LUCIA_CHAT)
    await scheduler.tick()
    assert len(_avisos(tg)) == 1


async def test_los_dias_de_antelacion_se_configuran(settings, clock, prices):
    s = replace(settings, telegram_mode="polling", telegram_bot_token="123456:FAKE-TOKEN-VALUE",
                telegram_bot_username="belo_bot", public_base_url="https://apoyo.example", shortfall_notice_days=7)
    tg = fk.FakeTelegram()
    c, scheduler = build_container(s, clock=clock, prices=prices, llm=fk.FakeLLM(), telegram_api=tg,
                                   verifier=fk.FakeVerifier())
    space = await new_space(c, kind="owner")
    await link_chat(c, space, LUCIA_CHAT)
    await c.shortfall.simulate_late_collection(space)
    await scheduler.tick()                                                  # faltan exactamente 7 días
    assert len(_avisos(tg)) == 1


async def test_un_telegram_que_falla_no_se_reintenta_en_cada_vuelta(tg_world, clock, caplog):
    c, scheduler, tg, space = tg_world
    await c.shortfall.simulate_late_collection(space)
    clock.advance(days=4)
    tg.fail.add("send_message")
    with caplog.at_level(logging.WARNING, logger="apoyo.telegram"):
        await scheduler.tick()
        await scheduler.tick()
    assert "telegram_send_failed kind=shortfall_notice" in caplog.text and caplog.text.count("kind=shortfall_notice") == 1


async def test_con_telegram_apagado_el_aviso_no_rompe_nada_y_no_se_marca_enviado(settings, clock, prices):
    c = make(settings, clock, prices)                                       # TELEGRAM_MODE=off: notificador nulo
    space = await new_space(c)
    await c.shortfall.simulate_late_collection(space)
    clock.advance(days=4)
    assert await c.shortfall.notify_due(space) == 0
    assert not c.shortfall.store.was_sent(space, "rent:2026-12-05:2026-12-08")


def test_la_antelacion_y_el_archivo_salen_del_entorno(monkeypatch, tmp_path):
    from apoyo.config import Settings

    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("APOYO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("SHORTFALL_NOTICE_DAYS", raising=False)
    assert Settings.from_env().shortfall_notice_days == 3
    assert Path(Settings.from_env().shortfall_db_path) == tmp_path / "shortfall.sqlite"
    monkeypatch.setenv("SHORTFALL_NOTICE_DAYS", "5")
    assert Settings.from_env().shortfall_notice_days == 5


# ---------------------------------------------------------------- cuentas con belo real: saldo real y modo propuesta
@pytest.fixture
def c(real_settings, clock, prices, mcp):
    return make(real_settings, clock, prices, belo_mcp_reader=mcp)


@pytest.fixture
def mcp():
    return FakeMcp()


async def test_en_una_cuenta_real_el_aviso_usa_el_saldo_leido_y_queda_en_modo_propuesta(c, clock, monkeypatch):
    monkeypatch.setattr(real_mod, "BALANCES", [{"currency": "USD", "available": "560.00"}])     # saldo real de belo
    space = await new_space(c, kind="owner")
    link(c, space)
    c.shortfall.store.set_expected(space, "Cliente de EE. UU.", date(2026, 12, 8), clock())
    (notice,) = await c.shortfall.views(space)
    assert notice["proposal_mode"] is True
    assert notice["shortfall"]["display"] == "USD 220,00"                   # libre = 560 - reserva objetivo 300 = 260
    assert notice["detail"].endswith("Es una propuesta: Elo no mueve nada de tu cuenta de belo.")
    assert [o["key"] for o in notice["options"]][0] == "use_reserve"          # la reserva de 300 cubre los 220
    assert notice["options"][0]["detail"].startswith("Tu reserva tiene USD 300,00 y alcanza.")
    assert c.ledger.reserved_minor(space, clock()) == 0                       # nada quedó comprometido: solo es un aviso


async def test_cuenta_real_sin_cobros_esperados_o_con_el_saldo_ilegible_no_inventa_nada(c, clock, mcp):
    space = await new_space(c, kind="owner")
    link(c, space)
    assert await c.shortfall.views(space) == []                               # sin fechas de cobro esperadas
    c.shortfall.store.set_expected(space, "Cliente de EE. UU.", date(2026, 12, 8), clock())
    mcp.down = True
    assert await c.shortfall.views(space) == []                               # saldo ilegible: no se supone cero


async def test_los_controles_de_la_demo_no_existen_en_una_cuenta_real(c, clock):
    from fastapi import FastAPI  # noqa: F401  (la ruta usa el mismo guardián que el resto de la demo)
    from apoyo.api import _require_simulated
    from apoyo.api.deps import ApiError

    space = await new_space(c, kind="owner")
    link(c, space)
    with pytest.raises(ApiError) as err:
        _require_simulated(c, space)
    assert err.value.status == 404
