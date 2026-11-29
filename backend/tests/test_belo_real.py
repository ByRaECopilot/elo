"""Datos reales de belo para cuentas owner vinculadas: cobros, gastos y corte en modo propuesta. El MCP va simulado."""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet

from apoyo.belo import mcp_normalize as norm
from apoyo.belo.mcp_link import ToolFailure
from apoyo.domain import business_month, iso
from apoyo.explain import PROPOSAL_NOTE
from apoyo.api.presenter import Presenter

from .helpers import make, new_space, run_income

KEY = Fernet.generate_key().decode()
BALANCES = [{"currency": "USDT", "available": "150.25"}, {"currency": "USD", "available": "2000.00"},
            {"currency": "ARS", "available": "1250.50"}]


def tx(i: str, typ: str, amount: str, when: str, *, cur: str = "USD", desc: str | None = None, **extra) -> dict:
    return {"id": i, "type": typ, "amount": amount, "currency": cur, "createdAt": when, "status": "success",
            "description": desc, **extra}


# 28-nov 10:00 en Lima. El mes de negocio empieza el 1-nov 05:00 UTC.
TXS = [
    tx("d1", "deposit", "1200.00", "2026-11-20T15:00:00Z", desc="Cliente de EE. UU."),
    tx("d2", "deposit", "800.00", "2026-11-25T15:00:00Z", cur="USDT", desc="Proyecto freelance"),
    tx("t1", "transfer", "10.00", "2026-11-26T15:00:00Z", direction="incoming", desc="Te mandó Ana"),
    tx("t2", "transfer", "50.00", "2026-11-26T16:00:00Z", direction="outgoing", desc="A mamá"),
    tx("p1", "payment", "25.00", "2026-11-26T17:00:00Z", desc="Uber"),
    tx("p2", "purchase", "30.50", "2026-11-27T17:00:00Z", desc="Supermercado Wong"),
    tx("x1", "airdrop-sorpresa", "5.00", "2026-11-27T18:00:00Z", desc="SECRETO-DE-LA-PERSONA"),
    {**tx("d3", "deposit", "999.00", "2026-11-27T19:00:00Z"), "status": "pending"},
    tx("d4", "deposit", "0.001", "2026-11-27T19:00:00Z"),
    tx("e1", "deposit", "40.00", "2026-11-27T19:00:00Z", cur="EUR"),
    tx("old", "deposit", "300.00", "2026-10-15T15:00:00Z", desc="Cobro del mes pasado"),
]


class FakeMcp:
    """MCP de belo: reparte `txs` por página y respeta `from`; registra cada llamada."""

    def __init__(self, txs=None, per_page=100):
        self.txs, self.per_page = list(txs if txs is not None else TXS), per_page
        self.calls: list[tuple[str, dict]] = []
        self.sessions = 0
        self.down = False

    async def call_tools(self, access_token, calls):
        self.sessions += 1
        out = []
        for name, args in calls:
            self.calls.append((name, args))
            if self.down:
                out.append(ToolFailure())
                continue
            if name == "belo_get_balances":
                out.append(BALANCES)
            elif name == "belo_list_transactions":
                since = args.get("from")
                rows = [t for t in self.txs if not since or t["createdAt"][:19] >= since[:19]]
                page, size = int(args.get("page", 1)), min(int(args.get("limit", 10)), self.per_page)
                chunk = rows[(page - 1) * size: page * size]
                out.append({"transactions": chunk} if chunk or page <= 3 else ToolFailure())   # más allá del final: error
            else:
                out.append({"vaults": []})
        return out

    def tx_calls(self):
        return [a for n, a in self.calls if n == "belo_list_transactions"]


@pytest.fixture
def mcp():
    return FakeMcp()


@pytest.fixture
def real_settings(settings, tmp_path):
    return replace(settings, belo_token_key=KEY, belo_link_db_path=str(tmp_path / "belo_link.sqlite"))


@pytest.fixture
def c(real_settings, clock, prices, mcp):
    return make(real_settings, clock, prices, belo_mcp_reader=mcp)


def link(c, space_id: str) -> None:
    """Un vínculo activo (como el que deja el callback o el operador)."""
    c.belo_link.store.save_tokens(space_id, {"access_token": "a", "refresh_token": "r", "client_id": "cid",
                                             "redirect_uri": "https://x/cb",
                                             "expires_at": iso(c.clock() + timedelta(hours=1))}, c.clock())


async def real_owner(c) -> str:
    sid = await new_space(c, kind="owner")           # plan de Lucía firmado; el simulador queda en cero
    link(c, sid)
    return sid


def movs(c, sid, **where):
    sql = "SELECT * FROM observed_movements WHERE space_id=?" + "".join(f" AND {k}=?" for k in where)
    return c.ledger.conn.execute(sql + " ORDER BY external_id", (sid, *where.values())).fetchall()


# ------------------------------------------------------------------------------------------ normalizador
def test_clasifica_cobros_y_pagos_e_ignora_tipos_desconocidos():
    b = norm.movements({"transactions": TXS})
    got = {m.id: (m.direction, m.amount_minor, m.currency, m.kind) for m in b.movements}
    assert got == {
        "d1": ("in", 120_000, "USD", "deposit"), "d2": ("in", 80_000, "USD", "deposit"),
        "t1": ("in", 1_000, "USD", "transfer_in"), "p1": ("out", 2_500, "USD", "payment"),
        "p2": ("out", 3_050, "USD", "purchase"), "old": ("in", 30_000, "USD", "deposit")}
    assert b.unknown_types == {"airdrop_sorpresa"}
    assert b.ignored_currencies == {"EUR"}


@pytest.mark.parametrize("item", [
    tx("a", "transfer", "5", "2026-11-01T00:00:00Z"),                          # transferencia sin sentido: no se adivina
    {**tx("a", "deposit", "5", "2026-11-01T00:00:00Z"), "createdAt": None},    # sin fecha
    {**tx("a", "deposit", "5", "2026-11-01T00:00:00Z"), "amount": "no-es-monto"},
    {**tx("a", "deposit", "5", "2026-11-01T00:00:00Z"), "status": "failed"},
    tx("a", "deposit", "0", "2026-11-01T00:00:00Z"),
])
def test_un_movimiento_dudoso_no_entra(item):
    assert norm.movements([item]).movements == []


def test_montos_decimales_exactos_sin_float():
    b = norm.movements([tx("a", "deposit", "0.1000000000000000055", "2026-11-01T00:00:00Z"),
                        tx("b", "deposit", "1234.569", "2026-11-01T00:00:00Z", cur="USDC")])
    assert [m.amount_minor for m in b.movements] == [10, 123_456]          # hacia abajo al centavo


# ------------------------------------------------------------------------------------------ sincronización
async def test_cobros_y_gastos_reales_entran_al_registro_con_su_clasificacion(c, mcp, clock):
    sid = await real_owner(c)
    assert await c.pipeline.observer.sync(sid) == 5
    rows = {r["external_id"]: r for r in movs(c, sid)}
    assert set(rows) == {"d1", "d2", "t1", "p1", "p2"}
    assert {r["provider"] for r in rows.values()} == {"mcp"}
    income = {k for k, r in rows.items() if r["classification"] == "income"}
    assert income == {"d1", "d2", "t1"}
    assert rows["p1"]["classification"] == rows["p2"]["classification"] == "other" and rows["p1"]["direction"] == "out"
    assert rows["d2"]["currency"] == "USD" and rows["d2"]["amount_minor"] == 80_000       # USDT cuenta como USD
    assert "SECRETO" not in rows["d1"]["raw_json"] and '"type": "deposit"' in rows["d1"]["raw_json"]


async def test_sincronizar_otra_vez_no_duplica_nada(c, mcp, clock):
    sid = await real_owner(c)
    await c.pipeline.observer.sync(sid)
    clock.advance(seconds=61)
    assert await c.pipeline.observer.sync(sid) == 0
    assert len(movs(c, sid)) == 5 and len(c.ledger.unplanned_incomes(sid)) == 3


async def test_cache_de_60_segundos_por_espacio_y_fresh_la_salta(c, mcp, clock):
    sid = await real_owner(c)
    await c.pipeline.observer.sync(sid)
    n = mcp.sessions
    clock.advance(seconds=30)
    await c.pipeline.observer.sync(sid)
    assert mcp.sessions == n                                   # dentro de 60 s: sin llamar a belo
    await c.pipeline.observer.sync(sid, fresh=True)
    assert mcp.sessions > n                                    # antes de un corte: lectura nueva
    n = mcp.sessions
    clock.advance(seconds=61)
    await c.pipeline.observer.sync(sid)
    assert mcp.sessions > n


async def test_pagina_hasta_agotar_y_pide_desde_el_inicio_del_periodo(c, mcp, clock):
    mcp.per_page = 2
    sid = await real_owner(c)
    await c.pipeline.observer.sync(sid)
    assert len(movs(c, sid)) == 5                             # todas las páginas, con 2 por página
    assert mcp.tx_calls()[0]["from"] == "2026-11-01T05:00:00.000Z"
    assert all(a["limit"] == 100 for a in mcp.tx_calls())


async def test_tipo_desconocido_solo_deja_su_nombre_en_el_log(c, mcp, caplog):
    sid = await real_owner(c)
    with caplog.at_level(logging.INFO):
        await c.pipeline.observer.sync(sid)
    assert "belo_tipo_ignorado airdrop_sorpresa" in caplog.text
    assert "SECRETO-DE-LA-PERSONA" not in caplog.text and "5.00" not in caplog.text


async def test_belo_caido_no_rompe_y_no_se_reintenta_en_cada_apertura(c, mcp, clock):
    sid = await real_owner(c)
    mcp.down = True
    assert await c.pipeline.observer.sync(sid) == 0
    n = mcp.sessions
    await c.pipeline.observer.sync(sid)
    assert mcp.sessions == n                                   # el fallo también se recuerda 60 s
    mcp.down = False
    clock.advance(seconds=61)
    assert await c.pipeline.observer.sync(sid) == 5


async def test_los_gastos_reales_se_categorizan_una_sola_vez(c, mcp):
    sid = await real_owner(c)
    await c.pipeline.observer.sync(sid)
    new = await c.expenses.ingest(sid)
    assert len(new) == 2
    rows = {r["counterparty"] or r["description"]: r for r in c.ledger.expenses.recent(sid)}
    assert rows["Uber"]["category"] == "transport" and rows["Uber"]["usd_minor"] == 2_500
    assert rows["Supermercado Wong"]["category"] == "food" and rows["Supermercado Wong"]["usd_minor"] == 3_050
    assert await c.expenses.ingest(sid) == []
    await c.pipeline.observer.sync(sid, fresh=True)
    assert await c.expenses.ingest(sid) == []


# ------------------------------------------------------------------------------------------ corte en modo propuesta
async def test_corte_real_deja_propuestas_y_no_mueve_dinero(c, mcp, clock):
    sid = await real_owner(c)
    report = await c.pipeline.run_cut(sid, clock.now, "schedule")
    assert report.outcome == "planned" and report.intent_ids
    cut = c.ledger.cut_run(report.cut_run_id)
    assert cut["base_minor"] == 201_000                                   # 1200 + 800 + 10: solo cobros reales
    statuses = c.ledger.intent_statuses(clock.now, space_id=sid)
    assert set(statuses.values()) == {"proposed"}
    # nada se evaluó ni se ejecutó: ni veredictos, ni inicios, ni salidas del simulador
    n = lambda t: c.ledger.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # noqa: E731
    assert n("policy_verdicts") == n("execution_starts") == n("execution_results") == 0
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM observed_movements WHERE classification='own_execution'").fetchone()[0] == 0
    assert c.ledger.unplanned_incomes(sid) == []
    again = await c.pipeline.run_cut(sid, clock.now + timedelta(minutes=1), "schedule")
    assert again.outcome == "no_income"                                   # los mismos cobros no se reparten dos veces


async def test_el_corte_lee_belo_sin_cache_antes_de_repartir(c, mcp, clock):
    sid = await real_owner(c)
    await c.pipeline.observer.sync(sid)
    mcp.txs.append(tx("late", "deposit", "100.00", "2026-11-28T14:00:00Z"))
    clock.advance(seconds=5)
    report = await c.pipeline.run_cut(sid, clock.now, "schedule")
    assert c.ledger.cut_run(report.cut_run_id)["base_minor"] == 211_000   # entró el cobro de hace segundos


async def test_las_propuestas_dicen_que_elo_no_mueve_dinero(c, mcp, clock):
    sid = await real_owner(c)
    report = await c.pipeline.run_cut(sid, clock.now, "schedule")
    cut = await Presenter(c).cut_json(c.ledger.cut_run(report.cut_run_id))
    assert PROPOSAL_NOTE == "Elo propone; todavía no mueve dinero en tu belo."
    assert PROPOSAL_NOTE in cut["explanation"] and "propongo" in cut["explanation"]
    assert {i["status"] for i in cut["intents"]} == {"proposed"}
    assert all(PROPOSAL_NOTE in i["explanation"]["text"] and i["execution"] is None and i["verdict"] is None
               for i in cut["intents"])
    kinds = {i["kind"] for i in cut["intents"]}
    assert {"own_payment", "support_transfer"} <= kinds
    assert not any("Pagué" in i["explanation"]["text"] or "Envié" in i["explanation"]["text"] for i in cut["intents"])


async def test_una_propuesta_no_se_puede_ejecutar_aunque_alguien_lo_intente(c, mcp, clock):
    sid = await real_owner(c)
    report = await c.pipeline.run_cut(sid, clock.now, "schedule")
    view = await c.guardian.execute_intent(report.intent_ids[0])
    assert view.status == "proposed"
    assert c.ledger.start_for_intent(report.intent_ids[0]) is None


async def test_la_propuesta_vence_con_el_mes(c, mcp, clock):
    sid = await real_owner(c)
    report = await c.pipeline.run_cut(sid, clock.now, "schedule")
    clock.advance(days=4)                                                 # 2-dic en Lima
    statuses = set(c.ledger.intent_statuses(clock.now, space_id=sid).values())
    assert statuses == {"expired"}
    j = Presenter(c).intent_json(report.intent_ids[0])
    assert "venció con el mes" in j["explanation"]["text"]


async def test_proposed_cuenta_como_comprometido_para_el_siguiente_corte(c, mcp, clock):
    sid = await real_owner(c)
    await c.pipeline.run_cut(sid, clock.now, "schedule")
    covered = c.ledger.covered_obligations(sid, clock.now)
    assert ("rent", business_month(clock.now, "America/Lima")) in covered


async def test_estado_de_la_propuesta_sobrevive_al_reinicio(c, mcp, clock, real_settings, prices):
    sid = await real_owner(c)
    report = await c.pipeline.run_cut(sid, clock.now, "schedule")
    c2 = make(real_settings, clock, prices, belo_mcp_reader=mcp)           # mismos archivos, proceso nuevo
    assert c2.ledger.status_of(report.intent_ids[0], clock.now) == "proposed"
    assert c2.real.proposals.is_proposal_cut(report.cut_run_id)


# ------------------------------------------------------------------------------------------ Tu mes y Panel
async def test_tu_mes_y_el_panel_reflejan_lo_real(c, mcp, clock):
    sid = await real_owner(c)
    p = Presenter(c)
    month = business_month(clock.now, "America/Lima")
    before = await p.summary(sid, month)
    assert before["data_source"] == "belo_real" and before["came_in"]["amount_minor"] == 201_000
    assert before["expenses"]["amount_minor"] == 5_550 and before["to_split"]["amount_minor"] == 201_000
    await c.pipeline.run_cut(sid, clock.now, "schedule")
    after = await p.summary(sid, month)
    assert after["to_split"]["amount_minor"] == 0 and after["proposed"]["amount_minor"] > 0
    assert after["proposal_mode"] is True and "todavía no mueve dinero en tu belo" in after["text"]
    labels = {line["key"]: line["label"] for line in after["lines"]}
    assert labels["own_payments"] == "Tus pagos (propuesta)" and "pending_ok" not in labels
    assert after["came_in"]["amount_minor"] - sum(
        line["amount"]["amount_minor"] for line in after["lines"] if line["sign"] == "-") == after["free"]["amount_minor"]
    state = await p.state(sid)
    assert state["data_source"] == "belo_real" and state["proposal_mode"] and state["simulated"] is False
    assert state["balances"]["spendable"]["amount_minor"] == 215_025                   # USD + USDT, ARS aparte


# ------------------------------------------------------------------------------------------ lo que NO cambia
async def test_la_demo_y_las_cuentas_sin_vinculo_siguen_con_el_simulador(c, mcp, clock):
    demo = await new_space(c)                                              # Lucía
    plain = await new_space(c, kind="owner")                               # owner sin vínculo ni historia real
    for sid in (demo, plain):
        assert not c.real.active(sid)
    report = await run_income(c, demo, "r1")
    assert report.outcome == "planned"
    statuses = set(c.ledger.intent_statuses(clock.now, space_id=demo).values())
    assert "proposed" not in statuses and "executed" in statuses
    assert (await Presenter(c).state(demo))["data_source"] == "simulated"
    assert (await Presenter(c).summary(demo, business_month(clock.now, "America/Lima")))["proposal_mode"] is False
    assert mcp.sessions == 0                                               # ni una sola lectura a belo
    assert not c.ledger.has_provider_movements(demo, "mcp")
    assert c.reader.provider == "simulated"


async def test_sin_vinculo_configurado_todo_es_simulador(settings, clock, prices):
    c = make(settings, clock, prices)
    assert c.real is None and c.belo_link is None
    sid = await new_space(c)
    assert (await run_income(c, sid)).outcome == "planned"
    assert "executed" in c.ledger.intent_statuses(clock.now, space_id=sid).values()


async def test_el_espacio_sigue_en_modo_propuesta_si_el_vinculo_se_pierde(c, mcp, clock):
    sid = await real_owner(c)
    await c.pipeline.observer.sync(sid)
    c.belo_link.disconnect(sid)                                            # desconecta o vence el refresh_token
    assert c.real.active(sid)                                              # ya hay historia real: no vuelve al simulador
    await c.pipeline.observer.sync(sid, fresh=True)                        # sin vínculo: no lee y no rompe
    report = await c.pipeline.run_cut(sid, clock.now, "schedule")
    assert report.outcome == "planned"
    assert set(c.ledger.intent_statuses(clock.now, space_id=sid).values()) == {"proposed"}


# ------------------------------------------------------------------------------------------ API
async def test_los_controles_de_la_demo_no_existen_en_un_espacio_real(real_settings, clock, prices, mcp):
    from fastapi.testclient import TestClient

    from apoyo.app import create_app
    from .conftest import ORIGIN
    from .test_f17_auth import FakeIdentity, as_api, login, tok

    app = create_app(real_settings, clock=clock, prices=prices, id_verifier=FakeIdentity(), belo_mcp_reader=mcp)
    with TestClient(app, base_url=ORIGIN) as client:
        api = as_api(client, login(client, tok()).json())
        sid = client.get("/api/v1/session").json()["space_id"]
        link(app.state.container, sid)
        assert api.collect().status_code == 404
        assert api.post("/demo/card-purchase").status_code == 404
        cut = api.post("/demo/cut", {"in_seconds": 10})                           # «Simular corte»: no existe con belo real
        assert cut.status_code == 409 and cut.json()["error"]["code"] == "DEMO_CUT_NOT_FOR_REAL"
        body = api.get("/state").json()
        assert body["data_source"] == "belo_real" and body["simulated"] is False
        assert api.get("/period").json()["collected"]["amount_minor"] == 201_000
        exp = api.get("/expenses").json()
        assert exp["total"]["amount_minor"] == 5_550 and len(exp["expenses"]) == 2


# ------------------------------------------------------------------------------------------ sin vínculo: nunca un 500
async def test_state_sin_vinculo_no_revienta_y_marca_el_saldo_no_disponible(c, mcp, clock):
    sid = await real_owner(c)
    await c.pipeline.observer.sync(sid)                                    # ya hay historia real: el lector sigue siendo belo
    c.belo_link.disconnect(sid)                                            # POST /belo/disconnect: la fila desaparece
    state = await Presenter(c).state(sid)                                  # antes: ReauthRequired("sin vínculo") => 500
    assert state["data_source"] == "belo_real"
    assert state["balances"]["spendable"] is None and state["balances"]["free"] is None
    assert state["balances"]["goal"]["amount"]["amount_minor"] == 0 and state["balances"]["goal"]["progress_bps"] == 0
    assert state["capabilities"] == []                                     # sin vínculo no puede nada


async def test_ordenes_y_decisiones_sin_vinculo_no_inventan_el_progreso_de_la_meta(c, mcp, clock):
    sid = await real_owner(c)
    await c.pipeline.observer.sync(sid)
    c.belo_link.disconnect(sid)
    p = Presenter(c)
    assert await p.goal_progress_text(sid) is None
    assert (await p.goal_amount(sid)).amount_minor == 0


async def test_el_endpoint_state_responde_200_sin_vinculo_y_la_tarjeta_pide_reconectar(real_settings, clock, prices, mcp):
    from fastapi.testclient import TestClient

    from apoyo.app import create_app
    from .conftest import ORIGIN
    from .test_f17_auth import FakeIdentity, as_api, login, tok

    app = create_app(real_settings, clock=clock, prices=prices, id_verifier=FakeIdentity(), belo_mcp_reader=mcp)
    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as client:
        api = as_api(client, login(client, tok()).json())
        sid = client.get("/api/v1/session").json()["space_id"]
        link(app.state.container, sid)
        await app.state.container.pipeline.observer.sync(sid)
        assert api.post("/belo/disconnect", {}).status_code == 200
        res = api.get("/state")
        assert res.status_code == 200
        assert res.json()["balances"]["spendable"] is None
        assert api.get("/belo/summary").json() == {"connected": False, "reauth": False}   # la tarjeta ofrece conectar de nuevo
        for path in ("/period", "/expenses"):
            assert api.get(path).status_code == 200, path
