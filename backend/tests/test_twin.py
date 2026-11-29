"""Adaptador «twin» (solo lectura): costo del cambio con get_dy, rendimiento del vault de Morpho y sus defensas.

Con RPC falso: respuestas `eth_call` fijas. Fija que solo se envía `eth_call` a `latest`, que el orden de las monedas se lee de
la cadena, que un pool que no responde / un timeout / una red caída devuelven None (nunca lanzan), el tope de llamadas, la
caché de 5 min, el costo en Decimal y que el adaptador no declara escritura."""

from __future__ import annotations

import asyncio
import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from apoyo.config import ConfigError, Settings
from apoyo.domain import WalletCapabilities, can_compare_twin, can_quote_fx, capabilities_of
from apoyo.domain.twin import (
    MarketSlice,
    VaultApy,
    belo_spread_cost_pct,
    fx_cost_pct,
    market_supply_apy,
    twin_token_for,
    vault_apy,
)
from apoyo.twin import TWIN_CAPABILITIES, TwinReader, abi, build_twin
from apoyo.twin.registry import SOURCE_URL, TWIN_MARKETS, USDT0
from apoyo.twin.rpc import ArbitrumRpc, TwinUnavailable

from .twin_fakes import E18, PERT, FakeChain, belo_prices, selector

D = Decimal


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 28, 15, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def reader(chain: FakeChain | None = None, clock: Clock | None = None, **over) -> tuple[TwinReader, FakeChain, Clock]:
    chain = chain or FakeChain()
    clock = clock or Clock()
    return TwinReader(Settings(twin_enabled=True, **over), clock, post=chain.post, http_get=belo_prices()), chain, clock


# ------------------------------------------------------------------------------------------------ contrato
def test_selectors_are_the_keccak_of_the_real_signatures():
    sigs = {
        abi.COINS: "coins(uint256)", abi.GET_DY: "get_dy(uint256,uint256,uint256)", abi.DECIMALS: "decimals()",
        abi.ADAPTERS_LENGTH: "adaptersLength()", abi.ADAPTERS: "adapters(uint256)", abi.TOTAL_ASSETS: "totalAssets()",
        abi.PERFORMANCE_FEE: "performanceFee()", abi.MANAGEMENT_FEE: "managementFee()", abi.MAX_RATE: "maxRate()",
        abi.ADAPTER_MORPHO: "morpho()", abi.MARKET_IDS_LENGTH: "marketIdsLength()", abi.MARKET_IDS: "marketIds(uint256)",
        abi.ID_TO_MARKET_PARAMS: "idToMarketParams(bytes32)", abi.MARKET: "market(bytes32)",
        abi.POSITION: "position(bytes32,address)",
        abi.BORROW_RATE_VIEW: "borrowRateView((address,address,address,address,uint256),"
                              "(uint128,uint128,uint128,uint128,uint128,uint128))",
    }
    assert selector("") == "0xc5d24601"                      # keccak256("") empieza con c5d24601: es el keccak, no SHA-3
    for got, sig in sigs.items():
        assert got == selector(sig), sig


def test_the_table_has_the_seven_twin_markets_with_a_source():
    assert set(TWIN_MARKETS) == {"ARGt", "BRAt", "COLt", "PERt", "MEXt", "CHLt", "BOLt"}
    assert SOURCE_URL.startswith("https://twinfinance.notion.site/")
    for m in TWIN_MARKETS.values():
        for a in (m.token_address, m.pool, m.vault):
            assert len(a) == 42 and a.startswith("0x") and a == a.lower()
        assert m.price_pair == f"USDT/{m.token}"
    assert TWIN_MARKETS["PERt"].pool == "0x41af8cc0811dd07f167752b821cf5b11dba7ca85"
    assert TWIN_MARKETS["ARGt"].pool == "0x356d349da9add7efb56a35fab939a2c6d852f853"
    assert TWIN_MARKETS["PERt"].vault == "0x5ed1aefacb3b6ccc3f924b1d8915754ed780266f"
    assert len({m.pool for m in TWIN_MARKETS.values()}) == 7 and USDT0.startswith("0xfd08")


def test_currency_maps_to_its_twin_token():
    assert twin_token_for("pen") == "PERt" and twin_token_for("ARS") == "ARGt" and twin_token_for("EUR") is None
    assert twin_token_for(None) is None


def test_twin_declares_reads_only_and_never_write_or_transfer():
    r, _, _ = reader()
    caps = capabilities_of(r, "space")
    assert caps == TWIN_CAPABILITIES == {WalletCapabilities.READ_FX_QUOTE, WalletCapabilities.READ_VAULT_YIELDS}
    for forbidden in (WalletCapabilities.TRANSFER, WalletCapabilities.SWAP, WalletCapabilities.WRITE_VAULT_DEPOSIT,
                      WalletCapabilities.MOVE_BETWEEN_VAULTS):
        assert forbidden not in caps
    assert can_quote_fx(caps) and can_compare_twin(caps)
    off = TwinReader(Settings(twin_enabled=False), Clock())
    assert capabilities_of(off, "space") == frozenset() and not can_quote_fx(capabilities_of(off, "s"))
    assert build_twin(Settings(twin_enabled=False), Clock()) is None


def test_settings_defaults_and_env(monkeypatch):
    assert Settings().twin_enabled is False                        # el código no sale a la red por sí solo
    monkeypatch.setenv("SESSION_SALT", "x" * 64)
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.delenv("TWIN_ENABLED", raising=False)
    monkeypatch.delenv("ARBITRUM_RPC_URL", raising=False)
    s = Settings.from_env()
    assert s.twin_enabled is True and s.arbitrum_rpc_url == "https://arb1.arbitrum.io/rpc"
    monkeypatch.setenv("TWIN_ENABLED", "0")
    monkeypatch.setenv("ARBITRUM_RPC_URL", "https://rpc.example/arb")
    s = Settings.from_env()
    assert s.twin_enabled is False and s.arbitrum_rpc_url == "https://rpc.example/arb"
    with pytest.raises(ConfigError):
        Settings(twin_enabled=True, arbitrum_rpc_url="ftp://x").validate_for_startup()
    with pytest.raises(ConfigError):                                # solo https: un RPC en claro se puede alterar en el camino
        Settings(twin_enabled=True, arbitrum_rpc_url="http://rpc.example").validate_for_startup()
    Settings(app_env="dev", twin_enabled=True, arbitrum_rpc_url="https://rpc.example").validate_for_startup()


# ------------------------------------------------------------------------------------------------ cálculo (Decimal)
def test_fx_cost_in_decimal_is_exact():
    assert fx_cost_pct(D(100), D(343), D("3.5")) == D(2)                       # 350 esperados, 343 recibidos: 2 %
    assert fx_cost_pct(D(100), D(350), D("3.5")) == D(0)
    assert fx_cost_pct(D(100), D("357"), D("3.5")) == D(-2)
    assert isinstance(fx_cost_pct(D(1), D(1), D(1)), Decimal)
    with pytest.raises(ValueError):
        fx_cost_pct(D(0), D(1), D(1))
    with pytest.raises(ValueError):
        fx_cost_pct(D(1), D(1), D(0))
    with pytest.raises(ValueError):
        fx_cost_pct(D(1), D(10) ** 30, D(1))                                    # un pool que paga el doble del mid es un dato roto


def test_belo_spread_cost_is_bid_and_ask_against_the_mid():
    assert belo_spread_cost_pct(D(3), D(5), "buy") == D(25)                    # mid 4: paga 3 por cada 4 de valor
    assert belo_spread_cost_pct(D(3), D(5), "sell") == D(20)                   # mid 4: cobra 5 por cada 4 de valor
    assert belo_spread_cost_pct(D(4), D(4), "buy") == D(0)
    bid, ask = D("3.4"), D("3.5714285714285714284")                            # el libro real de USDT/PERt de belo
    assert D("2.4") < belo_spread_cost_pct(bid, ask, "buy") < D("2.5")
    for bad in ((D(0), D(1), "buy"), (D(5), D(3), "buy"), (D(3), D(5), "x")):
        with pytest.raises(ValueError):
            belo_spread_cost_pct(*bad)


def test_an_absurd_vault_yield_cannot_exist():
    assert VaultApy(D("4.5"), D("4.6"), D(50)).vault_apy_pct == D("4.5")
    for args in ((D(10) ** 30, None, D(1)), (D(1), D(10) ** 30, D(1)), (D(-1), None, D(1)), (D(1), None, D(101)),
                 (D("NaN"), None, D(1)), (D("Infinity"), None, D(1))):
        with pytest.raises(ValueError):
            VaultApy(*args)
    rogue = [MarketSlice(D(100), D("1e-5"), D(1), D(0))]                       # una tasa de mentira
    with pytest.raises(ValueError):
        vault_apy(D(100), rogue, D(0), D(0), D(10) ** 40)
    with pytest.raises(ArithmeticError):
        vault_apy(D(100), [MarketSlice(D(100), D(10) ** 30, D(1), D(0))], D(0), D(0), D(10) ** 40)


def test_market_supply_apy_formula():
    m = MarketSlice(D(500), D("1.5e-9"), D("0.9"), D("0.1"))
    expected = math.expm1(1.5e-9 * 31_536_000) * 0.9 * 0.9
    assert float(market_supply_apy(m)) == pytest.approx(expected, rel=1e-9)


def test_vault_apy_dilutes_by_what_is_not_lent_and_subtracts_fees_and_caps():
    m = [MarketSlice(D(500), D("1.5e-9"), D("0.9"), D(0))]
    got = vault_apy(D(1000), m, D(0), D(0), D("1e-6"))
    market = math.expm1(1.5e-9 * 31_536_000) * 0.9 * 100
    assert float(got.market_apy_pct) == pytest.approx(market, rel=1e-9)
    assert float(got.vault_apy_pct) == pytest.approx(market / 2, rel=1e-9)         # la mitad está sin prestar
    assert got.lent_share_pct == D(50)
    assert float(vault_apy(D(1000), m, D("0.1"), D(0), D("1e-6")).vault_apy_pct) == pytest.approx(market / 2 * 0.9, rel=1e-9)
    capped = vault_apy(D(1000), m, D(0), D(0), D("1e-10"))                          # tope maxRate: 0,31536 % anual
    assert float(capped.vault_apy_pct) == pytest.approx(0.31536, rel=1e-9)
    assert vault_apy(D(1000), [], D(0), D(0), D("1e-6")).market_apy_pct is None
    assert vault_apy(D(1000), [], D(0), D("1e-3"), D("1e-6")).vault_apy_pct == D(0)     # nunca negativo
    with pytest.raises(ValueError):
        vault_apy(D(0), m, D(0), D(0), D(1))


# ------------------------------------------------------------------------------------------------ pool de Curve (get_dy)
@pytest.mark.asyncio
async def test_pool_quote_reads_get_dy_with_the_order_from_coins():
    r, chain, _ = reader(FakeChain(dy=343 * E18))               # 100 USDT0 -> 343 PERt; mid 3,5 => 350 => costo 2 %
    q = await r.pool_quote("PEN")
    assert q is not None and q.amount_in == D(100) and q.amount_out == D(343) and q.mid_out_per_in == D("3.5")
    assert q.cost_pct == D(2)
    assert (PERT.pool, abi.GET_DY + abi.word(1) + abi.word(0) + abi.word(100 * 10 ** 6)) in chain.calls   # USDT0 (1) -> PERt (0)


@pytest.mark.asyncio
async def test_coin_order_is_read_not_assumed():
    r, chain, _ = reader(FakeChain(token_first=False, dy=343 * E18))
    q = await r.pool_quote("PEN")
    assert q is not None and q.cost_pct == D(2)
    assert (PERT.pool, abi.GET_DY + abi.word(0) + abi.word(1) + abi.word(100 * 10 ** 6)) in chain.calls   # ahora USDT0 es 0


@pytest.mark.asyncio
async def test_a_pool_below_the_mid_keeps_its_negative_cost_and_the_reference_does_not_clamp_it():
    r, _, _ = reader(FakeChain(dy=357 * E18))                   # el pool paga 2 % más que el mid
    q = await r.pool_quote("PEN")
    assert q is not None and q.cost_pct == D(-2)
    ref = await r.reference("PEN")
    assert ref is not None and ref.pool_cost_pct == D(-2)       # lo que se muestre lo decide el texto, no se disfraza de 0


@pytest.mark.asyncio
async def test_belo_cost_comes_from_its_bid_and_ask_not_from_the_pool():
    r, chain, _ = reader(FakeChain(dy=357 * E18))               # aunque el pool pague más que el mid
    buy, sell = await r.belo_fx_cost("PEN", "buy"), await r.belo_fx_cost("PEN", "sell")
    assert buy == (1 - D("3.4") / D("3.5")) * 100 and sell == (1 - D("3.5") / D("3.6")) * 100      # bid 3,4 / ask 3,6
    assert buy > D(2) and sell > D(2) and chain.calls == []     # no toca la cadena
    assert await r.belo_fx_cost("EUR", "buy") is None and await r.belo_fx_cost("PEN", "up") is None


@pytest.mark.asyncio
async def test_only_eth_call_on_latest_ever_leaves():
    r, chain, _ = reader()
    await r.reference("PEN")
    assert chain.calls and set(chain.methods) == {"eth_call", "eth_chainId"} and set(chain.blocks) == {"latest"}
    assert chain.methods.count("eth_chainId") == 1              # la cadena se comprueba una vez, en el primer lote


@pytest.mark.asyncio
async def test_a_pool_that_does_not_answer_gives_none_not_an_exception():
    chain = FakeChain()
    chain.dead_pool = True
    r, _, _ = reader(chain)
    assert await r.pool_quote("PEN") is None


@pytest.mark.asyncio
async def test_a_pool_that_is_not_token_usdt0_is_refused():
    chain = FakeChain()
    chain.responses[(PERT.pool, abi.COINS + abi.word(0))] = "0x" + abi.addr_word("0x" + "77" * 20)
    r, _, _ = reader(chain)
    assert await r.pool_quote("PEN") is None


@pytest.mark.asyncio
async def test_network_down_and_garbage_give_none():
    chain = FakeChain()
    chain.down = True
    r, _, _ = reader(chain)
    assert await r.pool_quote("PEN") is None and await r.reference("PEN") is None

    async def garbage(url, payload, timeout):
        return {"not": "a list"}

    r2 = TwinReader(Settings(twin_enabled=True), Clock(), post=garbage, http_get=belo_prices())
    assert await r2.pool_quote("PEN") is None

    async def short(url, payload, timeout):
        return [{"jsonrpc": "2.0", "id": 0, "result": "0x"}]

    r3 = TwinReader(Settings(twin_enabled=True), Clock(), post=short, http_get=belo_prices())
    assert await r3.pool_quote("PEN") is None


@pytest.mark.asyncio
async def test_timeout_is_short_and_gives_none():
    async def slow(url, payload, timeout):
        await asyncio.sleep(5)

    r = TwinReader(Settings(twin_enabled=True, twin_timeout_s=0.05), Clock(), post=slow, http_get=belo_prices())
    started = asyncio.get_running_loop().time()
    assert await r.pool_quote("PEN") is None
    assert asyncio.get_running_loop().time() - started < 2


@pytest.mark.asyncio
async def test_price_api_down_or_missing_pair_gives_none():
    async def dead(url, timeout):
        raise ConnectionError("x")

    chain = FakeChain()
    r = TwinReader(Settings(twin_enabled=True), Clock(), post=chain.post, http_get=dead)
    assert await r.pool_quote("PEN") is None and await r.belo_fx_cost("PEN", "buy") is None
    r2 = TwinReader(Settings(twin_enabled=True), Clock(), post=chain.post, http_get=belo_prices({"USDT/ARGt": ("1", "2")}))
    assert await r2.pool_quote("PEN") is None and await r2.belo_fx_cost("PEN", "buy") is None


@pytest.mark.asyncio
async def test_unsupported_currency_and_disabled_adapter_do_nothing():
    r, chain, _ = reader()
    assert await r.pool_quote("EUR") is None and await r.reference("USD") is None and not chain.calls
    off = TwinReader(Settings(twin_enabled=False), Clock(), post=chain.post, http_get=belo_prices())
    assert await off.pool_quote("PEN") is None and await off.reference("PEN") is None and not chain.calls
    assert await off.belo_fx_cost("PEN", "buy") is None


@pytest.mark.asyncio
async def test_quote_is_cached_five_minutes():
    r, chain, clock = reader()
    await r.pool_quote("PEN")
    n = len(chain.calls)
    clock.now += timedelta(minutes=4)
    await r.pool_quote("PEN")
    assert len(chain.calls) == n
    clock.now += timedelta(minutes=2)
    await r.pool_quote("PEN")
    assert len(chain.calls) == n + 1                              # solo get_dy: los metadatos del pool no se vuelven a leer


@pytest.mark.asyncio
async def test_hourly_call_cap_blocks_further_reads_and_frees_after_the_hour():
    r, chain, clock = reader(twin_max_calls_per_hour=3)
    assert await r.pool_quote("PEN") is None                      # coins (2) y la cadena (1) caben; los decimales (2) ya no
    assert len(chain.calls) == 2
    rpc = ArbitrumRpc("https://x", 1, 3, clock, chain.post)
    await rpc.call_many([(PERT.pool, abi.COINS + abi.word(0))] * 2)       # 2 + la comprobación de la cadena = 3
    with pytest.raises(TwinUnavailable):
        await rpc.call(PERT.pool, abi.COINS + abi.word(0))
    clock.now += timedelta(hours=1, seconds=1)
    await rpc.call(PERT.pool, abi.COINS + abi.word(0))


# ------------------------------------------------------------------------------------------------ rendimiento del vault
@pytest.mark.asyncio
async def test_vault_reference_from_chain_state():
    r, _, _ = reader(FakeChain())
    ref = await r.reference("PEN")
    assert ref is not None and ref.token == "PERt" and ref.vault is not None
    market = math.expm1(1.5e-9 * 31_536_000) * 0.9 * 100
    assert float(ref.vault.market_apy_pct) == pytest.approx(market, rel=1e-6)
    assert float(ref.vault.vault_apy_pct) == pytest.approx(market / 2, rel=1e-6)
    assert float(ref.vault.lent_share_pct) == pytest.approx(50, rel=1e-6)
    assert ref.pool_cost_pct == D(0)                                # 350 recibidos al mid de 3,5


@pytest.mark.asyncio
async def test_vault_with_an_unexpected_shape_gives_no_yield_not_an_invented_one():
    chain = FakeChain()
    chain.vault_shape_ok = False
    r, _, _ = reader(chain)
    ref = await r.reference("PEN")
    assert ref is not None and ref.vault is None and ref.pool_cost_pct == D(0)       # el costo del cambio sigue leyéndose
    chain.down = True
    r2, _, _ = reader(chain)
    assert await r2.reference("PEN") is None


@pytest.mark.asyncio
async def test_vault_yield_is_cached_and_a_failure_is_not_retried_every_screen():
    r, chain, clock = reader()
    await r.reference("PEN")
    n = len(chain.calls)
    clock.now += timedelta(minutes=3)
    await r.reference("PEN")
    assert len(chain.calls) == n
    bad = FakeChain()
    bad.vault_shape_ok = False
    r2, bad, _ = reader(bad)
    await r2.reference("PEN")
    n2 = len(bad.calls)
    await r2.reference("PEN")
    assert len(bad.calls) == n2                                   # ni el vault (espera 60 s) ni el costo (caché) vuelven a la red


def test_a_token_ticker_is_accepted_as_the_currency():
    assert twin_token_for("PERt") == "PERt" and twin_token_for("perT") == "PERt" and twin_token_for("ARGT") == "ARGt"


@pytest.mark.asyncio
async def test_a_hanging_source_costs_one_bounded_wait_then_cools_down():
    chain = FakeChain()
    hangs = {"n": 0}

    async def slow(url, payload, timeout):
        hangs["n"] += 1
        await asyncio.sleep(30)

    clock = Clock()
    r = TwinReader(Settings(twin_enabled=True, twin_timeout_s=0.05), clock, post=slow, http_get=belo_prices())
    loop = asyncio.get_running_loop()
    started = loop.time()
    assert await r.reference("PEN") is None
    assert loop.time() - started < 2
    calls = hangs["n"]
    assert await r.reference("PEN") is None and hangs["n"] == calls          # en enfriamiento: no vuelve a la red
    clock.now += timedelta(seconds=61)
    assert await r.reference("PEN") is None and hangs["n"] > calls           # pasado el lapso, lo intenta de nuevo
    assert chain.calls == []


# ------------------------------------------------------------------------------------------------ la fuente miente o es otra
@pytest.mark.asyncio
async def test_an_rpc_from_another_chain_is_never_read():
    chain = FakeChain()
    chain.chain_id = 1                                            # un RPC de Ethereum, no de Arbitrum One
    r, _, _ = reader(chain)
    assert await r.pool_quote("PEN") is None and await r.reference("PEN") is None


@pytest.mark.asyncio
async def test_a_rogue_rpc_with_enormous_numbers_gives_no_data_and_never_raises():
    huge = FakeChain(rate_wad=10 ** 13, max_rate_wad=10 ** 40)    # 1e-5 por segundo: miles de por ciento al año
    r, _, _ = reader(huge)
    ref = await r.reference("PEN")
    assert ref is not None and ref.vault is None                  # el rendimiento inverosímil es «sin dato»
    insane = FakeChain(rate_wad=10 ** 40, max_rate_wad=10 ** 40)  # ni siquiera cabe en un Decimal con exponencial
    r2, _, _ = reader(insane)
    assert (await r2.reference("PEN")).vault is None
    tiny_total = FakeChain(total=1, lent=500 * E18)               # casi nada depositado frente a lo prestado
    r3, _, _ = reader(tiny_total)
    assert (await r3.reference("PEN")).vault is None
    rich_pool = FakeChain(dy=10 ** 40)                            # un pool que da un número enorme
    r4, _, _ = reader(rich_pool)
    assert await r4.pool_quote("PEN") is None


# ------------------------------------------------------------------------------------------------ costo de la lectura
@pytest.mark.asyncio
async def test_concurrent_cold_readers_share_one_read():
    solo, solo_chain, _ = reader()
    await solo.reference("PEN")
    one = solo_chain.batches
    r, chain, _ = reader()
    results = await asyncio.gather(*[r.reference("PEN") for _ in range(6)])
    assert all(x is not None and x.vault is not None for x in results)
    assert chain.batches == one and chain.methods.count("eth_chainId") == 1       # seis pantallas, una sola lectura


@pytest.mark.asyncio
async def test_the_fixed_shape_of_the_vault_is_read_once_and_a_warm_read_is_two_batches():
    r, chain, clock = reader()
    await r.reference("PEN")
    cold = chain.batches
    chain.calls.clear()
    chain.batches = 0
    clock.now += timedelta(minutes=6)                             # vence la caché de 5 min, no la forma del vault
    ref = await r.reference("PEN")
    assert ref is not None and ref.vault is not None
    fixed = {abi.ADAPTERS_LENGTH, abi.ADAPTERS, abi.ADAPTER_MORPHO, abi.MARKET_IDS_LENGTH, abi.MARKET_IDS, abi.ID_TO_MARKET_PARAMS}
    assert not any(data[:10] in fixed for _, data in chain.calls)                 # nada de lo fijo se vuelve a leer
    assert chain.batches <= 4 < cold + 3                          # estado, tasas y el get_dy del pool
    chain.calls.clear()
    clock.now += timedelta(hours=1, minutes=1)                    # vence la forma: se lee de nuevo
    await r.reference("PEN")
    assert any(data[:10] == abi.ADAPTERS_LENGTH for _, data in chain.calls)


@pytest.mark.asyncio
async def test_the_pool_cache_does_not_depend_on_any_amount():
    r, chain, _ = reader()
    for _ in range(5):
        await r.pool_quote("PEN")
    assert sum(1 for _, d in chain.calls if d.startswith(abi.GET_DY)) == 1
