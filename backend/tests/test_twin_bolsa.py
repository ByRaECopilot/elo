"""La bolsa de Elo con el costo del cambio de Twin: el texto pasa a «Cambiar te costaría ~X % hoy…» y el perfil arriesgado
descuenta ese costo de la mejora. Si la consulta falla, queda el texto y el criterio de siempre.

Las cifras de la demo no cambian: sin Twin (el valor por defecto en los tests) todo es idéntico a antes."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from apoyo.domain import BagRule, Vault, decide_bag, move_fx_cost
from apoyo.domain.ports import NullNotifier
from apoyo.twin import TwinReader
from apoyo.bag import texts
from apoyo.config import Settings

from .helpers import make, new_space
from .twin_fakes import FakeChain, belo_prices
from .test_bolsa import RISK, Spy, v

D = Decimal
USD_HERE = v("Dólares", "USDC", "2.32")


# ------------------------------------------------------------------------------------------------ la decisión (pura)
def test_move_fx_cost_sums_the_legs_that_cross_the_dollar():
    costs = {("PERT", "to"): D("0.5"), ("PERT", "from"): D("1.5"), ("ARS", "to"): D("2")}
    assert move_fx_cost(v("a", "USDC", "1"), v("b", "PERt", "9"), costs) == D("0.5")
    assert move_fx_cost(v("b", "PERt", "9"), v("a", "USDC", "1"), costs) == D("1.5")
    assert move_fx_cost(v("b", "PERt", "9"), v("c", "ARS", "9"), costs) == D("3.5")          # sale de soles y entra a pesos
    assert move_fx_cost(v("a", "USDC", "1"), v("c", "USDT", "9"), costs) is None             # entre dólares no hay cambio
    assert move_fx_cost(v("a", "ARS", "1"), v("c", "ARS", "9"), costs) is None               # misma moneda
    assert move_fx_cost(v("a", "USDC", "1"), v("b", "BRAt", "9"), costs) is None             # falta el tramo: sin dato
    assert move_fx_cost(v("a", "USDC", "1"), v("b", "PERt", "9"), None) is None


def test_the_aggressive_profile_needs_the_improvement_to_cover_the_exchange_cost():
    soles = v("Soles", "PERt", "8.50")                                          # 6,18 puntos sobre 2,32: pasa el umbral de 5
    assert decide_bag([USD_HERE, soles], USD_HERE, 10_000, "aggressive").moves
    d = decide_bag([USD_HERE, soles], USD_HERE, 10_000, "aggressive", {("PERT", "to"): D("0.5")})
    assert d.moves and d.fx_cost_pct == D("0.5")                                # 6,18 − 0,5 = 5,68 ≥ 5: compensa
    d = decide_bag([USD_HERE, soles], USD_HERE, 10_000, "aggressive", {("PERT", "to"): D("1.5")})
    assert not d.moves and d.reason == "below_threshold"                        # 6,18 − 1,5 = 4,68 < 5: no compensa
    assert d.fx_cost_pct == D("1.5") and d.threshold_pct == D("6.5") and d.gain_pct == D("6.18")


def test_without_the_cost_the_criterion_is_the_old_one():
    soles = v("Soles", "PERt", "8.50")
    assert decide_bag([USD_HERE, soles], USD_HERE, 10_000, "aggressive", {}).moves
    assert decide_bag([USD_HERE, soles], USD_HERE, 10_000, "aggressive", {("ARS", "to"): D(9)}).fx_cost_pct is None


def test_the_cost_does_not_affect_moves_between_dollars_or_the_other_profiles():
    other = v("Otra", "USDT", "3.50")
    costs = {("PERT", "to"): D(50)}
    assert decide_bag([USD_HERE, other], USD_HERE, 10_000, "moderate", costs).moves
    assert decide_bag([USD_HERE, other], USD_HERE, 10_000, "aggressive", costs).fx_cost_pct is None


# ------------------------------------------------------------------------------------------------ el texto
def test_the_cost_sentence_says_where_it_comes_from_and_never_promises():
    assert texts.fx_cost_text(D("2.4590")) == ("Cambiar te costaría ~2,46 % hoy (precio público de belo, compra contra venta; "
                                              "belo te muestra el costo final antes de confirmar).")
    assert texts.fx_cost_text(D("2")).startswith("Cambiar te costaría ~2 % hoy")
    for none_or_zero in (None, D(0), D("-1"), D("0.004")):                       # sin un costo positivo no hay cifra
        assert texts.fx_cost_text(none_or_zero) == texts.OTHER_CURRENCY_FEE
        assert "menos de 0,01" not in texts.fx_cost_text(none_or_zero)
    for cost in (D("0.58"), D(3)):
        text = texts.fx_cost_text(cost)
        assert "gratis" not in text and "sin comisi" not in text and "garantiz" not in text
        assert "pool" not in text and "red" not in text                          # no dice que sea la cotización de la red


# ------------------------------------------------------------------------------------------------ la noche, de punta a punta
BELO_BOOK = {"USDT/PERt": ("3.45", "3.55")}                                      # mid 3,5: comprar PERt cuesta ~1,43 %


def twin_reader(chain: FakeChain | None = None, book=None, get=None) -> tuple[TwinReader, FakeChain]:
    chain = chain or FakeChain(dy=343 * 10 ** 18)
    return TwinReader(Settings(twin_enabled=True), lambda: datetime(2026, 11, 28, 15, tzinfo=UTC), post=chain.post,
                      http_get=get or belo_prices(book or BELO_BOOK)), chain


async def aggressive_night(settings, clock, prices, monkeypatch, twin, rate="8.10"):
    import apoyo.api.presenter as presenter
    monkeypatch.setattr(presenter, "DEMO_VAULTS", (Vault("Viaje a Rosario", "USDC", D("2.32"), D("540")),
                                                   Vault("Soles", "PERt", D(rate), D("100"))))
    c = make(settings, clock, prices, notifier=Spy(), twin=twin)
    space = await new_space(c)
    c.bag.set_rule(space, BagRule.model_validate({"amount_minor": 10_000, "profile": "aggressive"}), None)
    return await c.bag.run(space)


async def test_the_report_gives_the_cost_of_belos_own_bid_and_ask(settings, clock, prices, monkeypatch):
    twin, chain = twin_reader()
    run = await aggressive_night(settings, clock, prices, monkeypatch, twin, rate="10.00")   # 7,68 puntos − 1,43 % ≥ 5
    assert run.mode == "executed" and run.fx_risk
    assert ("Cambiar te costaría ~1,43 % hoy (precio público de belo, compra contra venta; "
            "belo te muestra el costo final antes de confirmar).") in run.text
    assert "belo te muestra el costo del cambio antes de confirmar." not in run.text
    assert "riesgo de tipo de cambio" in run.text and RISK in run.text
    assert chain.calls == []                                                         # la bolsa no necesita la cadena


async def test_a_pool_below_the_mid_never_lowers_the_cost_the_bag_shows_or_weighs(settings, clock, prices, monkeypatch):
    """El pool de Curve paga MÁS que el mid (cuesta −2 %), pero la bolsa se mueve dentro de belo: su costo es su bid/ask."""
    pool_cheap, chain = twin_reader(FakeChain(dy=357 * 10 ** 18), {"USDT/PERt": ("3.4", "3.6")})
    run = await aggressive_night(settings, clock, prices, monkeypatch, pool_cheap, rate="10.00")
    assert run.mode == "none" and run.reason == "below_threshold"                    # 7,68 − 2,86 = 4,82 < 5
    assert "contando el costo del cambio (~2,86 %)" in run.text
    assert "menos de 0,01" not in run.text and "~0 %" not in run.text
    assert chain.calls == []


async def test_a_dear_exchange_makes_the_aggressive_profile_stay_put_and_says_why(settings, clock, prices, monkeypatch):
    twin, _ = twin_reader(book={"USDT/PERt": ("3.0", "4.0")})                       # comprar PERt cuesta ~14,29 %
    run = await aggressive_night(settings, clock, prices, monkeypatch, twin)
    assert run.mode == "none" and run.reason == "below_threshold"
    assert "contando el costo del cambio (~14,29 %)" in run.text and "Soles" in run.text


async def test_if_the_price_source_fails_the_text_and_the_decision_are_the_current_ones(settings, clock, prices, monkeypatch):
    async def dead(url, timeout):
        raise ConnectionError("sin precio")

    twin, _ = twin_reader(get=dead)
    run = await aggressive_night(settings, clock, prices, monkeypatch, twin)
    base = await aggressive_night(settings, clock, prices, monkeypatch, None)
    assert run.mode == base.mode == "executed" and run.text == base.text
    assert "belo te muestra el costo del cambio antes de confirmar." in run.text and "Cambiar te costaría" not in run.text


async def test_a_source_that_raises_never_breaks_the_night(settings, clock, prices, monkeypatch):
    import apoyo.api.presenter as presenter
    monkeypatch.setattr(presenter, "DEMO_VAULTS", (Vault("Viaje a Rosario", "USDC", D("2.32"), D("540")),
                                                   Vault("Soles", "PERt", D("8.10"), D("100"))))

    async def boom(currency, direction):
        raise RuntimeError("x")

    c = make(settings, clock, prices, notifier=NullNotifier())
    c.bag._fx_cost = boom
    space = await new_space(c)
    c.bag.set_rule(space, BagRule.model_validate({"amount_minor": 10_000, "profile": "aggressive"}), None)
    run = await c.bag.run(space)
    assert run.mode == "executed" and "belo te muestra el costo del cambio antes de confirmar." in run.text


async def test_the_other_profiles_and_dollar_moves_never_query_the_network(settings, clock, prices):
    twin, chain = twin_reader()
    c = make(settings, clock, prices, notifier=Spy(), twin=twin)
    space = await new_space(c)
    c.bag.set_rule(space, BagRule.model_validate({"amount_minor": 10_000, "profile": "moderate"}), None)
    run = await c.bag.run(space)
    assert run.mode == "executed" and not chain.calls                              # la demo por defecto: solo dólares
    assert "belo te muestra el costo del cambio antes de confirmar." in run.text
