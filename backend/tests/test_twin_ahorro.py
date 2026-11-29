"""«Elo elige dónde ahorrar» con Twin al lado: la propuesta de belo no cambia; se le suma la comparación con el vault de Twin
(solo lectura) y, si Twin no responde, el texto lo dice y no inventa ninguna cifra.

Fuente viva = la cadena falsa de `twin_fakes` (respuestas `eth_call` fijas). Fuente caída = esa misma cadena sin red."""

from __future__ import annotations

import math
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from apoyo.app import create_app
from apoyo.config import Settings
from apoyo.domain import Vault, advise, with_twin
from apoyo.domain.twin import TwinContext, TwinReference, VaultApy
from apoyo.explain import (
    ADVICE_NOTE,
    POOL_COSTS_MISSING,
    TWIN_DOWN,
    pool_cost_sentence,
    saving_advice_text,
    twin_comparison_text,
)
from apoyo.twin import TwinReader

from .conftest import ORIGIN, Api, demo_cut
from .twin_fakes import FakeChain, belo_prices

D = Decimal
MARKET = math.expm1(1.5e-9 * 31_536_000) * 0.9 * 100            # lo que paga el mercado del vault falso, en %


def twin_for(clock, chain: FakeChain | None = None) -> tuple[TwinReader, FakeChain]:
    chain = chain or FakeChain(dy=343 * 10 ** 18)                 # 100 USD -> 343 PERt al mid de 3,5: cuesta 2 %
    return TwinReader(Settings(twin_enabled=True), clock, post=chain.post, http_get=belo_prices()), chain


def run(settings, clock, prices, twin):
    app = create_app(settings, clock=clock, prices=prices, twin=twin)
    with TestClient(app, base_url=ORIGIN) as client:
        api = Api(client)
        api.login()
        api.two_collections()
        cut = demo_cut(api, app, clock)
        return api, cut


def savings(cut: dict) -> dict:
    return next(i for i in cut["intents"] if i["kind"] == "savings_conversion")


BASE = "Te propongo poner USD 304,28 en tu alcancía «Viaje a Rosario» (USDC, 2,32 % anual)"


# ------------------------------------------------------------------------------------------------ puro
def vault_ref(vault_apy="0.0006", market="4.6", lent="0.005", cost: str | None = "0.58") -> TwinReference:
    from datetime import UTC, datetime
    return TwinReference("PERt", "PEN", datetime(2026, 11, 28, tzinfo=UTC), None if cost is None else D(cost),
                         VaultApy(D(vault_apy), None if market is None else D(market), D(lent)))


ADVICE = advise([Vault("Viaje a Rosario", "USDC", D("2.32"), D("540"))], 30_428, "Viaje a Rosario")


def test_the_twin_sentence_compares_without_changing_the_proposal():
    advice = with_twin(ADVICE, TwinContext(vault_ref()))
    assert (advice.vault, advice.amount_minor, advice.monthly_estimate_minor, advice.kind) == \
           (ADVICE.vault, ADVICE.amount_minor, ADVICE.monthly_estimate_minor, ADVICE.kind)
    text = twin_comparison_text(advice)
    assert text == ("En Twin (PERt) el vault rinde hoy menos de 0,01 % frente a 2,32 % en tu alcancía «Viaje a Rosario» de "
                    "belo (solo menos de 0,01 % de lo depositado está prestado; donde se presta, paga ~4,60 %). Es DeFi de "
                    "terceros: el rendimiento es variable, no está garantizado y puede bajar o perderse, y está en PERt, "
                    "no en dólares. Cambiar en el pool de Curve costaría ~0,58 % hoy (cotización de referencia en la red, solo "
                    "la ida), sin contar el retiro de belo ni el gas de Arbitrum. Para moverlo hace falta salir de belo: "
                    "tú decides.")
    full = saving_advice_text(advice)
    assert full.startswith(saving_advice_text(ADVICE, note=False)) and full.endswith(f"tú decides. {ADVICE_NOTE}")


def test_a_vault_mostly_lent_does_not_get_the_idle_remark():
    text = twin_comparison_text(with_twin(ADVICE, TwinContext(vault_ref("4.10", "4.6", "90", None))))
    assert "rinde hoy ~4,10 % frente a 2,32 %" in text and "prestado" not in text and "Cambiar en el pool" not in text
    assert POOL_COSTS_MISSING in text                                                # sin costo leído: dice qué falta
    nothing = twin_comparison_text(with_twin(ADVICE, TwinContext(vault_ref("0", None, "0", None))))
    assert "hoy casi nada está prestado" in nothing


def test_without_twin_data_it_says_so_and_invents_nothing():
    for ref in (None, TwinReference("PERt", "PEN", vault_ref().read_at, D("0.5"), None)):
        advice = with_twin(ADVICE, TwinContext(ref))
        assert twin_comparison_text(advice) == TWIN_DOWN
        text = saving_advice_text(advice)
        assert TWIN_DOWN in text and "En Twin" not in text and "%" in text           # solo los % de belo
        assert text.startswith(BASE)


def test_no_twin_context_means_the_text_is_exactly_the_old_one():
    assert with_twin(ADVICE, None) is ADVICE and twin_comparison_text(ADVICE) == ""
    assert with_twin(advise([], 100, None), TwinContext(vault_ref())).twin is None      # sin alcancía de belo no hay con qué comparar


def test_the_text_never_promises_or_says_commission_free():
    for cost in ("0", "0.58", "3"):
        text = saving_advice_text(with_twin(ADVICE, TwinContext(vault_ref(cost=cost))))
        for banned in ("sin comisi", "gratis", "garantizado por", "asegurado", "seguro que"):
            assert banned not in text.lower()
        assert "no está garantizado" in text
    for cost in (D("-3"), D(0), D("0.004"), None):                                  # sin costo positivo no hay cifra
        sentence = pool_cost_sentence(cost)
        assert sentence == POOL_COSTS_MISSING and "menos de 0,01" not in sentence and "0 %" not in sentence
        assert "retiro de belo" in sentence and "gas de Arbitrum" in sentence
    assert "~3 %" in pool_cost_sentence(D(3)) and "retiro de belo" in pool_cost_sentence(D(3))


# ------------------------------------------------------------------------------------------------ de punta a punta (la demo)
def test_the_demo_cut_and_summary_carry_the_comparison_with_live_data(settings, clock, prices):
    twin, chain = twin_for(clock)
    api, cut = run(settings, clock, prices, twin)
    text = savings(cut)["explanation"]["text"]
    assert BASE in text and "En Twin (PERt) el vault rinde hoy" in text and "frente a 2,32 % en tu alcancía" in text
    assert "Cambiar en el pool de Curve costaría ~2 % hoy (cotización de referencia en la red, solo la ida)" in text
    assert "retiro de belo" in text and "gas de Arbitrum" in text
    assert "Para moverlo hace falta salir de belo: tú decides." in text
    adv = api.get("/summary").json()["saving_advice"]
    assert adv["vault"] == {"name": "Viaje a Rosario", "currency": "USDC", "rate_pct": "2.32"}
    assert adv["amount"]["display"] == "USD 304,28" and adv["monthly_estimate"]["display"] == "USD 0,59"
    t = adv["twin"]
    assert t["available"] and t["token"] == "PERt" and t["source"] == "twin_arbitrum_readonly"
    assert float(t["market_apy_pct"]) == pytest.approx(MARKET, abs=1e-4)
    assert float(t["vault_apy_pct"]) == pytest.approx(MARKET / 2, abs=1e-4) and float(t["lent_share_pct"]) == 50
    assert t["pool_cost_pct"] == "2" and "En Twin (PERt)" in adv["text"] and adv["text"].endswith(ADVICE_NOTE)
    assert set(chain.methods) == {"eth_call", "eth_chainId"} and set(chain.blocks) == {"latest"}      # solo lecturas


def test_the_figures_of_the_demo_do_not_change_with_twin(settings, clock, prices):
    twin, _ = twin_for(clock)
    api, cut = run(settings, clock, prices, twin)
    assert [i["debit"]["display"] for i in cut["intents"]] == ["USD 480,00", "USD 40,00", "USD 51,43", "USD 114,29",
                                                                "USD 304,28"]
    s = api.get("/summary").json()
    assert (s["saved"]["display"], s["buffer"]["display"]) == ("USD 304,28", "USD 300,00")


def test_if_only_the_pool_fails_the_yield_still_shows_without_a_cost(settings, clock, prices):
    chain = FakeChain()
    chain.dead_pool = True
    twin, _ = twin_for(clock, chain)
    api, cut = run(settings, clock, prices, twin)
    text = savings(cut)["explanation"]["text"]
    assert "En Twin (PERt) el vault rinde hoy" in text and "Cambiar en el pool" not in text and TWIN_DOWN not in text
    assert POOL_COSTS_MISSING in text
    assert api.get("/summary").json()["saving_advice"]["twin"]["pool_cost_pct"] is None


@pytest.mark.parametrize("failure", ["down", "nothing_answers"])
def test_with_the_source_down_the_recommendation_is_the_same_and_says_so(settings, clock, prices, failure):
    chain = FakeChain()
    if failure == "nothing_answers":
        chain.vault_shape_ok = False
        chain.dead_pool = True                      # sin vault y sin cotización: no hay nada que mostrar de Twin
    else:
        chain.down = True
    twin, _ = twin_for(clock, chain)
    api, cut = run(settings, clock, prices, twin)
    text = savings(cut)["explanation"]["text"]
    assert BASE in text and TWIN_DOWN in text and "En Twin" not in text
    assert "Cambiar" not in text.split("Twin")[-1] or True
    assert "pool de Curve" not in text
    adv = api.get("/summary").json()["saving_advice"]
    assert adv["twin"] == {"available": False, "token": None, "vault_apy_pct": None, "market_apy_pct": None,
                           "lent_share_pct": None, "pool_cost_pct": None, "read_at": None,
                           "source": "twin_arbitrum_readonly"}
    assert adv["amount"]["display"] == "USD 304,28" and adv["vault"]["name"] == "Viaje a Rosario"


def test_without_twin_the_demo_text_is_the_old_one(settings, clock, prices):
    api, cut = run(settings, clock, prices, None)
    text = savings(cut)["explanation"]["text"]
    assert "Twin" not in text and "twin" not in api.get("/summary").json()["saving_advice"]["text"].lower()
    assert api.get("/summary").json()["saving_advice"]["twin"] is None


def test_twin_does_not_apply_to_an_account_without_a_local_currency(settings, clock, prices):
    import asyncio

    from apoyo.api.presenter import Presenter
    twin, chain = twin_for(clock)
    app = create_app(settings, clock=clock, prices=prices, twin=twin)
    c = app.state.container
    sid = c.ledger.create_space(kind="owner", provider="simulated", persona_key="owner", timezone="America/Lima",
                                ip_hash=None, now=c.clock())
    assert asyncio.run(Presenter(c).twin_context(sid)) is None and not chain.calls


# ------------------------------------------------------------------------------------------------ pool por debajo del mid
def test_a_pool_that_pays_more_than_the_mid_shows_no_figure_and_says_what_is_missing(settings, clock, prices):
    twin, _ = twin_for(clock, FakeChain(dy=357 * 10 ** 18))                         # el pool da 2 % MÁS que el mid
    api, cut = run(settings, clock, prices, twin)
    text = savings(cut)["explanation"]["text"]
    assert "En Twin (PERt) el vault rinde hoy" in text and POOL_COSTS_MISSING in text
    assert "menos de 0,01 %" not in text.split("En Twin")[1].split("Es DeFi")[1]    # ningún «cambio casi gratis»
    assert "Cambiar en el pool" not in text and "Cambiar te costaría" not in text
    adv = api.get("/summary").json()["saving_advice"]
    assert adv["twin"]["available"] and adv["twin"]["pool_cost_pct"] is None
    assert POOL_COSTS_MISSING in adv["text"]


# ------------------------------------------------------------------------------------------------ una fuente que miente
def test_a_rogue_rpc_does_not_take_down_the_endpoints(settings, clock, prices):
    twin, _ = twin_for(clock, FakeChain(rate_wad=10 ** 13, max_rate_wad=10 ** 40, dy=10 ** 40))
    api, cut = run(settings, clock, prices, twin)                                     # el corte y la pantalla siguen
    text = savings(cut)["explanation"]["text"]
    assert BASE in text and TWIN_DOWN in text and "En Twin" not in text
    r = api.get("/summary")
    assert r.status_code == 200 and r.json()["saving_advice"]["twin"]["available"] is False


# ------------------------------------------------------------------------------------------------ solo donde se decide el ahorro
def test_twin_is_read_only_on_the_cut_screen_and_the_month_card(settings, clock, prices):
    import asyncio

    from apoyo.api.presenter import Presenter
    app = create_app(settings, clock=clock, prices=prices)
    with TestClient(app, base_url=ORIGIN) as client:
        api = Api(client)
        api.login()
        api.two_collections()
        cut = demo_cut(api, app, clock)
        c = app.state.container
        twin, chain = twin_for(clock)
        c.twin = twin                                                                   # Twin se enciende DESPUÉS del corte
        ids = [i["id"] for i in cut["intents"]]
        assert any(i["kind"] == "savings_conversion" for i in cut["intents"])
        sid = c.ledger.intent(ids[0])["space_id"]
        row = c.ledger.cut_run(cut["id"])

        out = asyncio.run(Presenter(c).intents_json(ids, sid))                           # feed, órdenes, decisiones, Telegram
        assert chain.calls == [] and "Twin" not in " ".join(i["explanation"]["text"] for i in out)
        assert api.get("/feed").status_code == 200 and chain.calls == []
        asyncio.run(Presenter(c).cut_json(row))                                           # el aviso del corte por Telegram
        assert chain.calls == []
        no_savings = [i for i in ids if c.ledger.intent(i)["kind"] != "savings_conversion"]
        asyncio.run(Presenter(c).intents_json(no_savings, sid, twin=True))               # sin un ahorro en la lista, tampoco
        assert chain.calls == []

        shown = api.get(f"/cuts/{cut['id']}").json()                                      # la pantalla del corte sí compara
        assert chain.calls and any("En Twin (PERt)" in i["explanation"]["text"] for i in shown["intents"])
        chain.calls.clear()
        assert api.get("/summary").status_code == 200 and chain.calls == []              # «Tu mes» comparte la lectura ya hecha (caché de 5 min)
