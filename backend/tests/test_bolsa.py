"""Bolsa para Elo: el agente nocturno que mueve la bolsa entre alcancías según el perfil de la persona.

Lo que se fija aquí: los perfiles y sus umbrales, los topes duros (solo la bolsa, un movimiento por noche, nunca más que
el monto), el kill switch, que una cuenta con belo real NO ejecuta, que la demo sí (simulada), el reporte único de la
mañana, que sin mejora no se escribe nada y el aviso de riesgo cambiario del perfil arriesgado."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from apoyo.api.presenter import Presenter
from apoyo.app import build_container
from apoyo.bag import texts
from apoyo.demo import DEMO_BAG, DEMO_VAULTS
from apoyo.domain import BagRule, MandateRules, Vault, decide_bag
from apoyo.domain.ports import NullNotifier

from .helpers import make, new_space
from .test_belo_real import real_settings  # noqa: F401  (fixture del vínculo real)
from .test_donde_ahorrar import VaultsMcp, link, real_owner  # noqa: F401
from .telegram_helpers import LUCIA_CHAT, link_chat, make_tg

D = Decimal
EXAMPLE = ("Esta noche moví USD 100,00 de «Viaje a Rosario» (USDC, 2,32 %) a «Fondo flexible» (USDT, 3,33 %): por tu "
           "perfil moderado, la mejora de 1,01 puntos lo justificaba. Rendiría ~USD 0,08 más al mes (estimado; la tasa "
           "es variable y puede bajar). belo te muestra el costo del cambio antes de confirmar. "
           "Es rendimiento variable de un protocolo externo; puede bajar o perderse.")
RISK = "rendimiento variable de un protocolo externo; puede bajar o perderse"


def v(name, cur, rate, bal="500"):
    return Vault(name, cur, None if rate is None else D(rate), D(bal))


class Spy(NullNotifier):
    def __init__(self, chat=True):
        self.reports: list[str] = []
        self.chat = chat

    async def bag_reported(self, space_id, text):
        if not self.chat:
            return False
        self.reports.append(text)
        return True


# ------------------------------------------------------------------------------------------------ la decisión (pura)
@pytest.mark.parametrize("profile,rate,moves", [
    ("conservative", "3.32", True), ("conservative", "3.31", False),          # 1 punto o más
    ("moderate", "2.82", True), ("moderate", "2.81", False),                   # 0,5 puntos o más
    ("aggressive", "2.57", True), ("aggressive", "2.56", False),               # 0,25 puntos o más, en dólares
])
def test_cada_perfil_mueve_solo_con_su_umbral_de_mejora(profile, rate, moves):
    here, other = v("A", "USDC", "2.32"), v("B", "USDT", rate)
    d = decide_bag([here, other], here, 10_000, profile)
    assert d.moves is moves and (d.target.name == "B" if moves else d.reason == "below_threshold")


@pytest.mark.parametrize("profile", ["conservative", "moderate"])
def test_conservador_y_moderado_nunca_salen_de_los_dolares_ni_con_una_mejora_enorme(profile):
    here, pesos = v("Dólares", "USDC", "2.32"), v("Pesos", "ARGt", "35.00")
    d = decide_bag([here, pesos], here, 10_000, profile)
    assert not d.moves and d.reason == "best_here"


def test_arriesgado_cambia_de_moneda_solo_sobre_un_umbral_alto_y_avisa_del_tipo_de_cambio():
    here = v("Dólares", "USDC", "3.00")
    assert not decide_bag([here, v("Soles", "PERt", "7.99")], here, 10_000, "aggressive").moves     # 4,99 puntos
    d = decide_bag([here, v("Soles", "PERt", "8.00")], here, 10_000, "aggressive")                    # 5 puntos
    assert d.moves and d.target.name == "Soles" and d.fx_risk and not d.same_currency


def test_el_perfil_arriesgado_no_marca_riesgo_cambiario_entre_dolares():
    here = v("A", "USDC", "2.00")
    d = decide_bag([here, v("B", "USDT", "3.00")], here, 10_000, "aggressive")
    assert d.moves and not d.fx_risk


def test_elige_la_de_mayor_tasa_entre_las_que_alcanzan_el_umbral():
    here = v("A", "USDC", "2.00")
    d = decide_bag([here, v("B", "USDT", "3.10"), v("C", "USD", "3.50"), v("D", "ARS", "40")], here, 10_000, "moderate")
    assert d.target.name == "C"


def test_nunca_mueve_mas_que_la_bolsa_ni_que_el_saldo_de_origen():
    others = [v("B", "USDT", "5")]
    assert decide_bag([v("A", "USDC", "2", "540"), *others], v("A", "USDC", "2", "540"), 10_000, "moderate").amount_minor == 10_000
    small = v("A", "USDC", "2", "40.55")
    assert decide_bag([small, *others], small, 10_000, "moderate").amount_minor == 4_055
    empty = v("A", "USDC", "2", "0")
    d = decide_bag([empty, *others], empty, 10_000, "moderate")
    assert not d.moves and d.reason == "empty"


def test_sin_mejora_o_sin_datos_no_mueve_nada():
    here = v("A", "USDC", "3.33")
    assert decide_bag([here, v("B", "USDT", "2.00")], here, 10_000, "aggressive").reason == "best_here"
    assert decide_bag([here, v("B", "USDT", None)], here, 10_000, "moderate").reason == "best_here"   # tasa ilegible: se ignora
    assert decide_bag([v("A", "USDC", "2")], None, 10_000, "moderate").reason == "unknown_location"
    unreadable = v("A", "USDC", None)
    assert decide_bag([unreadable, v("B", "USDT", "9")], unreadable, 10_000, "moderate").reason == "location_rate_unknown"
    assert decide_bag([], here, 10_000, "moderate").reason == "no_vaults"
    assert decide_bag([here], here, 0, "moderate").reason == "off_profile"


def test_una_bolsa_en_otra_moneda_no_se_toca_con_perfil_conservador_ni_moderado():
    here = v("Soles", "PERt", "5")
    assert decide_bag([here, v("Dólares", "USDT", "9")], here, 10_000, "moderate").reason == "off_profile"


# ------------------------------------------------------------------------------------------------ el mandato
def test_un_plan_sin_bolsa_se_firma_igual_que_antes_del_campo(app):
    from .helpers import lucia_rules
    rules = lucia_rules()
    assert rules.bag is None and '"bag"' not in rules.canonical_json()
    with_bag = lucia_rules(bag={"amount_minor": 10_000, "profile": "moderate"})
    assert with_bag.bag == DEMO_BAG and '"bag":{"amount_minor":10000' in with_bag.canonical_json()
    assert MandateRules.from_json(with_bag.canonical_json()) == with_bag


@pytest.mark.parametrize("bad", [{"amount_minor": 0, "profile": "moderate"}, {"amount_minor": 10_000, "profile": "loco"},
                                 {"amount_minor": 10_000, "profile": "moderate", "frequency": "hourly"},
                                 {"amount_minor": 10_000, "profile": "moderate", "run_at": "25:00"},
                                 {"amount_minor": 10_000, "profile": "moderate", "extra": 1}])
def test_la_regla_de_la_bolsa_es_estricta(bad):
    with pytest.raises(ValueError):
        BagRule.model_validate(bad)


# ------------------------------------------------------------------------------------------------ demo: el botón
def test_sin_el_boton_la_demo_no_tiene_bolsa_y_el_plan_no_cambia(api):
    api.login()
    assert "bag" not in api.get("/mandate").json()["mandate"]["rules"]
    bag = api.get("/bag").json()
    assert bag["configured"] is False and bag["last"] is None and bag["mode"] == "simulated"
    assert api.get("/mandate").json()["mandate"]["version"] == 1


def test_simular_noche_ejecuta_simulado_y_da_el_reporte_de_la_ficha(api):
    api.login()
    r = api.post("/demo/bag-night")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["report"] == EXAMPLE and body["run"]["mode"] == "executed" and body["run"]["simulated"] is True
    assert body["run"]["amount"]["display"] == "USD 100,00" and body["run"]["extra_monthly"]["display"] == "USD 0,08"
    assert body["run"]["from"]["name"] == "Viaje a Rosario" and body["run"]["to"]["name"] == "Fondo flexible"
    assert body["run"]["awaiting_code"] is False
    assert body["bag"]["location"] == "Fondo flexible" and body["bag"]["configured"] is True
    m = api.get("/mandate").json()["mandate"]                  # la bolsa quedó firmada en una versión nueva del plan
    assert m["version"] == 2 and m["rules"]["bag"]["profile"] == "moderate" and m["rules"]["bag"]["amount_minor"] == 10_000


def test_la_segunda_noche_ya_no_encuentra_mejora_y_no_escribe_reporte(api):
    api.login()
    api.post("/demo/bag-night")
    again = api.post("/demo/bag-night").json()
    assert again["run"]["mode"] == "none" and again["report"] is None
    assert again["run"]["text"].startswith("Esta noche no moví nada: tu bolsa ya está en «Fondo flexible»")
    assert [r["mode"] for r in again["bag"]["runs"]] == ["none", "executed"]


def test_las_cifras_del_corte_de_la_demo_no_cambian_con_la_bolsa(api, app, clock):
    from .conftest import demo_cut
    api.login()
    api.post("/demo/bag-night")
    api.two_collections()
    cut = demo_cut(api, app, clock)
    assert [i["debit"]["display"] for i in cut["intents"]] == ["USD 480,00", "USD 40,00", "USD 51,43", "USD 114,29",
                                                                "USD 304,28"]


def test_la_bolsa_sale_de_las_alcancias_y_no_toca_la_cuenta_ni_los_pagos(api, app):
    api.login()
    before = api.get("/state").json()
    c = app.state.container
    intents = c.ledger.conn.execute("SELECT COUNT(*) AS n FROM intents").fetchone()["n"]
    api.post("/demo/bag-night")
    after = api.get("/state").json()
    assert after["balances"] == before["balances"]
    assert c.ledger.conn.execute("SELECT COUNT(*) AS n FROM intents").fetchone()["n"] == intents
    assert api.get("/period").json()["collections"] == []


def test_simular_noche_exige_sesion_y_csrf(api):
    assert api.client.post("/api/v1/demo/bag-night", headers={"Origin": "http://testserver"}).status_code in (401, 403)
    api.login()
    r = api.client.post("/api/v1/demo/bag-night", headers={"Origin": "http://testserver", "X-CSRF-Token": "mal"})
    assert r.status_code == 403


# ------------------------------------------------------------------------------------------------ configurar
def test_fijar_cambiar_y_quitar_la_bolsa_firma_versiones_del_plan(api):
    api.login()
    r = api.client.put("/api/v1/bag", json={"amount_minor": 5_000, "profile": "conservative"},
                       headers={"Origin": "http://testserver", "X-CSRF-Token": api.csrf})
    assert r.status_code == 200 and r.json()["bag"]["profile"] == "conservative" and r.json()["bag"]["run_at"] == "03:00"
    assert r.json()["bag"]["frequency"] == "daily" and r.json()["next_run"] is not None
    d = api.client.delete("/api/v1/bag", headers={"Origin": "http://testserver", "X-CSRF-Token": api.csrf})
    assert d.json()["configured"] is False
    assert api.get("/mandate").json()["mandate"]["version"] == 3


def test_validaciones_de_la_bolsa(api):
    api.login()
    hdr = {"Origin": "http://testserver", "X-CSRF-Token": api.csrf}
    for body in ({"amount_minor": 99, "profile": "moderate"}, {"amount_minor": 5_000, "profile": "x"}):
        assert api.client.put("/api/v1/bag", json=body, headers=hdr).status_code == 422
    assert api.client.put("/api/v1/bag", json={"amount_minor": 5_000, "profile": "moderate"}).status_code in (401, 403)


def test_volver_a_firmar_el_plan_no_apaga_la_bolsa(api):
    api.login()
    api.post("/demo/bag-night")
    cur = api.get("/mandate").json()["mandate"]
    rules = {k: v for k, v in cur["rules"].items() if k != "bag"}
    r = api.post("/mandate", {"base_version": cur["version"], "rules": rules, "acknowledged_warnings": []})
    assert r.status_code == 200, r.text
    assert r.json()["rules"]["bag"]["amount_minor"] == 10_000


def test_el_perfil_y_su_explicacion_salen_de_la_api(api):
    api.login()
    got = {p["key"]: p for p in api.get("/bag").json()["profiles"]}
    assert set(got) == {"conservative", "moderate", "aggressive"}
    assert "1 punto o más" in got["conservative"]["summary"] and "0,50 puntos o más" in got["moderate"]["summary"]
    assert "tipo de cambio" in got["aggressive"]["summary"] and got["aggressive"]["min_gain_other_currency_points"] == "5"


# ------------------------------------------------------------------------------------------------ topes y kill switch
async def _with_bag(c, space, **over):
    rule = BagRule.model_validate({"amount_minor": 10_000, "profile": "moderate", **over})
    c.bag.set_rule(space, rule, None)
    return rule


async def test_a_lo_mas_un_movimiento_por_noche(settings, clock, prices):
    c = make(settings, clock, prices, notifier=Spy())
    space = await new_space(c)
    await _with_bag(c, space)
    first = await c.bag.run(space)
    assert first is not None and first.mode == "executed"
    assert await c.bag.run(space) is None                                          # la misma noche, no
    assert len(c.bag.store.recent(space)) == 1


async def test_el_registro_de_noches_es_append_only(settings, clock, prices):
    c = make(settings, clock, prices, notifier=Spy())
    space = await new_space(c)
    await _with_bag(c, space)
    run = await c.bag.run(space)
    conn = c.bag.store._conn
    for sql in ("UPDATE bag_runs SET amount_minor=1", "DELETE FROM bag_runs"):
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(sql)
    assert c.bag.store.run_for(space, run.night).amount_minor == 10_000


@pytest.mark.parametrize("how", ["kill", "agent", "bag"])
async def test_el_kill_switch_la_pausa_del_agente_y_la_de_la_bolsa_la_detienen(settings, clock, prices, how):
    from pathlib import Path
    c = make(settings, clock, prices, notifier=Spy())
    space = await new_space(c)
    await _with_bag(c, space)
    if how == "kill":
        Path(settings.kill_switch_file).write_text("1")
    elif how == "agent":
        c.ledger.add_pause(space, True, None, c.clock())
    else:
        c.bag.set_paused(space, True)
    assert await c.bag.run(space) is None and c.bag.store.recent(space) == []
    view = c.bag.view(space)
    assert view["next_run"] is None
    assert view["global_kill_switch"] is (how == "kill") and view["paused"] is (how == "bag")


def test_la_api_dice_409_si_elo_esta_detenido_y_se_reanuda(api):
    api.login()
    assert api.post("/bag/pause", {"paused": True}).json()["paused"] is True
    r = api.post("/demo/bag-night")
    assert r.status_code == 409 and r.json()["error"]["code"] == "BAG_BLOCKED"
    assert api.post("/bag/pause", {"paused": False}).json()["paused"] is False
    assert api.post("/demo/bag-night").status_code == 200


# ------------------------------------------------------------------------------------------------ el reloj del agente
LOCAL = "America/Lima"


def at(day: int, hour: int, minute: int = 0) -> datetime:
    """Hora de Lima (UTC-5) del día `day` de noviembre/diciembre de 2026, expresada en UTC."""
    return datetime(2026, 11, day, hour + 5, minute, tzinfo=UTC) if hour + 5 < 24 else datetime(2026, 11, day + 1, hour + 5 - 24, minute, tzinfo=UTC)


async def test_corre_una_vez_al_dia_a_las_3_de_la_persona_y_el_reporte_sale_a_las_8(settings, clock, prices):
    spy = Spy()
    c = make(settings, clock, prices, notifier=spy)
    space = await new_space(c)
    await _with_bag(c, space)                                                       # firmada hoy sábado 10:00 en Lima
    clock.now = at(28, 23)
    await c.bag.tick(space)
    assert c.bag.store.recent(space) == []                                         # hoy ya pasó la hora: espera a la noche
    clock.now = at(29, 2, 59)
    await c.bag.tick(space)
    assert c.bag.store.recent(space) == []
    clock.now = at(29, 3, 1)
    await c.bag.tick(space)
    assert [r.mode for r in c.bag.store.recent(space)] == ["executed"] and spy.reports == []
    clock.now = at(29, 7, 59)
    await c.bag.tick(space)
    assert spy.reports == []                                                       # el reporte es de la mañana
    clock.now = at(29, 8, 1)
    await c.bag.tick(space)
    await c.bag.tick(space)
    assert spy.reports == [EXAMPLE]                                                # una sola vez, sin repetir
    clock.now = at(29, 18)
    await c.bag.tick(space)
    assert len(spy.reports) == 1 and len(c.bag.store.recent(space)) == 1          # y esa noche ya no vuelve a correr


async def test_la_hora_se_configura_y_la_frecuencia_semanal_corre_solo_los_lunes(settings, clock, prices):
    c = make(settings, clock, prices, notifier=Spy())
    space = await new_space(c)
    await _with_bag(c, space, run_at="04:30", frequency="weekly")
    clock.now = at(29, 5)                                                          # domingo
    await c.bag.tick(space)
    clock.now = at(30, 4, 29)                                                      # lunes antes de la hora
    await c.bag.tick(space)
    assert c.bag.store.recent(space) == []
    clock.now = at(30, 4, 31)
    await c.bag.tick(space)
    assert [r.night for r in c.bag.store.recent(space)] == ["2026-11-30"]


async def test_el_reporte_que_no_pudo_salir_no_llega_dias_despues(settings, clock, prices):
    spy = Spy(chat=False)
    c = make(settings, clock, prices, notifier=spy)
    space = await new_space(c)
    await _with_bag(c, space)
    clock.now = at(29, 9)
    await c.bag.tick(space)
    assert spy.reports == [] and c.bag.store.unreported(space)                      # sin chat: espera
    spy.chat = True
    clock.now = at(29, 11)
    await c.bag.tick(space)
    assert spy.reports == [EXAMPLE]                                                 # con chat, esa misma mañana, sale


async def test_el_reporte_de_una_noche_vieja_caduca_en_vez_de_llegar_dias_despues(settings, clock, prices):
    spy = Spy(chat=False)
    c = make(settings, clock, prices, notifier=spy)
    space = await new_space(c)
    await _with_bag(c, space)
    clock.now = at(29, 9)
    await c.bag.tick(space)
    spy.chat = True
    clock.now = datetime(2026, 12, 2, 14, tzinfo=UTC)
    await c.bag.deliver_reports(space)
    assert spy.reports == [] and c.bag.store.unreported(space) == []                # caducó, no llega 3 días tarde


async def test_sin_mejora_no_hace_nada_y_no_escribe(settings, clock, prices):
    spy = Spy()
    c = make(settings, clock, prices, notifier=spy)
    space = await new_space(c)
    await _with_bag(c, space, start_vault="Fondo flexible")                        # ya está en la mejor
    clock.now = at(29, 9)
    await c.bag.tick(space)
    (run,) = c.bag.store.recent(space)
    assert run.mode == "none" and run.amount_minor == 0 and spy.reports == []
    assert c.bag.store.location(space) is None


async def test_si_no_hay_alcancias_que_leer_la_noche_queda_sin_datos_y_no_mueve(settings, clock, prices):
    spy = Spy()
    c = make(settings, clock, prices, notifier=spy)
    space = await new_space(c)
    await _with_bag(c, space)

    async def broken(_sid):
        raise RuntimeError("belo no responde")
    c.bag._vaults = broken
    clock.now = at(29, 9)
    await c.bag.tick(space)
    (run,) = c.bag.store.recent(space)
    assert run.mode == "no_data" and run.text == texts.NO_DATA and spy.reports == []


async def test_el_scheduler_corre_la_noche_de_los_espacios_que_tiene_a_la_vista(settings, clock, prices):
    spy = Spy()
    c, sched = build_container(settings, clock=clock, prices=prices, notifier=spy)
    space = await new_space(c)
    await _with_bag(c, space)
    sched._activity.touch(space, clock.now)
    clock.now = at(29, 9)
    sched._activity.touch(space, clock.now)
    await sched.tick()
    assert [r.mode for r in c.bag.store.recent(space)] == ["executed"]


# ------------------------------------------------------------------------------------------------ riesgo cambiario
async def test_el_perfil_arriesgado_avisa_del_tipo_de_cambio_en_el_reporte(settings, clock, prices, monkeypatch):
    import apoyo.api.presenter as presenter
    monkeypatch.setattr(presenter, "DEMO_VAULTS", (Vault("Viaje a Rosario", "USDC", D("2.32"), D("540")),
                                                   Vault("Soles", "PERt", D("8.10"), D("100"))))
    spy = Spy()
    c = make(settings, clock, prices, notifier=spy)
    space = await new_space(c)
    await _with_bag(c, space, profile="aggressive")
    run = await c.bag.run(space)
    assert run.mode == "executed" and run.fx_risk
    assert "riesgo de tipo de cambio" in run.text and "«Soles» (PERt, 8,10 %)" in run.text
    assert "belo te muestra el costo del cambio antes de confirmar." in run.text and RISK in run.text
    assert "sin contar el tipo de cambio" in run.text
    moderate = await new_space(c)
    await _with_bag(c, moderate, profile="moderate")
    run = await c.bag.run(moderate)
    assert run.mode == "none" and "Soles" not in run.text                          # el moderado no sale de los dólares


async def test_misma_moneda_dice_que_belo_no_publica_comision_sin_llamarla_gratis(settings, clock, prices, monkeypatch):
    import apoyo.api.presenter as presenter
    monkeypatch.setattr(presenter, "DEMO_VAULTS", (Vault("Viaje a Rosario", "USDC", D("2.32"), D("540")),
                                                   Vault("Fondo", "USDC", D("3.50"), D("120"))))
    c = make(settings, clock, prices, notifier=Spy())
    space = await new_space(c)
    await _with_bag(c, space)
    run = await c.bag.run(space)
    assert "belo no publica comisión por mover entre alcancías de la misma moneda." in run.text
    assert "gratis" not in run.text and "costo del cambio" not in run.text and RISK in run.text


# ------------------------------------------------------------------------------------------------ cuenta con belo real
@pytest.fixture
def mcp():
    return VaultsMcp()


@pytest.fixture
def c(real_settings, clock, prices, mcp):  # noqa: F811
    return make(real_settings, clock, prices, belo_mcp_reader=mcp, notifier=Spy())


async def _owner_with_bag(c, mcp, **over):
    mcp.vaults = {"vaults": [
        {"id": "v1", "details": {"name": "Viaje a Rosario"}, "balance": "540", "currencyCode": "USDC", "rate": "2.32%"},
        {"id": "v2", "details": {"name": "Fondo flexible"}, "balance": "120", "currencyCode": "USDT", "rate": "3.33%"}]}
    mcp.detail = {"v1": {"id": "v1", "balance": "540", "currencyCode": "USDC", "rate": "2.32%", "earned": {"month": "0"}},
                  "v2": {"id": "v2", "balance": "120", "currencyCode": "USDT", "rate": "3.33%", "earned": {"month": "0"}}}
    sid = await real_owner(c)
    await _with_bag(c, sid, **over)
    return sid


async def test_una_cuenta_con_belo_no_ejecuta_deja_una_propuesta_esperando_el_codigo(c, mcp, clock):
    sid = await _owner_with_bag(c, mcp)
    intents = c.ledger.conn.execute("SELECT COUNT(*) AS n FROM intents").fetchone()["n"]
    run = await c.bag.run(sid)
    assert run.mode == "proposed" and run.simulated is False
    assert run.text.startswith("Te propongo mover USD 100,00 de «Viaje a Rosario» (USDC, 2,32 %) a «Fondo flexible» "
                               "(USDT, 3,33 %): por tu perfil moderado, la mejora de 1,01 puntos lo justificaría.")
    assert run.text.endswith("Confírmalo en belo con tu código: Elo no mueve nada de tu cuenta.")
    assert c.bag.store.location(sid) is None and c.bag.store.executed(sid) == []     # nada se movió
    assert c.ledger.conn.execute("SELECT COUNT(*) AS n FROM intents").fetchone()["n"] == intents
    assert c.vault_moves is None
    j = c.bag.run_json(run)
    assert j["awaiting_code"] is True and j["status"] == "Esperando tu código en belo" and j["mode"] == "proposed"


async def test_en_una_cuenta_real_el_boton_de_la_demo_no_existe(c, mcp, clock):
    sid = await _owner_with_bag(c, mcp)
    assert c.bag.simulated(sid) is False and c.bag.mode(sid) == "proposal"


async def test_la_propuesta_idéntica_de_la_noche_siguiente_no_se_vuelve_a_avisar(c, mcp, clock):
    spy = c.notifier
    sid = await _owner_with_bag(c, mcp)
    for when in (at(29, 4), at(29, 5), at(29, 9), at(30, 4), at(30, 9)):
        clock.now = when
        link(c, sid)                                                              # el token de belo sigue vigente
        await c.bag.tick(sid)
    assert len(spy.reports) == 1 and spy.reports[0].startswith("Te propongo mover USD 100,00")
    assert [r.mode for r in c.bag.store.recent(sid)] == ["proposed", "proposed"]
    assert [c.bag.store.report_status(r.id) for r in c.bag.store.recent(sid)] == ["repeated", "sent"]


async def test_si_belo_no_da_las_alcancias_no_se_propone_nada(c, mcp, clock):
    from apoyo.belo.mcp_link import ToolFailure
    sid = await _owner_with_bag(c, mcp)
    mcp.vaults = ToolFailure()
    run = await c.bag.run(sid)
    assert run.mode == "no_data" and c.bag.store.unreported(sid) == []


async def test_una_cuenta_propia_sin_belo_no_mueve_ni_propone(c, mcp, clock):
    sid = c.ledger.create_space(kind="owner", provider="simulated", persona_key="owner", timezone=LOCAL, ip_hash=None,
                                now=c.clock())
    await c.seed_space(sid)
    c.bag.set_rule(sid, DEMO_BAG, None)
    assert c.bag.mode(sid) == "unlinked"
    run = await c.bag.run(sid)
    assert run.mode == "no_data" and run.amount_minor == 0


async def test_sin_plan_firmado_no_se_puede_fijar_la_bolsa(settings, clock, prices):
    from apoyo.bag import NoMandate
    c = make(settings, clock, prices)
    sid = c.ledger.create_space(kind="owner", provider="simulated", persona_key="owner", timezone=LOCAL, ip_hash=None,
                                now=c.clock())
    with pytest.raises(NoMandate):
        c.bag.set_rule(sid, DEMO_BAG, None)


# ------------------------------------------------------------------------------------------------ Telegram de verdad
async def test_el_reporte_llega_al_chat_vinculado_una_sola_vez(settings, clock, prices):
    c, tg, _v, _l = make_tg(settings, clock, prices)
    space = await new_space(c)
    await link_chat(c, space, LUCIA_CHAT)
    tg.sent.clear()
    await _with_bag(c, space)
    clock.now = at(29, 4)
    await c.bag.tick(space)
    clock.now = at(29, 5)
    await c.bag.tick(space)
    assert [m["text"] for m in tg.sent] == []
    clock.now = at(29, 9)
    await c.bag.tick(space)
    await c.bag.tick(space)
    bag_msgs = [m for m in tg.sent if m["chat_id"] == LUCIA_CHAT and m["text"] == EXAMPLE]
    assert len(bag_msgs) == 1


def test_los_textos_no_prometen_rendimiento():
    d = decide_bag([v("A", "USDC", "2.32"), v("B", "USDT", "3.33")], v("A", "USDC", "2.32"), 10_000, "moderate")
    for text in (texts.executed(d, "moderate"), texts.proposed(d, "moderate")):
        assert "estimado" in text and "garantiz" not in text.replace("no garantiz", "") and RISK in text
        assert "10 %" not in text and "Belo" not in text
    assert DEMO_VAULTS[0].name == "Viaje a Rosario"


# ------------------------------------------------------------------------------------------------ por capacidades
class Caps:
    """Lector con las capacidades que se le den, para ver cómo decide la bolsa según lo que la billetera declara."""

    def __init__(self, inner, caps):
        self._inner, self._caps = inner, frozenset(caps)

    def capabilities(self, _space_id):
        return self._caps

    def __getattr__(self, name):
        return getattr(self._inner, name)


def with_caps(c, caps):
    c.reader = Caps(c.reader, caps)
    c.bag._capabilities = lambda sid: c.capabilities(sid)


async def test_la_demo_ejecuta_porque_el_simulador_declara_mover_entre_alcancias(settings, clock, prices):
    from apoyo.domain import WalletCapabilities as W
    c = make(settings, clock, prices, notifier=Spy())
    space = await new_space(c)
    assert W.MOVE_BETWEEN_VAULTS in c.capabilities(space)
    await _with_bag(c, space)
    assert (await c.bag.run(space)).mode == "executed"


async def test_sin_mover_entre_alcancias_la_bolsa_queda_en_propuesta_incluso_en_la_demo(settings, clock, prices):
    from apoyo.domain import READ_CAPABILITIES
    c = make(settings, clock, prices, notifier=Spy())
    space = await new_space(c)
    with_caps(c, READ_CAPABILITIES)
    await _with_bag(c, space)
    run = await c.bag.run(space)
    assert run.mode == "proposed" and c.bag.store.executed(space) == [] and c.bag.store.location(space) is None
    assert c.bag.mode(space) == "unlinked"          # una demo no tiene vínculo real: solo se propone


@pytest.mark.parametrize("missing", ["read_vaults", "read_vault_yields"])
async def test_sin_leer_alcancias_y_tasas_no_analiza_ni_propone(settings, clock, prices, missing):
    from apoyo.domain import READ_CAPABILITIES, WalletCapabilities as W
    c = make(settings, clock, prices, notifier=Spy())
    space = await new_space(c)
    with_caps(c, READ_CAPABILITIES - {W(missing)})
    await _with_bag(c, space)
    run = await c.bag.run(space)
    assert run.mode == "no_data" and run.text == texts.NO_PERMISSION and run.amount_minor == 0
    assert c.bag.store.unreported(space) == []
