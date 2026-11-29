"""Elo elige dónde ahorrar: en la demo (alcancías simuladas) y en una cuenta con belo (alcancías reales), en el corte,
en «Tu mes» y en el aviso de Telegram. Siempre es una propuesta: el texto no promete rendimiento ni mueve dinero."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from apoyo.api.presenter import Presenter
from apoyo.belo.mcp_link import ToolFailure
from apoyo.domain import Money, business_month
from apoyo.domain.saving_advice import monthly_estimate_minor
from apoyo.explain import ADVICE_NOTE, PROPOSAL_NOTE

from .conftest import demo_cut
from .helpers import make, new_space
from .test_belo_real import FakeMcp, link, real_settings, real_owner  # noqa: F401  (fixtures y ayudas compartidas)
from .telegram_helpers import make_tg

CAVEAT = "(estimado; la tasa es variable y puede bajar)"
BETTER_FONDO = ("«Fondo flexible» rinde más (USDT, 3,33 %), pero no es la de tu meta: si prefieres rendimiento, "
                "cámbialo tú.")
VAULT_LIST = {"vaults": [
    {"id": "v1", "details": {"name": "Inversion"}, "balance": "300.25", "currencyCode": "USDT", "rate": "3.33%"},
    {"id": "v2", "details": {"name": "Pesos"}, "balance": "5000", "currencyCode": "ARS", "rate": "35.00%"},
    {"id": "v3", "details": {"name": "Fondo"}, "balance": "20", "currencyCode": "USD", "rate": "1.50%"}]}
VAULT_DETAIL = {
    "v1": {"id": "v1", "details": {"name": "Inversion"}, "balance": "300.25", "currencyCode": "USDT", "rate": "3.33%",
           "earned": {"total": "1", "today": "0.01", "month": "0.2"}},
    "v2": {"id": "v2", "balance": "5000", "currencyCode": "ARS", "rate": "35.00%",
           "earned": {"total": "100", "today": "5", "month": "50"}},
    "v3": {"id": "v3", "balance": "20", "currencyCode": "USD", "rate": "1.50%", "earned": {"total": "0", "today": "0", "month": "0"}},
}


class VaultsMcp(FakeMcp):
    """El MCP de test_belo_real, ahora con alcancías: `vaults` es lo que `belo_list_vaults` devuelve."""

    def __init__(self):
        super().__init__()
        self.vaults = VAULT_LIST
        self.detail = VAULT_DETAIL

    async def call_tools(self, access_token, calls):
        out = []
        for name, args in calls:
            if name == "belo_list_vaults":
                out.append(self.vaults)
            elif name == "belo_get_vault":
                out.append(self.detail.get(args["vaultId"], ToolFailure()))
            else:
                out += await super().call_tools(access_token, [(name, args)])
        return out


@pytest.fixture
def mcp():
    return VaultsMcp()


@pytest.fixture
def c(real_settings, clock, prices, mcp):  # noqa: F811
    return make(real_settings, clock, prices, belo_mcp_reader=mcp)


def savings(cut: dict) -> dict:
    return next(i for i in cut["intents"] if i["kind"] == "savings_conversion")


# ------------------------------------------------------------------------------------------------ la demo de Lucía
def test_el_corte_de_la_demo_propone_la_alcancia_de_la_meta_y_lo_explica(api, app, clock):
    api.two_collections()
    cut = demo_cut(api, app, clock)
    amount = savings(cut)["debit"]["display"]
    text = savings(cut)["explanation"]["text"]
    assert f"Te propongo poner {amount} en tu alcancía «Viaje a Rosario» (USDC, 2,32 % anual): es la de tu meta y está en " \
           f"dólares, como tu ahorro. Rendiría ~USD 0,59 al mes {CAVEAT}. {BETTER_FONDO} {ADVICE_NOTE}" in text
    assert "garantizado" in text


def test_las_cifras_del_corte_de_la_demo_no_cambian(api, app, clock):
    api.two_collections()
    cut = demo_cut(api, app, clock)
    assert [i["debit"]["display"] for i in cut["intents"]] == ["USD 480,00", "USD 40,00", "USD 51,43", "USD 114,29",
                                                                "USD 304,28"]
    s = api.get("/summary").json()
    assert (s["saved"]["display"], s["buffer"]["display"]) == ("USD 304,28", "USD 300,00")


def test_tu_mes_trae_la_propuesta_solo_cuando_ya_hay_ahorro(api, app, clock):
    antes = api.get("/summary").json()
    assert antes["saving_advice"] is None
    api.two_collections()
    demo_cut(api, app, clock)
    adv = api.get("/summary").json()["saving_advice"]
    assert adv["kind"] == "goal" and adv["amount"]["display"] == "USD 304,28"
    assert adv["vault"] == {"name": "Viaje a Rosario", "currency": "USDC", "rate_pct": "2.32"}
    assert adv["monthly_estimate"]["display"] == "USD 0,59" and adv["data_source"] == "simulated"
    assert adv["text"].startswith("Te propongo poner USD 304,28 en tu alcancía «Viaje a Rosario»")
    assert BETTER_FONDO in adv["text"] and adv["text"].endswith(ADVICE_NOTE)


def test_sin_la_alcancia_de_la_meta_gana_la_de_mayor_tasa(monkeypatch, api, app, clock):
    import apoyo.api.presenter as presenter
    from apoyo.domain import Vault
    monkeypatch.setattr(presenter, "DEMO_VAULTS", (Vault("Dólares quietos", "USD", Decimal("1.5")),
                                                   Vault("Fondo flexible", "USDT", Decimal("3.33"))))
    api.two_collections()
    text = savings(demo_cut(api, app, clock))["explanation"]["text"]
    assert "en tu alcancía «Fondo flexible» (USDT, 3,33 % anual): tiene la tasa más alta de tus alcancías en dólares." in text
    assert "Rendiría ~USD 0,84 al mes" in text                            # 304,28 × 3,33 % / 12


# ------------------------------------------------------------------------------------------------ cuenta con belo real
async def test_el_corte_real_propone_inversion_y_dice_que_no_mueve_dinero(c, mcp, clock):
    sid = await real_owner(c)
    report = await c.pipeline.run_cut(sid, clock.now, "schedule")
    cut = await Presenter(c).cut_json(c.ledger.cut_run(report.cut_run_id))
    sav = savings(cut)
    amount = sav["debit"]["display"]
    estimate = Money(monthly_estimate_minor(sav["debit"]["amount_minor"], Decimal("3.33")), "USD").display
    text = sav["explanation"]["text"]
    assert (f"Te propongo poner {amount} en tu alcancía «Inversion» (USDT, 3,33 % anual): tiene la tasa más alta de tus "
            f"alcancías en dólares. Rendiría ~{estimate} al mes {CAVEAT}. {PROPOSAL_NOTE}") in text
    assert "«Pesos»" not in text                                          # el 35 % en pesos no es de dólares
    assert sav["status"] == "proposed" and sav["execution"] is None and sav["verdict"] is None


async def test_tu_mes_real_trae_la_propuesta_y_viene_de_belo(c, mcp, clock):
    sid = await real_owner(c)
    month = business_month(clock.now, "America/Lima")
    assert (await Presenter(c).summary(sid, month))["saving_advice"] is None          # nada ahorrado todavía
    await c.pipeline.run_cut(sid, clock.now, "schedule")
    after = await Presenter(c).summary(sid, month)
    adv = after["saving_advice"]
    assert adv["kind"] == "best_rate" and adv["data_source"] == "belo_real"
    assert adv["vault"] == {"name": "Inversion", "currency": "USDT", "rate_pct": "3.33"}
    assert adv["amount"] == after["saved"] and adv["text"].endswith(ADVICE_NOTE)


async def test_con_la_alcancia_de_la_meta_en_belo_gana_la_meta(c, mcp, clock):
    mcp.vaults = {"vaults": [*VAULT_LIST["vaults"], {"id": "v4", "details": {"name": "Viaje a Rosario"}, "balance": "10",
                                                       "currencyCode": "USDC", "rate": "2.32%"}]}
    mcp.detail = {**VAULT_DETAIL, "v4": {"id": "v4", "balance": "10", "currencyCode": "USDC", "rate": "2.32%",
                                         "earned": {"total": "0", "today": "0", "month": "0"}}}
    sid = await real_owner(c)
    report = await c.pipeline.run_cut(sid, clock.now, "schedule")
    text = savings(await Presenter(c).cut_json(c.ledger.cut_run(report.cut_run_id)))["explanation"]["text"]
    assert "en tu alcancía «Viaje a Rosario» (USDC, 2,32 % anual): es la de tu meta" in text
    assert ("«Inversion» rinde más (USDT, 3,33 %), pero no es la de tu meta: si prefieres rendimiento, cámbialo tú. "
            f"{PROPOSAL_NOTE}") in text                                      # solo informa: la propuesta sigue siendo la meta


async def test_sin_alcancias_en_belo_propone_crear_una_sin_estimar(c, mcp, clock):
    mcp.vaults = {"vaults": []}
    sid = await real_owner(c)
    report = await c.pipeline.run_cut(sid, clock.now, "schedule")
    text = savings(await Presenter(c).cut_json(c.ledger.cut_run(report.cut_run_id)))["explanation"]["text"]
    assert "No tienes una alcancía en dólares en belo: te propongo crear una y poner ahí USD " in text
    assert "Rendiría" not in text and text.endswith(PROPOSAL_NOTE)


async def test_una_tasa_ilegible_no_se_estima(c, mcp, clock):
    mcp.vaults = {"vaults": [{"id": "v1", "details": {"name": "Viaje a Rosario"}, "balance": "5", "currencyCode": "USDT"}]}
    mcp.detail = {"v1": {"id": "v1", "balance": "5", "currencyCode": "USDT", "earned": {"month": "0"}}}
    sid = await real_owner(c)
    report = await c.pipeline.run_cut(sid, clock.now, "schedule")
    text = savings(await Presenter(c).cut_json(c.ledger.cut_run(report.cut_run_id)))["explanation"]["text"]
    assert "en tu alcancía «Viaje a Rosario» (USDT): es la de tu meta" in text
    assert "No pude leer su tasa, así que no estimo el rendimiento." in text and "Rendiría" not in text


async def test_si_belo_no_da_las_alcancias_no_se_propone_nada_y_el_corte_sigue(c, mcp, clock):
    sid = await real_owner(c)
    mcp.vaults = ToolFailure()
    report = await c.pipeline.run_cut(sid, clock.now, "schedule")
    cut = await Presenter(c).cut_json(c.ledger.cut_run(report.cut_run_id))
    text = savings(cut)["explanation"]["text"]
    assert "Te propongo" not in text and "crear una" not in text and text.endswith(PROPOSAL_NOTE)
    month = business_month(clock.now, "America/Lima")
    assert (await Presenter(c).summary(sid, month))["saving_advice"] is None


async def test_una_cuenta_propia_sin_vinculo_solo_invita_a_conectar_belo(c, mcp, clock):
    sid = c.ledger.create_space(kind="owner", provider="simulated", persona_key="owner", timezone="America/Lima",
                                ip_hash=None, now=c.clock())
    await c.seed_space(sid)                                              # el plan firmado: hay ahorro que ubicar
    assert await Presenter(c).saving_vaults(sid) is None
    adv = await Presenter(c).saving_advice_json(sid, 6_370)
    assert adv["kind"] == "connect" and adv["vault"] is None and adv["monthly_estimate"] is None
    assert adv["text"] == "Conecta tu belo para que te diga en qué alcancía rinde más tu ahorro."
    assert mcp.sessions == 0


async def test_con_belo_vinculado_pero_sin_alcancias_legibles_no_se_invita_a_conectar(c, mcp, clock):
    sid = await real_owner(c)
    mcp.vaults = ToolFailure()
    assert await Presenter(c).saving_advice_json(sid, 6_370) is None


# ------------------------------------------------------------------------------------------------ Telegram
async def test_el_aviso_del_corte_por_telegram_lleva_la_propuesta_en_una_linea(settings, clock, prices):
    c, tg, _verifier, _llm = make_tg(settings, clock, prices)
    space = await new_space(c)
    views = c.telegram_updates._views
    await c.controls.inject_income(space, 120_000, "USD", "a")
    await c.pipeline.observer.sync(space)
    report = await c.pipeline.run_cut(space, clock() + timedelta(seconds=1), "schedule")
    notice = await views.cut_notice(space, report.cut_run_id)
    lines = [ln for ln in notice.lines if "Te propongo poner" in ln]
    assert len(lines) == 1 and "«Viaje a Rosario» (USDC, 2,32 % anual)" in lines[0] and lines[0].endswith(ADVICE_NOTE)
    assert "\n" not in lines[0]
