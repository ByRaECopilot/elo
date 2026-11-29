"""Billeteras por capacidades: cada adaptador declara lo que puede y la app habilita o apaga las funciones según eso.

Tres adaptadores corren los MISMOS casos de contrato: el simulador de la demo, belo por MCP (solo lectura) y `wallet_x`, una
billetera FALSA que solo declara `read_balances`. Con `wallet_x` el corte queda en modo propuesta y no aparecen la
recomendación de alcancía, el mover a alcancía, los contactos ni los depósitos, sin que el núcleo (planner, guardián,
registro) sepa que existe."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from apoyo.api.presenter import Presenter
from apoyo.belo import Balance, ProposalStore, SimulatedBelo
from apoyo.belo.mcp_link import capabilities_from_scopes
from apoyo.belo.simulated import SIMULATED_CAPABILITIES
from apoyo.belo_write.fake import FakeVaultWriter
from apoyo.belo_write.cipher import WriteTokenCipher
from apoyo.domain import (
    NO_CAPABILITIES,
    READ_CAPABILITIES,
    WalletCapabilities as W,
    can_advise_vault,
    can_estimate_vault_yield,
    can_offer_vault_move,
    capabilities_of,
    iso,
    proposal_mode,
)
from apoyo.domain.sqlite_lock import LockedConnection
from apoyo.vault_moves.link import import_write_link

from .helpers import make, new_space
from .test_belo_real import KEY, FakeMcp, link
from .test_vault_moves_api import TOOLS
from .vault_helpers import WRITE_KEY, FakeBalances

CORE = ("planner", "guardian", "ledger")
SRC = Path(__file__).resolve().parent.parent / "apoyo"


# ------------------------------------------------------------------------------------------------ wallet_x
class WalletX:
    """Una billetera cualquiera que declara solo `read_balances`. Todo lo demás no existe para ella: si el núcleo le pidiera
    movimientos o rendimientos (que no declaró), la prueba lo registra."""

    provider = "simulated"

    def __init__(self, caps=frozenset({W.READ_BALANCES})) -> None:
        self._caps = frozenset(caps)
        self.asked: list[str] = []

    def capabilities(self, space_id: str):
        return self._caps

    async def list_movements(self, space_id, since):
        self.asked.append("list_movements")
        return []

    async def get_balances(self, space_id):
        return [Balance("main", "USD", 500_000)]

    async def get_goal_yield(self, space_id, month):
        self.asked.append("get_goal_yield")
        return None


def _memory_proposals() -> ProposalStore:
    raw = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    raw.row_factory = sqlite3.Row
    return ProposalStore(LockedConnection(raw))


def _income(c, sid: str, clock, amount_minor: int = 200_000) -> None:
    """Un cobro anotado en el registro (wallet_x no declara leer movimientos: entra por otra vía)."""
    c.ledger.insert_movement(space_id=sid, provider="simulated", external_id="x-1", direction="in",
                             amount_minor=amount_minor, currency="USD", counterparty="Cliente", description="cobro",
                             occurred_at=clock.now - timedelta(hours=1), observed_at=clock.now, classification="income",
                             provider_ref=None, raw_json="{}")


# ------------------------------------------------------------------------------------------------ los tres adaptadores
class Rig:
    def __init__(self, name, c, sid, declared, fund) -> None:
        self.name, self.c, self.sid, self.declared, self.fund = name, c, sid, frozenset(declared), fund


@pytest.fixture(params=["simulador", "belo_mcp", "wallet_x"])
async def rig(request, settings, clock, prices, tmp_path):
    name = request.param
    if name == "simulador":
        c = make(settings, clock, prices)
        sid = await new_space(c)

        async def fund():
            await c.controls.inject_income(sid, 200_000, "USD", "r1", counterparty="Cliente de EE. UU.")
        return Rig(name, c, sid, SIMULATED_CAPABILITIES, fund)
    if name == "belo_mcp":
        real_settings = replace(settings, belo_token_key=KEY, belo_link_db_path=str(tmp_path / "belo_link.sqlite"))
        c = make(real_settings, clock, prices, belo_mcp_reader=FakeMcp())
        sid = await new_space(c, kind="owner")
        link(c, sid)

        async def fund():          # los cobros salen de la lectura de belo
            return None
        return Rig(name, c, sid, READ_CAPABILITIES, fund)
    belo = SimulatedBelo(settings.sim_db_path, clock)
    c = make(settings, clock, prices, belo=belo, reader=WalletX(), proposals=_memory_proposals())
    sid = await new_space(c)

    async def fund():
        _income(c, sid, clock)
    return Rig(name, c, sid, {W.READ_BALANCES}, fund)


# ------------------------------------------------------------------------------------------------ contrato (3 adaptadores)
async def test_contrato_declara_un_subconjunto_cerrado_y_lee_saldo(rig):
    caps = capabilities_of(rig.c.reader, rig.sid)
    assert caps == rig.declared
    assert all(isinstance(x, W) for x in caps) and W.READ_BALANCES in caps


async def test_contrato_state_publica_lo_que_declara_y_el_modo_propuesta(rig):
    state = await Presenter(rig.c).state(rig.sid)
    assert state["capabilities"] == sorted(x.value for x in rig.declared)
    assert state["proposal_mode"] is (W.TRANSFER not in rig.declared)


async def test_contrato_el_corte_ejecuta_solo_con_transfer(rig, clock):
    await rig.fund()
    report = await rig.c.pipeline.run_cut(rig.sid, clock.now, "schedule")
    assert report.outcome == "planned" and report.intent_ids
    statuses = set(rig.c.ledger.intent_statuses(clock.now, space_id=rig.sid).values())
    if W.TRANSFER in rig.declared:
        assert "proposed" not in statuses
    else:
        assert statuses == {"proposed"}
        n = lambda t: rig.c.ledger.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # noqa: E731
        assert n("policy_verdicts") == n("execution_starts") == n("execution_results") == 0


async def test_contrato_la_recomendacion_de_alcancia_sigue_a_read_vaults(rig, clock):
    await rig.fund()
    await rig.c.pipeline.run_cut(rig.sid, clock.now, "schedule")
    got = await Presenter(rig.c).saving_advice_json(rig.sid, 60_000)
    assert (got is not None) is (W.READ_VAULTS in rig.declared)
    assert can_advise_vault(rig.c.capabilities(rig.sid)) is (W.READ_VAULTS in rig.declared)


async def test_contrato_mover_a_alcancia_exige_escribir_depositos(rig):
    assert W.WRITE_VAULT_DEPOSIT not in rig.c.capabilities(rig.sid)       # ningún adaptador trae vínculo de escritura
    assert can_offer_vault_move(rig.c.capabilities(rig.sid)) is False


async def test_contrato_contactos_y_depositos_siguen_a_su_capacidad(rig):
    state = await Presenter(rig.c).state(rig.sid)
    for cap in (W.READ_CONTACTS, W.READ_DEPOSIT_ADDRESSES):
        assert (cap.value in state["capabilities"]) is (cap in rig.declared)
    on_connect = set(state["capabilities_on_connect"])
    assert on_connect.isdisjoint(state["capabilities"])
    if rig.name != "belo_mcp":
        assert on_connect == set()                      # solo belo ofrece lecturas al (re)conectar


# ------------------------------------------------------------------------------------------------ wallet_x en detalle
async def test_wallet_x_no_ofrece_ninguna_funcion_de_belo(settings, clock, prices):
    wx = WalletX()
    c = make(settings, clock, prices, belo=SimulatedBelo(settings.sim_db_path, clock), reader=wx,
             proposals=_memory_proposals())
    sid = await new_space(c)
    _income(c, sid, clock)
    caps = c.capabilities(sid)
    assert caps == {W.READ_BALANCES} and proposal_mode(caps)
    assert not can_advise_vault(caps) and not can_estimate_vault_yield(caps) and not can_offer_vault_move(caps)
    assert not {W.READ_CONTACTS, W.READ_DEPOSIT_ADDRESSES, W.TRANSFER} & caps
    report = await c.pipeline.run_cut(sid, clock.now, "schedule")
    assert set(c.ledger.intent_statuses(clock.now, space_id=sid).values()) == {"proposed"}
    p = Presenter(c)
    month = await p.summary(sid, "2026-11")
    assert month["proposal_mode"] is True and month["saving_advice"] is None and month["yield"] is None
    assert wx.asked == []                                # nunca se le pidió movimientos ni rendimientos que no declaró
    assert c.ledger.cut_run(report.cut_run_id)["outcome"] == "planned"


async def test_wallet_x_con_alcancias_si_las_declara_la_recomendacion_aparece(settings, clock, prices):
    c = make(settings, clock, prices, belo=SimulatedBelo(settings.sim_db_path, clock),
             reader=WalletX({W.READ_BALANCES, W.READ_VAULTS}), proposals=_memory_proposals())
    sid = await new_space(c)
    _income(c, sid, clock)
    await c.pipeline.run_cut(sid, clock.now, "schedule")
    got = await Presenter(c).saving_advice_json(sid, 60_000)
    assert got is not None and got["monthly_estimate"] is None          # sin leer tasas no se estima rendimiento


async def test_wallet_x_con_transfer_ejecuta_como_el_simulador(settings, clock, prices):
    """El modo propuesta no es una etiqueta de la billetera: es lo que declara (la misma cuenta, con `transfer`, ejecuta)."""
    belo = SimulatedBelo(settings.sim_db_path, clock)
    c = make(settings, clock, prices, belo=belo, reader=WalletX({W.READ_BALANCES, W.READ_TRANSACTIONS, W.TRANSFER}))
    sid = await new_space(c)
    await belo.inject_income(sid, 200_000, "USD", "r1")
    _income(c, sid, clock)
    await c.pipeline.run_cut(sid, clock.now, "schedule")
    assert "proposed" not in set(c.ledger.intent_statuses(clock.now, space_id=sid).values())


async def test_quien_no_declara_nada_no_puede_nada():
    assert capabilities_of(object(), "s") == NO_CAPABILITIES and proposal_mode(NO_CAPABILITIES)


async def test_un_valor_fuera_del_conjunto_cerrado_se_rechaza():
    class Bad:
        def capabilities(self, space_id):
            return {"teleport"}

    with pytest.raises(ValueError):
        capabilities_of(Bad(), "s")


def test_el_nucleo_no_conoce_las_capacidades():
    """Planner, guardián y registro no mencionan capacidades ni billeteras concretas: el contrato se resuelve afuera."""
    for pkg in CORE:
        for path in (SRC / pkg).rglob("*.py"):
            text = path.read_text(encoding="utf-8").lower()
            assert "capabilit" not in text and "wallet" not in text, path


# ------------------------------------------------------------------------------------------------ belo por MCP
def test_los_permisos_concedidos_dan_las_lecturas_y_nunca_transferir():
    full = capabilities_from_scopes({"account:read", "transactions:read", "vaults:read", "contacts:read",
                                     "deposits:read", "offline_access"})
    assert full == READ_CAPABILITIES and W.TRANSFER not in full and W.WRITE_VAULT_DEPOSIT not in full
    assert capabilities_from_scopes({"account:read"}) == {W.READ_BALANCES}
    assert capabilities_from_scopes({"account:read", "vaults:read"}) == {W.READ_BALANCES, W.READ_VAULTS, W.READ_VAULT_YIELDS}
    assert capabilities_from_scopes({"offline_access"}) == NO_CAPABILITIES
    assert capabilities_from_scopes(None) == READ_CAPABILITIES            # sin permisos guardados se intenta


async def test_belo_declara_segun_el_permiso_guardado_en_el_vinculo(settings, clock, prices, tmp_path):
    s = replace(settings, belo_token_key=KEY, belo_link_db_path=str(tmp_path / "l.sqlite"))
    c = make(s, clock, prices, belo_mcp_reader=FakeMcp())
    sid = await new_space(c, kind="owner")
    # sin vínculo ni historial real, la cuenta sigue en el simulador: belo ofrece lo que el simulador no tiene
    assert c.capabilities(sid) == SIMULATED_CAPABILITIES
    assert c.capabilities_on_connect(sid) == {W.READ_CONTACTS, W.READ_DEPOSIT_ADDRESSES}
    c.belo_link.store.save_tokens(sid, {"access_token": "a", "refresh_token": "r", "client_id": "cid",
                                        "redirect_uri": "https://x/cb", "scope": "account:read transactions:read",
                                        "expires_at": iso(c.clock() + timedelta(hours=1))}, c.clock())
    assert c.capabilities(sid) == {W.READ_BALANCES, W.READ_TRANSACTIONS}
    assert c.capabilities_on_connect(sid) == {W.READ_VAULTS, W.READ_VAULT_YIELDS, W.READ_CONTACTS, W.READ_DEPOSIT_ADDRESSES}
    state = await Presenter(c).state(sid)
    assert state["proposal_mode"] is True and "transfer" not in state["capabilities"]


async def test_la_demo_conserva_exactamente_lo_que_simula(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c)
    assert c.capabilities(sid) == SIMULATED_CAPABILITIES == {
        W.READ_BALANCES, W.READ_TRANSACTIONS, W.READ_VAULTS, W.READ_VAULT_YIELDS, W.TRANSFER, W.SWAP,
        W.MOVE_BETWEEN_VAULTS}
    state = await Presenter(c).state(sid)
    assert state["proposal_mode"] is False and state["capabilities_on_connect"] == []


# ------------------------------------------------------------------------------------------------ fase 2: escritura
async def test_belo_con_vinculo_de_escritura_suma_write_vault_deposit(settings, clock, prices, tmp_path):
    s = replace(settings, belo_token_key=KEY, belo_link_db_path=str(tmp_path / "l.sqlite"), vault_moves_enabled=True,
                vault_moves_space_id="aun-no", belo_write_token_key=WRITE_KEY, belo_write_tools=TOOLS,
                belo_moves_db_path=str(tmp_path / "moves.sqlite"))
    c = make(s, clock, prices, belo_mcp_reader=FakeMcp(), vault_writer=FakeVaultWriter(), vault_balances=FakeBalances())
    sid = await new_space(c, kind="owner")
    link(c, sid)
    vm = c.vault_moves
    vm.cfg = replace(vm.cfg, space_id=sid)
    assert W.WRITE_VAULT_DEPOSIT not in c.capabilities(sid)               # función encendida, pero sin vínculo de escritura
    import_write_link(vm.store, WriteTokenCipher(WRITE_KEY), sid,
                      {"access_token": "t", "expires_in": 3600, "scope": "vaults:read vaults:write"}, c.clock())
    caps = c.capabilities(sid)
    assert W.WRITE_VAULT_DEPOSIT in caps and can_offer_vault_move(caps)
    assert W.TRANSFER not in caps                                          # escribir depósitos no es transferir
    assert (await Presenter(c).state(sid))["proposal_mode"] is True
    other = await new_space(c, kind="owner")
    assert W.WRITE_VAULT_DEPOSIT not in c.capabilities(other)             # solo el espacio habilitado


async def test_sin_la_funcion_encendida_no_hay_escritura_aunque_haya_vinculo(settings, clock, prices, tmp_path):
    s = replace(settings, belo_token_key=KEY, belo_link_db_path=str(tmp_path / "l.sqlite"))
    c = make(s, clock, prices, belo_mcp_reader=FakeMcp())
    sid = await new_space(c, kind="owner")
    link(c, sid)
    assert c.vault_moves is None and W.WRITE_VAULT_DEPOSIT not in c.capabilities(sid)


# ------------------------------------------------------------------------------------------------ API
def test_state_por_http_trae_las_capacidades_de_la_demo(api):
    got = api.get("/state").json()
    assert got["capabilities"] == sorted(x.value for x in SIMULATED_CAPABILITIES)
    assert got["capabilities_on_connect"] == [] and got["proposal_mode"] is False


async def test_un_vinculo_de_descubrimiento_no_suma_write_vault_deposit(settings, clock, prices, tmp_path):
    s = replace(settings, belo_token_key=KEY, belo_link_db_path=str(tmp_path / "l.sqlite"), vault_moves_enabled=True,
                vault_moves_space_id="aun-no", belo_write_token_key=WRITE_KEY, belo_write_tools=TOOLS,
                belo_moves_db_path=str(tmp_path / "moves.sqlite"))
    c = make(s, clock, prices, belo_mcp_reader=FakeMcp(), vault_writer=FakeVaultWriter(), vault_balances=FakeBalances())
    sid = await new_space(c, kind="owner")
    link(c, sid)
    vm = c.vault_moves
    vm.cfg = replace(vm.cfg, space_id=sid)
    import_write_link(vm.store, WriteTokenCipher(WRITE_KEY), sid,
                      {"access_token": "t", "expires_in": 3600, "scope": "account:read transfers:write"}, c.clock(),
                      discovery=True)
    assert vm.link.present(sid) and W.WRITE_VAULT_DEPOSIT not in c.capabilities(sid)
