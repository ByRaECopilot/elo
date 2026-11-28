"""F-07: kill switch al decidir, arranque seguro, respaldo de precio y montos > 0."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from apoyo.app import build_container
from apoyo.belo import SimulatedBelo
from apoyo.config import DEFAULT_SESSION_SALT, ConfigError, Settings
from apoyo.prices import BeloPublicPriceFeed

from .conftest import demo_cut
from .helpers import make, new_space, run_income
from .test_api_security import _rules_json


# ---------------------------------------------------------------- (b) kill switch al decidir
def _approval_of_tomas(api, app, clock):
    api.two_collections()
    return demo_cut(api, app, clock)["intents"][3]["approval"]["id"]


def test_decidir_con_kill_switch_responde_como_pausa_sin_escribir_ni_gastar(app, api, settings, clock):
    approval = _approval_of_tomas(api, app, clock)
    kill = settings.kill_switch_file
    open(kill, "w").write("1")
    try:
        for decision in ("approve", "reject"):
            r = api.post(f"/approvals/{approval}/decision", {"decision": decision})
            assert r.status_code == 409 and r.json()["error"]["code"] == "AGENT_PAUSED"
        c = app.state.container
        assert c.ledger.conn.execute("SELECT COUNT(*) FROM approval_decisions").fetchone()[0] == 0
    finally:
        import os
        os.remove(kill)
    # sonda negativa: sin kill switch la misma aprobación sigue viva y ejecuta
    r = api.post(f"/approvals/{approval}/decision", {"decision": "approve"})
    assert r.status_code == 200 and r.json()["status"] == "executed"


# ---------------------------------------------------------------- (c) SESSION_SALT en prod
def test_prod_sin_session_salt_no_arranca(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.delenv("SESSION_SALT", raising=False)
    with pytest.raises(ConfigError, match="SESSION_SALT"):
        Settings.from_env()


@pytest.mark.parametrize("value", [DEFAULT_SESSION_SALT, "", "   "])
def test_prod_con_salt_por_defecto_o_vacio_no_arranca(monkeypatch, value):
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("SESSION_SALT", value)
    with pytest.raises(ConfigError, match="SESSION_SALT"):
        Settings.from_env()


def test_sondas_negativas_prod_con_salt_propio_y_dev_sin_salt_arrancan(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("SESSION_SALT", "x" * 64)
    assert Settings.from_env().session_salt == "x" * 64
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.delenv("SESSION_SALT", raising=False)
    assert Settings.from_env().session_salt == DEFAULT_SESSION_SALT


def test_create_app_en_prod_con_salt_por_defecto_tampoco_arranca(tmp_path):
    from apoyo.app import create_app

    s = Settings(app_env="prod", db_path=str(tmp_path / "a.sqlite"), sim_db_path=str(tmp_path / "s.sqlite"),
                 kill_switch_file=str(tmp_path / "K"), scheduler_enabled=False, llm_enabled=False)
    with pytest.raises(ConfigError):
        create_app(s)


# ---------------------------------------------------------------- (d) respaldo de precio fijo
NOW_P = datetime(2026, 11, 28, 14, 0, tzinfo=UTC)


async def _dead_feed(settings: Settings) -> BeloPublicPriceFeed:
    async def get(url, timeout):
        raise ConnectionError("sin red")

    return BeloPublicPriceFeed(settings, lambda: NOW_P, None, get)


async def test_respaldo_fijo_tiene_fuente_propia():
    res = await (await _dead_feed(Settings())).usd_rate("ARS", NOW_P)
    assert (res.status, res.rate, res.source) == ("ok", Decimal("1750"), "static_fallback")
    assert res.pair_code is None and res.quote_id is None


def test_variable_de_entorno_apaga_el_respaldo(monkeypatch):
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("PRICE_STATIC_FALLBACK", "off")
    assert Settings.from_env().ars_static_fallback_rate is None
    monkeypatch.setenv("PRICE_STATIC_FALLBACK", "on")
    assert Settings.from_env().ars_static_fallback_rate == Decimal("1750")
    monkeypatch.delenv("PRICE_STATIC_FALLBACK")
    assert Settings.from_env().ars_static_fallback_rate == Decimal("1750")


async def test_apagado_el_respaldo_es_fail_closed():
    s = replace(Settings(), ars_static_fallback_rate=None)
    assert (await (await _dead_feed(s)).usd_rate("ARS", NOW_P)).status == "unavailable"


class _McpReader:
    """Lector que dice ser el proveedor real: delega en el simulado solo para poder construir el contenedor."""

    provider = "mcp"

    def __init__(self, inner) -> None:
        self.inner = inner

    async def list_movements(self, space_id, since):
        return await self.inner.list_movements(space_id, since)

    async def get_balances(self, space_id):
        return await self.inner.get_balances(space_id)


def test_con_proveedor_distinto_de_simulated_el_respaldo_se_apaga_solo(settings, clock):
    belo = SimulatedBelo(settings.sim_db_path, clock)
    c, _ = build_container(settings, clock=clock, belo=belo, reader=_McpReader(belo))
    assert c.prices.settings.ars_static_fallback_rate is None
    # sonda negativa: con el simulado sigue activo
    ok, _ = build_container(replace(settings, db_path=settings.db_path + "2"), clock=clock,
                            belo=SimulatedBelo(settings.sim_db_path, clock))
    assert ok.prices.settings.ars_static_fallback_rate == Decimal("1750")


async def test_la_explicacion_dice_que_es_tasa_de_respaldo_fija(settings, clock):
    from apoyo.api.presenter import Presenter

    s = replace(settings)
    c = make(s, clock, await _dead_feed(s))
    sid = await new_space(c)
    await run_income(c, sid)
    rows = [r for r in c.ledger.intents_with_status(sid, clock()) if r["fx_source"]]
    sources = {r["fx_source"] for r in rows if r["pay_currency"] == "ARS"}
    assert sources == {"static_fallback"}
    ids = [r["id"] for r in rows if r["pay_currency"] == "ARS"]
    out = await Presenter(c).intents_json(ids, sid)
    for i in out:
        assert i["fx"]["source"] == "static_fallback" and i["fx"]["pair_code"] is None
        if i["status"] == "executed":
            assert "tasa fija de ejemplo, no es de Belo" in i["explanation"]["text"]


# ---------------------------------------------------------------- (e) montos del mandato > 0
@pytest.mark.parametrize("path,mutate", [
    ("expected_monthly_income_minor", lambda r: r.update(expected_monthly_income_minor=0)),
    ("buffer_target_minor", lambda r: r.update(buffer_target_minor=-1)),
    ("approval_threshold_minor", lambda r: r.update(approval_threshold_minor=0)),
    ("per_move_cap_minor", lambda r: r.update(per_move_cap_minor=-5)),
    ("savings.goal_target_minor", lambda r: r["savings"].update(goal_target_minor=0)),
    ("obligations.0.pay_amount_minor", lambda r: r["obligations"][0].update(pay_amount_minor=-100)),
    ("support.1.pay_amount_minor", lambda r: r["support"][1].update(pay_amount_minor=0)),
])
def test_montos_del_mandato_deben_ser_positivos(api, path, mutate):
    version, rules = _rules_json(api)
    mutate(rules)
    r = api.post("/mandate", {"base_version": version, "rules": rules, "acknowledged_warnings": []})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    details = r.json()["error"]["details"]
    assert {"path": f"rules.{path}", "code": "greater_than"} in details
    assert api.get("/mandate").json()["mandate"]["version"] == version       # no se firmó nada


def test_sonda_negativa_el_mandato_valido_sigue_firmando(api):
    version, rules = _rules_json(api)
    r = api.post("/mandate", {"base_version": version, "rules": rules, "acknowledged_warnings": []})
    assert r.status_code == 200


# ---------------------------------------------------------------- D1: tope de apoyo antes del primer ingreso
def test_el_tope_de_apoyo_sale_del_mandato_antes_del_primer_corte_del_mes(api):
    month = api.get("/state").json()["month"]
    assert month["collected"]["display"] == "USD 0,00"
    assert month["support_cap"]["display"] == "USD 300,00"       # 15 % de USD 2.000 esperados


def test_sonda_negativa_con_un_corte_el_tope_es_el_de_lo_cobrado_y_repartido(app, api, clock):
    api.collect(amount=100_000)                                   # USD 1.000 reales < USD 2.000 esperados
    assert api.get("/state").json()["month"]["support_cap"]["display"] == "USD 300,00"      # aún sin repartir
    demo_cut(api, app, clock)
    month = api.get("/state").json()["month"]
    assert month["collected"]["display"] == "USD 1.000,00" and month["support_cap"]["display"] == "USD 150,00"
