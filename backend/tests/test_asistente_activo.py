"""«Asistente activo»: con belo real y transferencias habilitadas el corte ejecuta; apagado, propone como siempre. Encender y
repartir ahora exigen la aceptación escrita, que verifica el servidor."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from apoyo.app import create_app
from apoyo.assistant import accept_text_for, text_matches
from apoyo.domain.ports import TransferPrepared, TransferRefused, WebActor
from apoyo.ledger import sha256
from apoyo.pipeline import ManualCutRefused
from apoyo.scheduler import Scheduler

from apoyo.demo import TEAM_DEMO_AMOUNT_MINOR

from .conftest import ORIGIN
from .helpers import make
from .test_repartir_ahora import SESSION, cuts, intents, owner_space

END_OF_MONTH_RUN = datetime(2026, 11, 30, 23, 30, tzinfo=UTC)
FULL_SUPPORT = 5_143 + 11_429                                  # lo que pide el apoyo del plan de Lucía, en USD mínimas


class FakeTransfers:
    """El escritorio de transferencias de belo: cotiza lo que se le pida salvo las monedas de `refuse_currencies`."""

    def __init__(self, refuse_currencies: set[str] | None = None) -> None:
        self.refuse_currencies = refuse_currencies or set()
        self.prepared: list[int] = []
        self.linked: list[tuple[str, str, str]] = []

    def routes(self, space_id: str) -> bool:
        return True

    async def prepare(self, space_id, *, kind, address, amount_minor, currency):
        if currency in self.refuse_currencies:
            return TransferRefused("propose", "NO_RAIL", "Sin riel.")
        self.prepared.append(amount_minor)
        return TransferPrepared(f"ref-{len(self.prepared)}", "cotizado")

    def link(self, order_ref, intent_id, key):
        self.linked.append((order_ref, intent_id, key))


def go_real(c, transfers: FakeTransfers | None = None) -> FakeTransfers:
    """Hace que el espacio de prueba cuente como belo real (el simulador sigue poniendo el dinero)."""
    transfers = transfers or FakeTransfers()
    c.pipeline._real_space = lambda sid: True
    c.pipeline.transfers = transfers
    c.real = SimpleNamespace(active=lambda sid: True)
    c.transfers = transfers
    return transfers


def executed(c, sid) -> int:
    return c.ledger.conn.execute("SELECT COUNT(*) FROM execution_starts").fetchone()[0]


def accept(c, sid, preview_total: int) -> str:
    return accept_text_for(preview_total)


# ------------------------------------------------------------------------------------------------ el texto
def test_el_texto_de_aceptacion_ignora_mayusculas_espacios_y_parentesis_pero_no_el_monto():
    assert accept_text_for(16_572) == "Acepto transferir 165.72 USDT a otras cuentas"
    assert accept_text_for(120_000) == "Acepto transferir 1200.00 USDT a otras cuentas"
    for ok in ("Acepto transferir 165.72 USDT a otras cuentas", "  acepto   TRANSFERIR 165.72 usdt a otras cuentas ",
               "ACEPTO TRANSFERIR 165.72 USDT A OTRAS CUENTAS"):
        assert text_matches(ok, 16_572)
    for bad in (None, "", "Acepto", "Acepto transferir 165.73 USDT a otras cuentas",
                "Acepto transferir 165.72 PEN a otras cuentas", "Acepto transferir 165.72 USDT a otras cuentas.",
                "Acepto transferir 165.72 (USDT) a otras cuentas", "Acepto transferir 16572 USDT a otras cuentas"):
        assert not text_matches(bad, 16_572)


def test_es_la_misma_frase_y_la_misma_comparacion_que_al_aprobar_una_transferencia():
    from apoyo.guardian import normalize_acceptance
    from apoyo.assistant import normalize_acceptance as used
    assert used is normalize_acceptance                                  # una sola normalización en todo
    assert accept_text_for(500) == "Acepto transferir 5.00 USDT a otras cuentas"      # = TransferService.acceptance_phrase


# ------------------------------------------------------------------------------------------------ apagado = propone
async def test_con_el_asistente_apagado_el_corte_real_propone_y_no_ejecuta(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    fake = go_real(c)
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    report = await c.pipeline.run_now(sid, SESSION)                      # apagado: no pide aceptación
    assert report.outcome == "planned" and len(report.intent_ids) == 5
    assert executed(c, sid) == 0 and fake.prepared == [] and fake.linked == []
    assert not any(r["status"] == "executed" for r in c.ledger.intents_with_status(sid, clock()))
    assert c.assistant.is_active(sid) is False


async def test_encendido_sin_transferencias_habilitadas_tambien_propone(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    go_real(c)
    c.pipeline.transfers = SimpleNamespace(routes=lambda s: False)       # ORDERS_TRANSFER_ENABLED apagado
    c.assistant.enable(sid, accept_text_for(1), 1, SESSION, clock())
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    assert (await c.pipeline.run_now(sid, SESSION)).outcome == "planned"
    assert executed(c, sid) == 0


# ------------------------------------------------------------------------------------------------ encendido = ejecuta
async def test_encendido_sin_aceptacion_o_con_otro_monto_no_ejecuta_nada(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    go_real(c)
    c.assistant.enable(sid, accept_text_for(1), 1, SESSION, clock())
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    for given in (None, "", "Acepto transferir 1.00 USDT a otras cuentas", "si, acepto"):
        with pytest.raises(ManualCutRefused) as e:
            await c.pipeline.run_now(sid, SESSION, given)
        assert (e.value.code, e.value.status) == ("ACCEPT_REQUIRED", 422)
        assert e.value.details[0]["code"] == "ACCEPT_MISMATCH" and "expected" in e.value.details[0]
    assert cuts(c, sid) == [] and executed(c, sid) == 0 and intents(c, sid, "support_transfer") == []


async def test_encendido_con_aceptacion_ejecuta_y_deja_el_texto_registrado(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    fake = go_real(c)
    c.assistant.enable(sid, accept_text_for(1), 1, SESSION, clock())
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    await c.pipeline.observer.sync(sid)
    preview = await c.pipeline.preview(sid, clock())
    total = c.pipeline.transfer_total(sid, preview.moves)
    report = await c.pipeline.run_now(sid, SESSION, f"  acepto TRANSFERIR {total // 100}.{total % 100:02d} usdt a otras cuentas")
    assert report.outcome == "planned" and executed(c, sid) > 0
    assert {r["status"] for r in c.ledger.intents_with_status(sid, clock()) if r["kind"] != "savings_conversion"} == {"executed"}
    assert len(fake.prepared) == 4 and len(fake.linked) == 4             # cada movimiento pidió su cotización y se ligó
    savings = [r for r in c.ledger.intents_with_status(sid, clock()) if r["kind"] == "savings_conversion"]
    assert savings and savings[0]["status"] != "executed"                # el ahorro no va por transferencias: queda propuesto
    kinds = [e["kind"] for e in c.assistant.events(sid)]
    assert kinds == ["enabled", "run_now_accepted"]


async def test_el_corte_programado_siguiente_no_paga_doble_tras_un_reparto_con_asistente(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    go_real(c)
    c.assistant.enable(sid, accept_text_for(1), 1, SESSION, clock())
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    await c.pipeline.observer.sync(sid)
    total = c.pipeline.transfer_total(sid, (await c.pipeline.preview(sid, clock())).moves)
    await c.pipeline.run_now(sid, SESSION, accept_text_for(total))
    before = executed(c, sid)
    support = {(r["beneficiary_id"], r["amount_minor"]) for r in intents(c, sid, "support_transfer")}
    await c.controls.inject_income(sid, 50_000, "USD", "i2")
    clock.now = END_OF_MONTH_RUN
    await Scheduler(c.pipeline, c.ledger, settings, clock).tick()        # el programado ejecuta sin pedir aceptación
    scheduled = [r for r in cuts(c, sid) if r["trigger"] == "schedule"]
    assert len(scheduled) == 1 and scheduled[0]["outcome"] == "planned"
    assert {(r["beneficiary_id"], r["amount_minor"]) for r in intents(c, sid, "support_transfer")} == support
    assert executed(c, sid) >= before                                    # y no repite el apoyo del mes


async def test_lo_que_supera_el_tope_de_ok_espera_la_decision_y_no_se_ejecuta_antes(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock, wide_caps=False)                   # tope de OK del plan: USD 100
    go_real(c)
    c.assistant.enable(sid, accept_text_for(1), 1, SESSION, clock())
    await c.controls.inject_income(sid, 200_000, "USD", "i1")
    await c.pipeline.observer.sync(sid)
    total = c.pipeline.transfer_total(sid, (await c.pipeline.preview(sid, clock())).moves)
    await c.pipeline.run_now(sid, SESSION, accept_text_for(total))
    by_purpose = {r["purpose"]: r for r in intents(c, sid, "support_transfer")}
    small, big = by_purpose["luz y gas"], by_purpose["cuota de la facultad"]      # USD 51,43 y USD 114,29
    assert small["status"] == "executed"
    assert big["status"] == "pending_approval"                                     # supera el tope: espera el OK
    starts = {r["intent_id"] for r in c.ledger.conn.execute("SELECT intent_id FROM execution_starts")}
    assert big["id"] not in starts
    approval = c.ledger.approval_for_intent(big["id"])
    view = await c.guardian.decide_approval(sid, WebActor(SESSION), approval["id"], "approve")
    assert view.status in ("executed", "queued") or view.intent_id == big["id"]
    assert big["id"] in {r["intent_id"] for r in c.ledger.conn.execute("SELECT intent_id FROM execution_starts")}


async def test_lo_que_belo_no_cotiza_queda_como_propuesta_y_no_se_ejecuta(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    fake = go_real(c, FakeTransfers(refuse_currencies={"ARS", "PEN"}))    # como el escritorio real: solo USD a un tag de belo
    c.assistant.enable(sid, accept_text_for(1), 1, SESSION, clock())
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    await c.pipeline.observer.sync(sid)
    total = c.pipeline.transfer_total(sid, (await c.pipeline.preview(sid, clock())).moves)
    report = await c.pipeline.run_now(sid, SESSION, accept_text_for(total))
    assert report.outcome == "planned" and fake.linked == [] and executed(c, sid) == 0
    assert not any(r["status"] == "executed" for r in c.ledger.intents_with_status(sid, clock()))


async def test_el_kill_switch_y_la_pausa_frenan_tambien_con_el_asistente(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    go_real(c)
    c.assistant.enable(sid, accept_text_for(1), 1, SESSION, clock())
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    c.ledger.add_pause(sid, True, SESSION, clock())
    with pytest.raises(ManualCutRefused) as e:
        await c.pipeline.run_now(sid, SESSION, "x")
    assert e.value.code == "AGENT_PAUSED" and executed(c, sid) == 0 and cuts(c, sid) == []


# ------------------------------------------------------------------------------------------------ HTTP
def client_for(app, c, sid):
    token = "tok-owner"
    csrf = c.csrf_for(token)
    c.ledger.create_session(sid_hash=sha256(token), space_id=sid, csrf_hash=sha256(csrf), now=c.clock(),
                            expires=c.clock() + timedelta(days=1))
    client = TestClient(app, base_url=ORIGIN)
    client.cookies.set(c.cookie_name, token)
    return client, {"Origin": ORIGIN, "X-CSRF-Token": csrf}


def real_app(settings, clock, prices):
    app = create_app(settings, clock=clock, prices=prices)
    c = app.state.container
    sid = asyncio.run(owner_space(c, clock))
    go_real(c)
    return app, c, sid


def test_encender_el_asistente_exige_la_aceptacion_del_total_mensual(settings, clock, prices):
    app, c, sid = real_app(settings, clock, prices)
    client, h = client_for(app, c, sid)
    with client:
        view = client.get("/api/v1/assistant").json()
        assert view["active"] is False and view["available"] is True
        total = view["plan_total"]["amount_minor"]
        assert view["accept_text"] == accept_text_for(total)
        for body in ({"active": True}, {"active": True, "accept_text": ""},
                     {"active": True, "accept_text": "Acepto transferir 1.00 USDT a otras cuentas"}):
            r = client.put("/api/v1/assistant", json=body, headers=h)
            assert r.status_code == 422 and r.json()["error"]["code"] == "ACCEPT_REQUIRED", r.text
            assert r.json()["error"]["details"][0]["expected"] == view["accept_text"]
        assert client.get("/api/v1/assistant").json()["active"] is False
        r = client.put("/api/v1/assistant", json={"active": True, "accept_text": view["accept_text"].upper()}, headers=h)
        assert r.status_code == 200 and r.json()["active"] is True
        assert c.assistant.is_active(sid)
        off = client.put("/api/v1/assistant", json={"active": False}, headers=h)
        assert off.status_code == 200 and off.json()["active"] is False and not c.assistant.is_active(sid)


def test_sin_transferencias_habilitadas_no_se_puede_encender(settings, clock, prices):
    app, c, sid = real_app(settings, clock, prices)
    c.real = None                                                        # sin datos reales de belo (o sin transferencias)
    client, h = client_for(app, c, sid)
    with client:
        r = client.put("/api/v1/assistant", json={"active": True, "accept_text": "x"}, headers=h)
        assert r.status_code == 409 and r.json()["error"]["code"] == "ASSISTANT_UNAVAILABLE"
        assert not c.assistant.is_active(sid)
        assert client.put("/api/v1/assistant", json={"active": True}, headers={"Origin": ORIGIN}).status_code == 403   # sin CSRF


def test_repartir_ahora_por_http_con_asistente_exige_el_texto_y_el_periodo_lo_trae(settings, clock, prices):
    app, c, sid = real_app(settings, clock, prices)
    c.assistant.enable(sid, accept_text_for(1), 1, SESSION, clock())
    asyncio.run(c.controls.inject_income(sid, 120_000, "USD", "i1"))
    client, h = client_for(app, c, sid)
    with client:
        preview = client.get("/api/v1/period").json()["preview"]
        assert preview["assisted"] is True and preview["accept_text"] == accept_text_for(preview["transfer_total"]["amount_minor"])
        r = client.post("/api/v1/cuts/run-now", headers=h)
        assert r.status_code == 422 and r.json()["error"]["code"] == "ACCEPT_REQUIRED"
        assert cuts(c, sid) == [] and executed(c, sid) == 0
        ok = client.post("/api/v1/cuts/run-now", json={"accept_text": preview["accept_text"]}, headers=h)
        assert ok.status_code == 200, ok.text
        assert ok.json()["outcome"] == "planned" and executed(c, sid) > 0


# ------------------------------------------------------------------------------------------------ el corte de prueba no entra
def test_el_corte_de_prueba_no_existe_con_belo_real_aunque_el_asistente_este_activo(settings, clock, prices):
    app, c, sid = real_app(settings, clock, prices)
    c.assistant.enable(sid, accept_text_for(1), 1, SESSION, clock())
    asyncio.run(c.controls.inject_income(sid, 120_000, "USD", "i1"))
    client, h = client_for(app, c, sid)
    with client:
        r = client.post("/api/v1/demo/cut", json={"in_seconds": 10}, headers=h)
        assert r.status_code == 409 and r.json()["error"]["code"] == "DEMO_CUT_NOT_FOR_REAL"
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM demo_cut_requests").fetchone()[0] == 0
    clock.advance(seconds=30)
    asyncio.run(Scheduler(c.pipeline, c.ledger, settings, clock).tick())
    assert cuts(c, sid) == [] and executed(c, sid) == 0


# ------------------------------------------------------------------------------------------------ el total aceptado ata al corte
async def test_si_el_total_crece_despues_de_aceptar_no_se_ejecuta_nada(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    go_real(c)
    c.assistant.enable(sid, accept_text_for(1), 1, SESSION, clock())
    await c.controls.inject_income(sid, 120_000, "USD", "i1")            # un cobro común: no toca al equipo
    await c.pipeline.observer.sync(sid)
    total = c.pipeline.transfer_total(sid, (await c.pipeline.preview(sid, clock())).moves)
    assert total == 0
    original = c.pipeline._require_acceptance

    async def accept_then_team_income(*a, **k):
        got = await original(*a, **k)
        await c.controls.inject_income(sid, 80_000, "USD", "i2", counterparty="Proyecto con agencia")   # llega el cobro del equipo
        return got

    c.pipeline._require_acceptance = accept_then_team_income
    with pytest.raises(ManualCutRefused) as e:
        await c.pipeline.run_now(sid, SESSION, accept_text_for(total))
    assert (e.value.code, e.value.status) == ("ACCEPT_STALE", 409)
    assert executed(c, sid) == 0 and c.ledger.conn.execute("SELECT COUNT(*) FROM intents").fetchone()[0] == 0
    (cut,) = cuts(c, sid)
    assert (cut["outcome"], cut["error_code"]) == ("error", "ACCEPT_STALE")
    clock.advance(seconds=30)                                            # el scheduler tampoco lo corre después
    await Scheduler(c.pipeline, c.ledger, settings, clock).tick()
    assert executed(c, sid) == 0 and c.ledger.conn.execute("SELECT COUNT(*) FROM intents").fetchone()[0] == 0
    # con el total nuevo aceptado, sí corre
    c.pipeline._require_acceptance = original
    await c.pipeline.observer.sync(sid)
    clock.advance(minutes=2)
    new_total = c.pipeline.transfer_total(sid, (await c.pipeline.preview(sid, clock())).moves)
    assert new_total == TEAM_DEMO_AMOUNT_MINOR
    assert (await c.pipeline.run_now(sid, SESSION, accept_text_for(new_total))).outcome == "planned"


# ------------------------------------------------------------------------------------------------ solo cuenta lo que se transfiere
async def test_el_total_aceptado_solo_cuenta_lo_que_de_verdad_se_transfiere(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    await c.controls.inject_income(sid, 120_000, "USD", "i1", counterparty="Proyecto con agencia")
    await c.pipeline.observer.sync(sid)
    moves = (await c.pipeline.preview(sid, clock())).moves
    kinds = {(m.kind, m.pay.currency) for m in moves}
    assert {("own_payment", "PEN"), ("support_transfer", "ARS"), ("support_transfer", "USD")} <= kinds
    assert sum(m.debit.amount_minor for m in moves) > TEAM_DEMO_AMOUNT_MINOR                  # lo demás es mucho más
    assert c.pipeline.transfer_total(sid, moves) == TEAM_DEMO_AMOUNT_MINOR                     # solo USD a un tag de belo
    assert await c.pipeline.plan_month_total(sid) == TEAM_DEMO_AMOUNT_MINOR


async def test_que_movimientos_salen_por_transferencia(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    by_kind = {}
    for d in c.ledger.destinations(sid):
        by_kind.setdefault(d["kind"], d["id"])
    out = c.pipeline.moves_out
    assert out(sid, "support_transfer", "USD", by_kind["belo_tag"])
    assert not out(sid, "support_transfer", "PEN", by_kind["belo_tag"])                          # otra moneda: propuesta
    assert not out(sid, "support_transfer", "USD", by_kind["bank_account"])                      # un banco: propuesta
    assert not out(sid, "own_payment", "USD", by_kind["biller"])                                 # un servicio: propuesta
    assert not out(sid, "savings_conversion", "USD", by_kind["belo_tag"])                        # el ahorro propio no es «otra cuenta»
    assert not out(sid, "support_transfer", "USD", None)
