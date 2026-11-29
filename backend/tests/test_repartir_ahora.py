"""«Repartir ahora»: el mismo corte del plan a pedido de la persona, con sus guardas fail-closed y sin pagar doble."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apoyo.app import create_app
from apoyo.domain import MandateRules, iso
from apoyo.ledger import sha256
from apoyo.pipeline import ManualCutRefused
from apoyo.scheduler import Scheduler

from .conftest import ORIGIN
from .helpers import make, new_space

SESSION = "s-owner"
END_OF_MONTH_RUN = datetime(2026, 11, 30, 23, 30, tzinfo=UTC)         # 30-nov 18:30 en Lima: ya pasó el corte de fin de mes
DEC_15_CUT = datetime(2026, 12, 15, 23, 0, tzinfo=UTC)                # 15-dic 18:00 en Lima


async def owner_space(c, clock, *, wide_caps: bool = True) -> str:
    """Una cuenta `owner` con el plan de Lucía firmado. Con `wide_caps` el tope por envío y el de OK no frenan los pagos."""
    sid = await new_space(c, kind="owner")
    if wide_caps:
        rules = MandateRules.from_json(c.ledger.latest_mandate(sid)["rules_json"]).model_copy(
            update={"per_move_cap_minor": 1_000_000, "approval_threshold_minor": 1_000_000})
        c.ledger.add_mandate(space_id=sid, rules=rules, source="form", session_id=None, now=clock())
    c.ledger.create_session(sid_hash=SESSION, space_id=sid, csrf_hash="x", now=clock(), expires=clock() + timedelta(days=30))
    return sid


def cuts(c, sid):
    return c.ledger.conn.execute("SELECT * FROM cut_runs WHERE space_id=? ORDER BY scheduled_for", (sid,)).fetchall()


def intents(c, sid, kind):
    return [r for r in c.ledger.intents_with_status(sid, c.clock()) if r["kind"] == kind]


async def refused(c, sid) -> ManualCutRefused:
    with pytest.raises(ManualCutRefused) as e:
        await c.pipeline.run_now(sid, SESSION)
    return e.value


# ------------------------------------------------------------------------------------------------ el mismo corte
async def test_repartir_ahora_corre_el_mismo_corte_con_sus_pagos(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    report = await c.pipeline.run_now(sid, SESSION)
    assert report.outcome == "planned" and len(report.intent_ids) == 5
    (cut,) = cuts(c, sid)
    assert (cut["trigger"], cut["outcome"], cut["scheduled_for"]) == ("demo", "planned", iso(clock()))
    assert cut["demo_request_id"] and cut["base_minor"] == 120_000
    assert {r["status"] for r in c.ledger.intents_with_status(sid, clock())} == {"executed"}
    assert len(intents(c, sid, "own_payment")) == 2 and len(intents(c, sid, "support_transfer")) == 2


async def test_lo_que_supera_el_tope_espera_el_ok_igual_que_en_el_corte_programado(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock, wide_caps=False)                   # topes del plan de Lucía; el cobro no alcanza para todo
    await c.controls.inject_income(sid, 40_000, "USD", "i1")
    await c.pipeline.run_now(sid, SESSION)
    statuses = {r["obligation_key"] or r["purpose"]: r["status"] for r in c.ledger.intents_with_status(sid, clock())}
    assert statuses["rent"] != "executed" and statuses["phone_internet"] == "executed"


# ------------------------------------------------------------------------------------------------ nunca pago doble
async def test_el_corte_programado_siguiente_no_paga_otra_vez_el_apoyo_del_mes(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    await c.pipeline.run_now(sid, SESSION)
    support_after_manual = {(r["beneficiary_id"], r["business_month"]): r["amount_minor"] for r in intents(c, sid, "support_transfer")}
    assert len(support_after_manual) == 2
    await c.controls.inject_income(sid, 50_000, "USD", "i2")             # entra otro cobro antes del fin de mes
    clock.now = END_OF_MONTH_RUN
    await Scheduler(c.pipeline, c.ledger, settings, clock).tick()
    scheduled = [r for r in cuts(c, sid) if r["trigger"] == "schedule"]
    assert len(scheduled) == 1 and scheduled[0]["outcome"] == "planned" and scheduled[0]["base_minor"] == 50_000
    support = intents(c, sid, "support_transfer")
    assert len(support) == 2                                             # ningún apoyo nuevo: el del mes ya estaba comprometido
    assert {(r["beneficiary_id"], r["business_month"]): r["amount_minor"] for r in support} == support_after_manual
    own = [(r["obligation_key"], r["obligation_month"]) for r in intents(c, sid, "own_payment")]
    assert len(own) == len(set(own))                                     # tampoco un pago propio repetido


async def test_dos_repartos_manuales_el_mismo_dia_no_pagan_el_apoyo_dos_veces(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    await c.pipeline.run_now(sid, SESSION)
    clock.advance(minutes=5)
    await c.controls.inject_income(sid, 30_000, "USD", "i2")
    await c.pipeline.run_now(sid, SESSION)
    assert len(intents(c, sid, "support_transfer")) == 2


# ------------------------------------------------------------------------------------------------ próximo corte
async def test_con_el_mes_repartido_el_proximo_corte_es_el_del_mes_siguiente(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    assert c.pipeline.next_cut(sid, clock())[0] == datetime(2026, 11, 30, 23, 0, tzinfo=UTC)
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    await c.pipeline.run_now(sid, SESSION)
    assert c.pipeline.month_settled_by_manual_cut(sid, clock())
    assert c.pipeline.next_cut(sid, clock()) == (DEC_15_CUT, "schedule")


async def test_el_corte_programado_normal_no_cambia_el_proximo_corte(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    await c.pipeline.run_cut(sid, clock(), "schedule")                   # un corte programado que pagó todo
    assert not c.pipeline.month_settled_by_manual_cut(sid, clock())
    assert c.pipeline.next_cut(sid, clock())[0] == datetime(2026, 11, 30, 23, 0, tzinfo=UTC)


async def test_con_saldo_pendiente_se_mantiene_la_fecha_y_la_vista_previa_pide_solo_lo_que_falta(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    await c.controls.inject_income(sid, 60_000, "USD", "i1")             # alcanza para los pagos propios y poco apoyo
    report = await c.pipeline.run_now(sid, SESSION)
    assert report.outcome == "planned"
    sent = {r["beneficiary_id"]: r["amount_minor"] for r in intents(c, sid, "support_transfer")}
    full = 5_143 + 11_429                                                # USD 51,43 + USD 114,29 que pide el plan
    assert sum(sent.values()) < full                                     # quedó apoyo sin pagar
    assert not c.pipeline.month_settled_by_manual_cut(sid, clock())
    assert c.pipeline.next_cut(sid, clock())[0] == datetime(2026, 11, 30, 23, 0, tzinfo=UTC)
    await c.controls.inject_income(sid, 100_000, "USD", "i2")
    await c.pipeline.observer.sync(sid)
    preview = await c.pipeline.preview(sid, clock())
    support = {m.beneficiary_id: m for m in preview.moves if m.kind == "support_transfer"}
    assert support, "el apoyo que faltó vuelve a la vista previa"
    for ben, move in support.items():
        assert 0 < move.required.amount_minor and move.required.amount_minor + sent.get(ben, 0) <= full   # lo que falta, no el mes entero
    assert sum(m.required.amount_minor for m in support.values()) + sum(sent.values()) == full


async def test_un_pago_propio_del_mes_sin_cubrir_mantiene_la_fecha(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock, wide_caps=False)                   # el alquiler no se ejecuta: el mes no queda repartido
    await c.controls.inject_income(sid, 40_000, "USD", "i1")
    await c.pipeline.run_now(sid, SESSION)
    assert not c.pipeline.month_settled_by_manual_cut(sid, clock())
    assert c.pipeline.next_cut(sid, clock())[0] == datetime(2026, 11, 30, 23, 0, tzinfo=UTC)


# ------------------------------------------------------------------------------------------------ guardas
async def test_una_demo_no_usa_repartir_ahora(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c)
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    err = await refused(c, sid)
    assert (err.code, err.status) == ("NOT_OWNER", 403) and cuts(c, sid) == []


async def test_sin_plan_firmado_no_hay_reparto(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c, seed=False, kind="owner")
    c.ledger.create_session(sid_hash=SESSION, space_id=sid, csrf_hash="x", now=clock(), expires=clock() + timedelta(days=1))
    err = await refused(c, sid)
    assert err.code == "NO_MANDATE" and cuts(c, sid) == []


async def test_el_kill_switch_frena_el_reparto_sin_registrar_nada(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    Path(settings.kill_switch_file).write_text("1")
    err = await refused(c, sid)
    assert err.code == "KILL_SWITCH" and cuts(c, sid) == [] and intents(c, sid, "own_payment") == []


async def test_la_pausa_del_agente_frena_el_reparto_sin_registrar_nada(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    c.ledger.add_pause(sid, True, SESSION, clock())
    err = await refused(c, sid)
    assert err.code == "AGENT_PAUSED" and cuts(c, sid) == []
    c.ledger.add_pause(sid, False, SESSION, clock())
    assert (await c.pipeline.run_now(sid, SESSION)).outcome == "planned"


async def test_dos_clics_a_la_vez_son_un_solo_corte(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    results = await asyncio.gather(c.pipeline.run_now(sid, SESSION), c.pipeline.run_now(sid, SESSION),
                                   return_exceptions=True)
    done = [r for r in results if not isinstance(r, Exception)]
    errors = [r for r in results if isinstance(r, ManualCutRefused)]
    assert len(done) == 1 and len(errors) == 1 and errors[0].code in ("CUT_IN_PROGRESS", "CUT_TOO_SOON")
    assert len(cuts(c, sid)) == 1 and len(intents(c, sid, "support_transfer")) == 2


async def test_con_un_reparto_en_marcha_otro_clic_se_rechaza(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    c.pipeline._manual_inflight.add(sid)                                 # el primer clic sigue corriendo
    err = await refused(c, sid)
    assert err.code == "CUT_IN_PROGRESS" and cuts(c, sid) == []
    c.pipeline._manual_inflight.discard(sid)
    assert (await c.pipeline.run_now(sid, SESSION)).outcome == "planned"


async def test_si_el_espacio_tiene_un_corte_en_curso_no_se_reparte(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    async with c.guardian.locks.get(sid):                                # el corte programado (u otra operación) tiene el candado
        err = await refused(c, sid)
    assert err.code == "CUT_IN_PROGRESS" and cuts(c, sid) == []
    assert (await c.pipeline.run_now(sid, SESSION)).outcome == "planned"


async def test_con_un_resultado_desconocido_no_se_reparte(settings, clock, prices, monkeypatch):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    real = c.ledger.intent_statuses
    monkeypatch.setattr(c.ledger, "intent_statuses", lambda *a, **k: {**real(*a, **k), "x": "unknown"})
    err = await refused(c, sid)
    assert err.code == "UNKNOWN_OUTCOME" and cuts(c, sid) == []


async def test_un_segundo_reparto_pegado_al_primero_espera(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    await c.controls.inject_income(sid, 120_000, "USD", "i1")
    await c.pipeline.run_now(sid, SESSION)
    clock.advance(seconds=20)
    await c.controls.inject_income(sid, 30_000, "USD", "i2")
    err = await refused(c, sid)
    assert (err.code, err.status) == ("CUT_TOO_SOON", 429) and len(cuts(c, sid)) == 1
    clock.advance(seconds=41)
    assert (await c.pipeline.run_now(sid, SESSION)).outcome == "planned"


async def test_tres_repartos_por_dia_y_el_cuarto_no(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    for n in range(3):
        await c.controls.inject_income(sid, 30_000, "USD", f"i{n}")
        assert (await c.pipeline.run_now(sid, SESSION)).outcome == "planned"
        clock.advance(minutes=2)
    await c.controls.inject_income(sid, 30_000, "USD", "i-extra")
    err = await refused(c, sid)
    assert (err.code, err.status) == ("DAILY_LIMIT", 429) and len(cuts(c, sid)) == 3
    clock.now += timedelta(days=1)                                       # otro día: vuelve a poder
    assert (await c.pipeline.run_now(sid, SESSION)).outcome == "planned"


async def test_sin_cobros_por_repartir_no_se_registra_ningun_corte(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await owner_space(c, clock)
    report = await c.pipeline.run_now(sid, SESSION)
    assert (report.outcome, report.cut_run_id) == ("no_income", None) and cuts(c, sid) == []


# ------------------------------------------------------------------------------------------------ HTTP
def owner_client(app, c, sid):
    """Un cliente con la sesión de la cuenta real (sin pasar por el inicio de sesión de Google)."""
    token = "tok-owner"
    csrf = c.csrf_for(token)
    c.ledger.create_session(sid_hash=sha256(token), space_id=sid, csrf_hash=sha256(csrf), now=c.clock(),
                            expires=c.clock() + timedelta(days=1))
    client = TestClient(app, base_url=ORIGIN)
    client.cookies.set(c.cookie_name, token)
    return client, {"Origin": ORIGIN, "X-CSRF-Token": csrf}


def test_el_endpoint_reparte_y_devuelve_el_corte_y_el_proximo(settings, clock, prices):
    app = create_app(settings, clock=clock, prices=prices)
    c = app.state.container
    sid = asyncio.run(owner_space(c, clock))
    asyncio.run(c.controls.inject_income(sid, 120_000, "USD", "i1"))
    client, headers = owner_client(app, c, sid)
    with client:
        r = client.post("/api/v1/cuts/run-now", headers=headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["outcome"] == "planned" and body["cut"]["outcome"] == "planned"
        assert body["cut"]["base"]["amount_minor"] == 120_000
        assert body["next_cut"]["scheduled_for"] == iso(DEC_15_CUT)       # el mes quedó repartido
        again = client.post("/api/v1/cuts/run-now", headers=headers)
        assert again.status_code == 429 and again.json()["error"]["code"] == "CUT_TOO_SOON"
        assert client.get("/api/v1/cuts").json()["cuts"][0]["id"] == body["cut"]["id"]


def test_el_endpoint_exige_sesion_origen_y_csrf_y_la_demo_no_entra(settings, clock, prices):
    app = create_app(settings, clock=clock, prices=prices)
    c = app.state.container
    sid = asyncio.run(owner_space(c, clock))
    client, headers = owner_client(app, c, sid)
    with client:
        assert client.post("/api/v1/cuts/run-now", headers={"Origin": ORIGIN}).status_code == 403          # sin CSRF
        assert client.post("/api/v1/cuts/run-now", headers={"X-CSRF-Token": headers["X-CSRF-Token"]}).status_code == 403
        assert client.post("/api/v1/cuts/run-now", headers={"Origin": "http://otro.example",
                                                            "X-CSRF-Token": headers["X-CSRF-Token"]}).status_code == 403
        assert cuts(c, sid) == []
    with TestClient(app, base_url=ORIGIN) as anon:
        assert anon.post("/api/v1/cuts/run-now", headers={"Origin": ORIGIN}).status_code == 401
        demo = anon.post("/api/v1/session", headers={"Origin": ORIGIN}).json()
        r = anon.post("/api/v1/cuts/run-now", headers={"Origin": ORIGIN, "X-CSRF-Token": demo["csrf_token"]})
        assert r.status_code == 403 and r.json()["error"]["code"] == "NOT_OWNER"
