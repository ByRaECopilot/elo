"""Agente/LLM (con fakes) y precios sin red."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from apoyo.agent import DraftModel, choose_option, draft_mandate
from apoyo.app import create_app
from apoyo.config import Settings
from apoyo.domain import Money
from apoyo.domain.types import PlanMenu, PlanOption
from apoyo.ledger import Ledger
from apoyo.llm import DeepSeekClient, DisabledLLM, LlmResult, build_llm
from apoyo.prices import BeloPublicPriceFeed, FixedPriceFeed

from .conftest import ORIGIN, Api


# ---------------------------------------------------------------- el modelo solo ve el texto de la persona
class RecordingLLM:
    def __init__(self, value=None, outcome="ok") -> None:
        self.prompts: list[tuple[str, str]] = []
        self.value, self.outcome = value, outcome

    async def complete_json(self, *, purpose, space_id, system, user, schema, timeout_s):
        self.prompts.append((system, user))
        return LlmResult(self.outcome == "ok", self.value, self.outcome, "call-1")

    def status(self):
        return "ok"


def test_el_motor_completo_nunca_llama_al_modelo(settings, clock, prices):
    llm = RecordingLLM()
    app = create_app(settings, clock=clock, prices=prices, llm=llm)
    with TestClient(app, base_url=ORIGIN) as client:
        api = Api(client)
        api.login()
        api.get("/summary")
        api.get("/state")
    assert llm.prompts == []        # en el núcleo el modelo solo entra por /mandate/draft


def test_el_borrador_solo_envia_el_texto_de_la_persona(settings, clock, prices):
    value = DraftModel.model_validate({
        "obligations": [{"label": "Alquiler", "pay_amount": 1800, "pay_currency": "PEN", "due_day": 5}],
        "support": [{"beneficiary_name": "Mamá", "purpose": "luz y gas", "pay_amount": 90000, "pay_currency": "ARS"}],
        "support_cap_percent": 15, "savings_goal_name": "Viaje a Rosario", "savings_percent": 30})
    llm = RecordingLLM(value)
    app = create_app(settings, clock=clock, prices=prices, llm=llm)
    with TestClient(app, base_url=ORIGIN) as client:
        api = Api(client)
        api.login()
        r = api.post("/mandate/draft", {"text": "pago mi alquiler de S/ 1800 y apoyo a mi mamá hasta 15 %, ahorro 30 %"})
    assert r.status_code == 200
    body = r.json()
    assert body["rules"]["obligations"] == [{"key": "alquiler", "label": "Alquiler", "pay_amount_minor": 180_000,
                                             "pay_currency": "PEN", "due_day": 5}]
    assert body["rules"]["support_cap_income_bps"] == 1500 and body["rules"]["savings"]["surplus_bps"] == 3000
    assert "obligations[0].destination_id" in body["missing"] and "support[0].beneficiary_id" in body["missing"]
    assert "destination_id" not in json.dumps(body["rules"]) and "beneficiary_id" not in json.dumps(body["rules"])
    assert len(llm.prompts) == 1
    system, user = llm.prompts[0]
    assert "pago mi alquiler" in user


async def test_borrador_con_modelo_caido_devuelve_none():
    assert await draft_mandate(RecordingLLM(None, "error"), "algo") is None
    assert await draft_mandate(DisabledLLM(), "algo") is None


# ---------------------------------------------------------------- agente: decide el código, no el modelo
def _opt(key, safe=False):
    return PlanOption(key, safe, (), Money(0, "USD"))


def test_choose_option_es_determinista_y_elige_la_segura_ante_faltante():
    one = choose_option(PlanMenu((_opt("as_mandated"),), 0, Money(1, "USD")))
    assert (one.option_key, one.chosen_by, one.reason_code) == ("as_mandated", "single_option", "AS_MANDATED")
    three = PlanMenu((_opt("support_prorata", True), _opt("support_by_priority"), _opt("support_hold")), 0,
                     Money(1, "USD"))
    ch = choose_option(three)
    assert (ch.option_key, ch.chosen_by, ch.reason_code) == ("support_prorata", "safe_default", "SUPPORT_TRIMMED")
    with pytest.raises(ValueError):
        choose_option(PlanMenu((_opt("support_prorata"), _opt("support_hold")), 0, Money(1, "USD")))


# ---------------------------------------------------------------- cliente DeepSeek con un cliente OpenAI falso
class _Msg:
    def __init__(self, content):
        self.message = type("M", (), {"content": content})()


class FakeOpenAI:
    def __init__(self, behaviour):
        self.behaviour, self.calls = behaviour, 0
        self.chat = type("C", (), {"completions": self})()

    async def create(self, **kw):
        self.calls += 1
        out = self.behaviour(kw)
        if asyncio.iscoroutine(out):
            out = await out
        return type("R", (), {"choices": [_Msg(out)]})()


class Pick(BaseModel):
    model_config = {"extra": "forbid"}
    option_key: str


async def _call(client, schema=Pick, space="s1"):
    return await client.complete_json(purpose="choose_option", space_id=space, system="s", user="u", schema=schema,
                                      timeout_s=0.2)


async def test_deepseek_ok_invalid_error_timeout_y_presupuesto():
    s = Settings()
    ok = DeepSeekClient(s, "k", FakeOpenAI(lambda kw: '{"option_key": "x"}'))
    r = await _call(ok)
    assert r.ok and r.value.option_key == "x" and ok.status() == "ok"

    extra = DeepSeekClient(s, "k", FakeOpenAI(lambda kw: '{"option_key": "x", "monto": 999999}'))
    r = await _call(extra)                       # campos de más (montos): se descarta
    assert (r.ok, r.outcome) == (False, "invalid_output") and extra.status() == "degraded"
    assert (await _call(DeepSeekClient(s, "k", FakeOpenAI(lambda kw: "no es json")))).outcome == "invalid_output"

    def boom(kw):
        raise ConnectionError("x")

    err = DeepSeekClient(s, "k", FakeOpenAI(boom))
    assert (await _call(err)).outcome == "error"

    async def slow(kw):
        await asyncio.sleep(5)

    assert (await _call(DeepSeekClient(s, "k", FakeOpenAI(slow)))).outcome == "timeout"

    capped = DeepSeekClient(replace(s, llm_space_daily_call_cap=2), "k", FakeOpenAI(lambda kw: '{"option_key":"a"}'))
    assert [(await _call(capped)).outcome for _ in range(3)] == ["ok", "ok", "budget_exceeded"]
    assert (await _call(capped, space="otro")).outcome == "ok"
    glob = DeepSeekClient(replace(s, llm_daily_call_cap=1), "k", FakeOpenAI(lambda kw: '{"option_key":"a"}'))
    assert [(await _call(glob, space=f"s{i}")).outcome for i in range(2)] == ["ok", "budget_exceeded"]


async def test_deepseek_usa_json_object_y_la_key_no_aparece_en_los_resultados():
    fake = FakeOpenAI(lambda kw: '{"option_key":"a"}')
    seen = {}
    orig = fake.behaviour
    fake.behaviour = lambda kw: (seen.update(kw), orig(kw))[1]
    r = await _call(DeepSeekClient(Settings(), "sk-secreta-123", fake))
    assert seen["response_format"] == {"type": "json_object"} and seen["model"] == "deepseek-chat"
    assert "sk-secreta-123" not in repr(r)


def test_sin_key_o_deshabilitado_el_cliente_es_disabled(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert isinstance(build_llm(Settings()), DisabledLLM)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    assert isinstance(build_llm(Settings()), DeepSeekClient)
    assert isinstance(build_llm(Settings(llm_enabled=False)), DisabledLLM)
    r = asyncio.run(DisabledLLM().complete_json(purpose="phrase", space_id=None, system="", user="", schema=Pick,
                                                timeout_s=1))
    assert (r.ok, r.outcome) == (False, "disabled")


# ---------------------------------------------------------------- precios (sin red)
NOW = datetime(2026, 11, 28, 14, 0, tzinfo=UTC)
PAYLOAD = [{"pairCode": "BTC/ARS", "bid": "1", "ask": "2"},
           {"pairCode": "USDT/ARS", "bid": "1728.9999999999999998", "ask": "1749.9999999999999998",
            "spread": "1.2000000000000000001"}]


class Store:
    def __init__(self):
        self.rows = []

    def insert_quote(self, rec):
        self.rows.append(rec)

    def latest_ok_quote(self, pair):
        oks = [r for r in self.rows if r.status == "ok" and r.pair_code == pair]
        return oks[-1] if oks else None


def feed(payload=PAYLOAD, settings=None, clock=None, store=None, delay=0.0, fail=False):
    async def get(url, timeout):
        if delay:
            await asyncio.sleep(delay)
        if fail:
            raise ConnectionError("sin red")
        return payload

    now = {"t": NOW}
    f = BeloPublicPriceFeed(settings or Settings(), lambda: now["t"], store, get)
    return f, now


async def test_precio_real_se_toma_del_bid_como_decimal_y_se_persiste():
    store = Store()
    f, now = feed(store=store)
    res = await f.usd_rate("ARS", NOW)
    assert (res.status, res.source, res.pair_code) == ("ok", "belo_public_api", "USDT/ARS")
    assert res.rate == Decimal("1728.9999999999999998")        # sin float en el camino
    assert store.rows[0].bid == "1728.9999999999999998" and f.status(NOW) == "ok"


async def test_cotizacion_vieja_se_marca_de_respaldo_y_mas_vieja_usa_el_fijo():
    f, now = feed()
    await f.usd_rate("ARS", NOW)
    f._last_attempt = NOW + timedelta(hours=100)               # no refrescar: probamos solo la edad
    res = await f.usd_rate("ARS", NOW + timedelta(seconds=301))
    assert res.source == "belo_public_api_fallback" and res.rate == Decimal("1728.9999999999999998")
    res = await f.usd_rate("ARS", NOW + timedelta(hours=25))
    assert res.source == "static_fallback" and res.rate == Decimal("1750") and res.quote_id is None


async def test_si_falla_o_tarda_se_usa_el_respaldo_fijo_y_nunca_lanza():
    store = Store()
    f, _ = feed(fail=True, store=store)
    res = await f.usd_rate("ARS", NOW)
    assert (res.status, res.rate, res.source) == ("ok", Decimal("1750"), "static_fallback")
    assert store.rows[0].status == "error" and store.rows[0].error_type == "ConnectionError"
    slow, _ = feed(delay=10, settings=replace(Settings(), price_timeout_s=0.05))
    res = await slow.usd_rate("ARS", NOW)
    assert res.rate == Decimal("1750") and slow.status(NOW) == "error"


async def test_sin_respaldo_configurado_es_fail_closed():
    f, _ = feed(fail=True, settings=replace(Settings(), ars_static_fallback_rate=None))
    assert (await f.usd_rate("ARS", NOW)).status == "unavailable"
    garbage, _ = feed(payload=[{"pairCode": "USDT/ARS", "bid": "abc", "ask": "1"}],
                      settings=replace(Settings(), ars_static_fallback_rate=None))
    assert (await garbage.usd_rate("ARS", NOW)).status == "unavailable"     # un objeto sin bid/ask parseable se descarta


async def test_tasas_simuladas_fijas():
    f, _ = feed(fail=True)
    pen = await f.usd_rate("PEN", NOW)
    assert (pen.rate, pen.source) == (Decimal("3.75"), "simulated_fixed")
    assert (await f.usd_rate("USDT", NOW)).rate == Decimal(1)
    assert (await f.usd_rate("EUR", NOW)).status == "unavailable"


async def test_fixed_feed_sin_ars_no_cotiza():
    assert (await FixedPriceFeed(ars=None).usd_rate("ARS", NOW)).status == "unavailable"


def test_el_registro_guarda_cotizaciones_sin_float(tmp_path):
    L = Ledger(str(tmp_path / "q.sqlite"))
    from apoyo.domain import QuoteRecord

    L.insert_quote(QuoteRecord("q", "USDT/ARS", "1728.9999999999999998", "1749.9999999999999998", None, "ok", None, NOW))
    assert L.latest_ok_quote("USDT/ARS").bid == "1728.9999999999999998"


# ---------------------------------------------------------------- pentest 2026-11-28 · M-2 (presupuesto global agotable)
def _kinds(table):
    """`space_info` falso: id de espacio -> (tipo, hash de la IP que lo creó)."""
    return lambda space_id: table.get(space_id)


async def test_el_cupo_diario_por_ip_corta_a_los_espacios_demo_de_una_misma_ip_pero_no_a_otra():
    s = replace(Settings(), llm_demo_ip_daily_call_cap=3, llm_space_daily_call_cap=40)
    table = {f"d{i}": ("demo", "ip-atacante") for i in range(5)} | {"otra": ("demo", "ip-jurado")}
    client = DeepSeekClient(s, "k", FakeOpenAI(lambda kw: '{"option_key":"a"}'), space_info=_kinds(table))
    got = [(await _call(client, space=f"d{i}")).outcome for i in range(5)]        # cada espacio con su propio cupo
    assert got == ["ok", "ok", "ok", "budget_exceeded", "budget_exceeded"]
    assert (await _call(client, space="otra")).outcome == "ok"


async def test_la_demo_no_puede_consumir_la_reserva_del_cupo_global_de_los_owner():
    s = replace(Settings(), llm_daily_call_cap=10, llm_owner_reserve=4, llm_demo_ip_daily_call_cap=1000,
                llm_space_daily_call_cap=1000)
    table = {f"d{i}": ("demo", f"ip{i}") for i in range(20)} | {"o1": ("owner", None)}
    client = DeepSeekClient(s, "k", FakeOpenAI(lambda kw: '{"option_key":"a"}'), space_info=_kinds(table))
    demo = [(await _call(client, space=f"d{i}")).outcome for i in range(10)]
    assert demo == ["ok"] * 6 + ["budget_exceeded"] * 4                              # 10 - 4 reservados
    assert [(await _call(client, space="o1")).outcome for _ in range(5)] == ["ok"] * 4 + ["budget_exceeded"]


async def test_un_espacio_desconocido_cuenta_como_demo():
    s = replace(Settings(), llm_daily_call_cap=2, llm_owner_reserve=2)
    client = DeepSeekClient(s, "k", FakeOpenAI(lambda kw: '{"option_key":"a"}'), space_info=_kinds({}))
    assert (await _call(client, space="fantasma")).outcome == "budget_exceeded"


async def test_la_composicion_conecta_el_presupuesto_con_el_tipo_y_la_ip_del_espacio(settings, clock, prices):
    from .helpers import make, new_space

    client = DeepSeekClient(settings, "k", FakeOpenAI(lambda kw: '{"option_key":"a"}'))
    c = make(settings, clock, prices, llm=client)
    demo, owner = await new_space(c), await new_space(c, kind="owner")
    assert client.space_info(owner) == ("owner", None)
    assert client.space_info(demo)[0] == "demo" and client.space_info("no-existe") is None
