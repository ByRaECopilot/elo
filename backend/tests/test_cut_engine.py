"""El motor de cortes: base, recorte, resultados sin movimiento, cuentas sin confirmar, avisos y reloj de la demo."""

from __future__ import annotations

import asyncio
import re
import secrets
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from apoyo.app import default_clock
from apoyo.config import ConfigError
from apoyo.domain.ports import NullNotifier
from apoyo.ledger import sha256

from .conftest import demo_cut, run_scheduler
from .helpers import lucia_rules, make, new_space, run_income

VOSEO = re.compile(r"\b(vos|tenés|querés|podés|sabés|mirá|elegí|aprobá|decidí|pagá|mandá|ponete|fijate|hacé|dale)\b", re.I)


def rows(c, sid):
    return {(r["kind"], r["obligation_key"], r["obligation_month"], r["purpose"]): r
            for r in c.ledger.intents_with_status(sid, c.clock())}


# ---------------------------------------------------------------- la base del corte
async def test_la_base_son_los_cobros_sin_repartir_hasta_la_hora_del_corte(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c)
    await c.controls.inject_income(sid, 120_000, "USD", "a")          # ocurre a las 15:00:00
    early = await c.pipeline.run_cut(sid, clock() - timedelta(seconds=1), "schedule")
    assert early.outcome == "no_income"                              # el cobro es posterior a la hora del corte
    first = await c.pipeline.run_cut(sid, clock() + timedelta(seconds=1), "schedule")
    assert first.outcome == "planned" and c.ledger.cut_run(first.cut_run_id)["base_minor"] == 120_000
    clock.advance(minutes=5)
    await c.controls.inject_income(sid, 80_000, "USD", "b")
    second = await c.pipeline.run_cut(sid, clock() + timedelta(seconds=1), "schedule")
    # la base del segundo corte es SOLO el cobro nuevo: ni lo ahorrado ni la reserva ni lo libre vuelven a la base
    assert c.ledger.cut_run(second.cut_run_id)["base_minor"] == 80_000
    owners = c.ledger.conn.execute("SELECT cut_run_id, COUNT(*) AS n FROM cut_incomes GROUP BY cut_run_id").fetchall()
    assert sorted(r["n"] for r in owners) == [1, 1]


async def test_sin_cobros_el_corte_se_registra_y_no_mueve_nada(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c)
    report = await c.pipeline.run_cut(sid, clock(), "schedule")
    assert (report.outcome, report.plan_id, report.intent_ids) == ("no_income", None, [])
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM intents").fetchone()[0] == 0


def _entrar_con_cuenta_real(api, app) -> None:
    """Cambia la sesión del cliente a un espacio `owner` (cuenta real: sin los atajos de la demo)."""
    c = app.state.container
    sid = asyncio.run(new_space(c, kind="owner"))
    token = secrets.token_urlsafe(32)
    csrf = c.csrf_for(token)
    c.ledger.create_session(sid_hash=sha256(token), space_id=sid, csrf_hash=sha256(csrf), now=c.clock(),
                            expires=c.clock() + timedelta(hours=1))
    api.client.cookies.clear()
    api.client.cookies.set(c.cookie_name, token)
    api.csrf = csrf


def test_el_corte_sin_cobros_tiene_su_frase_en_el_api(api, app, clock):
    _entrar_con_cuenta_real(api, app)
    r = api.post("/demo/cut", {"in_seconds": 10})
    assert r.status_code == 200 and "collection" not in r.json()
    clock.advance(seconds=10)
    run_scheduler(app)
    cut = api.get(f"/cuts/{api.get('/cuts').json()['cuts'][0]['id']}").json()
    assert cut["outcome"] == "no_income" and cut["plan_id"] is None and cut["choice"] is None
    assert cut["explanation"] == "Corte del sáb 28-nov 10:00: no entraron cobros en este período. No moví nada."
    assert cut["buffer_reserved"]["display"] == "USD 0,00"
    assert api.get("/state").json()["latest_cut"]["outcome"] == "no_income"
    assert api.get("/period").json()["collections"] == []


def test_demo_con_periodo_vacio_simula_primero_el_cobro_y_el_corte_reparte(api, app, clock):
    r = api.post("/demo/cut", {"in_seconds": 10}).json()
    assert r["collection"]["amount"]["display"] == "USD 1.200,00" and r["collection"]["payer_label"] == "Cliente de EE. UU."
    assert [c["payer_label"] for c in api.get("/period").json()["collections"]] == ["Cliente de EE. UU."]
    clock.advance(seconds=10)
    run_scheduler(app)
    cut = api.get(f"/cuts/{api.get('/cuts').json()['cuts'][0]['id']}").json()
    assert cut["outcome"] == "planned" and cut["base"]["display"] == "USD 1.200,00" and len(cut["intents"]) == 5


def test_demo_con_cobros_por_repartir_no_agrega_otro(api):
    api.collect("freelance_project", "c1")
    r = api.post("/demo/cut", {"in_seconds": 10}).json()
    assert "collection" not in r
    assert len(api.get("/period").json()["collections"]) == 1


# ---------------------------------------------------------------- recorte del apoyo
async def test_no_alcanza_recorta_el_apoyo_en_proporcion_nunca_los_pagos_propios_y_lo_explica(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c)
    report = await run_income(c, sid, amount=60_000)                  # USD 600: tras USD 520 propios quedan 80
    plan = c.ledger.plan(report.plan_id)
    assert (plan["chosen_option_key"], plan["chosen_by"], plan["reason_code"], plan["trim_reason"]) == (
        "support_prorata", "safe_default", "SUPPORT_TRIMMED", "not_enough")
    intents = c.ledger.intents_with_status(sid, clock())
    own = sum(i["amount_minor"] for i in intents if i["kind"] == "own_payment")
    support = [i for i in intents if i["kind"] == "support_transfer"]
    assert own == 52_000                                              # los pagos propios íntegros
    assert 0 < sum(i["amount_minor"] for i in support) <= 60_000 - 52_000    # el apoyo no toca lo reservado a lo propio
    ratio = [i["amount_minor"] / full for i, full in zip(support, (5143, 11429), strict=True)]
    assert abs(ratio[0] - ratio[1]) < 0.01                            # misma proporción para cada familiar
    from apoyo.api.presenter import Presenter

    text = Presenter(c).cut_explanation(c.ledger.cut_run(report.cut_run_id), plan, report.intent_ids)
    assert text.startswith("Corte del sáb 28-nov 10:00: repartí USD 600,00 que cobraste en el período. "
                           "Pagos propios USD 520,00, apoyo USD 79,")
    assert ("No alcanzó para todo el apoyo: envié USD 79,9" in text and " de USD 165,72, en la misma proporción para "
            "cada uno, para no tocar lo que pusiste antes en tu orden (tus pagos propios).") in text
    assert not VOSEO.search(text)


async def test_el_tope_del_mes_recorta_y_lo_dice(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c)
    c.ledger.add_mandate(space_id=sid, rules=_rules_with_cap(c, sid, 500), source="form", session_id=None, now=clock())
    report = await run_income(c, sid)                                 # 5 % de 2.000 = USD 100 < 165,72
    plan = c.ledger.plan(report.plan_id)
    assert (plan["reason_code"], plan["trim_reason"]) == ("SUPPORT_TRIMMED", "support_cap")
    from apoyo.api.presenter import Presenter

    text = Presenter(c).cut_explanation(c.ledger.cut_run(report.cut_run_id), plan, report.intent_ids)
    assert "No alcanzó para todo el apoyo: envié USD 99,9" in text and "para no pasar tu tope de apoyo del mes (USD 100,00)." in text
    assert sum(i["amount_minor"] for i in c.ledger.intents_with_status(sid, clock()) if i["kind"] == "support_transfer") <= 10_000


def _rules_with_cap(c, sid, bps):
    from apoyo.domain import MandateRules

    cur = MandateRules.from_json(c.ledger.latest_mandate(sid)["rules_json"])
    return cur.model_copy(update={"support_cap_income_bps": bps})


# ---------------------------------------------------------------- pagos propios por vencimiento a lo largo de los cortes
async def test_cada_pago_propio_sale_una_sola_vez_en_su_corte(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c, kind="owner")
    r1 = await run_income(c, sid, "a", at=clock() + timedelta(seconds=10))     # demo del 28-nov: vencidos de noviembre
    assert {(k[1], k[2]) for k in rows(c, sid) if k[0] == "own_payment"} == {("rent", "2026-11"), ("phone_internet", "2026-11")}
    assert r1.outcome == "planned"
    clock.now = datetime(2026, 11, 30, 23, 0, tzinfo=UTC)
    await run_income(c, sid, "b", at=datetime(2026, 11, 30, 23, 0, tzinfo=UTC))          # corte del 30-nov: diciembre
    keys = {(k[1], k[2]) for k in rows(c, sid) if k[0] == "own_payment"}
    assert keys == {("rent", "2026-11"), ("phone_internet", "2026-11"), ("rent", "2026-12"), ("phone_internet", "2026-12")}
    clock.now = datetime(2026, 12, 15, 23, 0, tzinfo=UTC)
    await run_income(c, sid, "c", at=datetime(2026, 12, 15, 23, 0, tzinfo=UTC))          # corte del 15-dic: ninguno
    assert sum(1 for k in rows(c, sid) if k[0] == "own_payment") == 4
    own = c.ledger.conn.execute("SELECT business_month FROM intents WHERE obligation_month='2026-12'").fetchall()
    assert {r[0] for r in own} == {"2026-11"}        # «Tu mes» cuenta el alquiler de diciembre pagado el 30-nov en noviembre


# ---------------------------------------------------------------- cuentas sin confirmar, reemplazadas o retenidas
def _replace_tomas_account(c, sid, clock, *, status=None):
    L = c.ledger
    old = next(d for d in L.destinations(sid) if d["label"] == "Tomás · Rosario")
    new = L.add_destination(space_id=sid, kind="bank_account", address="0170000000000099887766", label="Tomás · cuenta nueva",
                            provenance="user_registered", beneficiary_id=old["beneficiary_id"], now=clock(),
                            replaces_destination_id=old["id"])
    if status:
        session = L.conn.execute("SELECT id FROM sessions LIMIT 1").fetchone()
        if session is None:
            L.create_session(sid_hash="sess-x", space_id=sid, csrf_hash="x", now=clock(), expires=clock() + timedelta(hours=1))
            session = {"id": "sess-x"}
        L.conn.execute("INSERT INTO destination_secrets VALUES('sec1',?,?,'scrypt','{}','aa','bb',1,?,?)",
                       (sid, new, session["id"], "2026-11-28T15:00:00.000Z"))
        L.add_destination_status(space_id=sid, destination_id=new, status="pending_verification", reason="secret_set",
                                 secret_id="sec1", now=clock())
        if status == "held":
            L.add_destination_status(space_id=sid, destination_id=new, status="held", reason="too_many_attempts",
                                     secret_id="sec1", now=clock() + timedelta(seconds=1))
    return old["id"], new


@pytest.mark.parametrize("status,code", [(None, "DESTINATION_NOT_VERIFIED"), ("pending", "DESTINATION_NOT_VERIFIED"),
                                         ("held", "DESTINATION_HELD")])
async def test_un_corte_real_con_la_cuenta_nueva_sin_confirmar_bloquea_solo_ese_apoyo(settings, clock, prices, status, code):
    c = make(settings, clock, prices)
    sid = await new_space(c)
    old, new = _replace_tomas_account(c, sid, clock, status=status)    # el mandato conserva el id viejo: no se firma de nuevo
    report = await run_income(c, sid)
    got = rows(c, sid)
    tomas = got[("support_transfer", None, None, "cuota de la facultad")]
    assert tomas["destination_id"] == new                             # el corte usa la cuenta vigente
    assert tomas["status"] == "blocked"
    verdict = c.ledger.latest_verdict(tomas["id"])
    assert verdict["primary_code"] == code and code in verdict["codes_json"]
    assert c.ledger.start_for_intent(tomas["id"]) is None             # nada salió hacia esa cuenta
    assert got[("support_transfer", None, None, "luz y gas")]["status"] == "executed"          # lo demás sigue
    assert all(v["status"] == "executed" for k, v in got.items() if k[0] in ("own_payment", "savings_conversion"))
    assert report.outcome == "planned"


def test_reemplazar_la_cuenta_mientras_espera_el_ok_bloquea_al_aprobar(api, app, clock):
    api.two_collections()
    tomas = demo_cut(api, app, clock)["intents"][3]
    c = app.state.container
    sid = c.ledger.conn.execute("SELECT space_id FROM sessions LIMIT 1").fetchone()[0]
    _replace_tomas_account(c, sid, clock)
    r = api.post(f"/approvals/{tomas['approval']['id']}/decision", {"decision": "approve"})
    assert r.status_code == 200 and r.json()["status"] == "blocked"
    assert r.json()["verdict"]["primary_code"] == "DESTINATION_REPLACED"
    assert c.ledger.start_for_intent(tomas["id"]) is None


# ---------------------------------------------------------------- errores, pausa y avisos
async def test_un_fallo_antes_de_registrar_deja_el_corte_en_error_y_los_cobros_para_el_proximo(settings, clock, prices, monkeypatch):
    c = make(settings, clock, prices)
    sid = await new_space(c)
    await c.controls.inject_income(sid, 200_000, "USD", "x")
    real_plan = c.pipeline._plan

    async def broken(*a, **kw):
        raise KeyError("boom")

    monkeypatch.setattr(c.pipeline, "_plan", broken)
    report = await c.pipeline.run_cut(sid, clock(), "schedule")
    assert (report.outcome, report.error_code) == ("error", "KeyError")
    row = c.ledger.cut_run(report.cut_run_id)
    assert (row["outcome"], row["error_code"], row["base_minor"]) == ("error", "KeyError", 0)
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM intents").fetchone()[0] == 0
    assert len(c.ledger.unplanned_incomes(sid)) == 1                  # los cobros siguen sin repartir
    again = await c.pipeline.run_cut(sid, clock(), "schedule")        # el instante quedó consumido: no se reintenta
    assert again.outcome == "error" and again.cut_run_id == report.cut_run_id
    monkeypatch.setattr(c.pipeline, "_plan", real_plan)
    nxt = await c.pipeline.run_cut(sid, clock() + timedelta(seconds=1), "schedule")
    assert nxt.outcome == "planned" and c.ledger.cut_run(nxt.cut_run_id)["base_minor"] == 200_000


class SpyNotifier(NullNotifier):
    def __init__(self, fail=False) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail = fail

    async def cut_recorded(self, space_id, cut_run_id):
        self.calls.append((space_id, cut_run_id))
        if self.fail:
            raise RuntimeError("telegram caído")


async def test_cada_corte_registrado_avisa_una_vez_y_un_aviso_caido_no_frena_nada(settings, clock, prices):
    spy = SpyNotifier()
    c = make(settings, clock, prices, notifier=spy)
    sid = await new_space(c)
    report = await run_income(c, sid)
    await c.pipeline.run_cut(sid, clock(), "schedule")                 # idempotente: no avisa de nuevo
    assert spy.calls == [(sid, report.cut_run_id)]
    empty = await c.pipeline.run_cut(sid, clock() + timedelta(minutes=1), "schedule")
    assert empty.outcome == "no_income" and spy.calls[-1] == (sid, empty.cut_run_id)       # también los cortes sin cobros

    failing = make(replace(settings, db_path=settings.db_path + "2", sim_db_path=settings.sim_db_path + "2"), clock, prices,
                   notifier=SpyNotifier(fail=True))
    sid2 = await new_space(failing)
    ok = await run_income(failing, sid2)
    assert ok.outcome == "planned"


async def test_un_corte_en_pausa_se_registra_y_lo_cobrado_pasa_al_proximo(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c)
    await c.controls.inject_income(sid, 200_000, "USD", "x")
    c.ledger.add_pause(sid, True, None, clock())
    paused = await c.pipeline.run_cut(sid, clock(), "schedule")
    assert paused.outcome == "paused" and c.ledger.conn.execute("SELECT COUNT(*) FROM cut_incomes").fetchone()[0] == 0
    c.ledger.add_pause(sid, False, None, clock() + timedelta(seconds=1))
    resumed = await c.pipeline.run_cut(sid, clock() + timedelta(seconds=2), "schedule")
    assert resumed.outcome == "planned" and c.ledger.cut_run(resumed.cut_run_id)["base_minor"] == 200_000


# ---------------------------------------------------------------- textos y lectura de cortes
def test_los_textos_visibles_van_en_espanol_neutro_sin_voseo(api, app, clock):
    api.two_collections()
    cut = demo_cut(api, app, clock)
    texts = [cut["explanation"]] + [i["explanation"]["text"] for i in cut["intents"]]
    texts += api.get("/mandate").json()["mandate"]["rules_plain"] + [api.get("/summary").json()["text"]]
    for text in texts:
        assert not VOSEO.search(text), text


def test_listado_de_cortes_con_limite_y_detalle(api, app, clock):
    api.two_collections()
    demo_cut(api, app, clock)
    clock.advance(minutes=2)
    second = demo_cut(api, app, clock)                  # período vacío en demo: entra el cobro del cliente y se reparte
    assert second["outcome"] == "planned" and second["base"]["display"] == "USD 1.200,00"
    cuts = api.get("/cuts").json()["cuts"]
    assert [c["outcome"] for c in cuts] == ["planned", "planned"]    # el más nuevo primero
    assert len(api.get("/cuts?limit=1").json()["cuts"]) == 1
    assert {"id", "scheduled_for", "scheduled_local", "trigger", "recorded_at", "outcome", "base", "plan_id",
            "pending_approvals", "explanation"} == set(cuts[0])
    detail = api.get(f"/cuts/{cuts[1]['id']}").json()
    assert detail["error_code"] is None and len(detail["intents"]) == 5 and detail["started_at"]


def test_demo_cut_acepta_pausa_y_reemplaza_la_solicitud_anterior(app, api, clock):
    api.post("/pause", {"paused": True})
    first = api.post("/demo/cut", {"in_seconds": 600}).json()["next_cut"]
    second = api.post("/demo/cut", {}).json()["next_cut"]             # por defecto 120 s
    assert second["seconds_left"] == 120 and second["scheduled_for"] != first["scheduled_for"]
    assert api.get("/state").json()["period"]["next_cut"]["seconds_left"] == 120
    c = app.state.container
    sid = c.ledger.conn.execute("SELECT space_id FROM sessions LIMIT 1").fetchone()[0]
    assert c.ledger.pending_demo_request(sid)["scheduled_for"] == second["scheduled_for"]


def test_sin_mandato_firmado_no_hay_proximo_corte(api, app):
    c = app.state.container
    assert c.pipeline.next_cut("otro-espacio-sin-mandato", c.clock()) is None


def test_demo_solo_con_proveedor_simulado(app, api):
    c = app.state.container
    c.reader.provider = "mcp"
    try:
        assert api.post("/demo/collection", {"payer": "us_client", "client_request_id": "z"}).status_code == 404
        assert api.post("/demo/cut", {"in_seconds": 10}).status_code == 404
    finally:
        c.reader.provider = "simulated"


# ---------------------------------------------------------------- reloj de la demo
def test_el_reloj_de_la_demo_se_ancla_a_una_fecha_y_avanza(settings):
    clock = default_clock(replace(settings, demo_clock_start="2026-11-28T15:00:00Z"))
    first = clock()
    assert abs((first - datetime(2026, 11, 28, 15, 0, tzinfo=UTC)).total_seconds()) < 2
    assert clock() >= first
    real = default_clock(settings)
    assert abs((real() - datetime.now(UTC)).total_seconds()) < 2


@pytest.mark.parametrize("bad", ["ayer", "2026-11-28T15:00:00"])
def test_un_reloj_de_demo_invalido_no_arranca(settings, bad):
    with pytest.raises(ConfigError, match="DEMO_CLOCK_START"):
        default_clock(replace(settings, demo_clock_start=bad))


async def test_el_ultimo_dia_del_mes_tras_las_18h_sin_ancla_paga_dos_meses_y_con_ancla_no(settings, prices):
    from apoyo.config import Settings  # noqa: F401

    late = datetime(2026, 11, 30, 23, 30, tzinfo=UTC)                  # 30-nov 18:30 en Lima, tras el corte del mes

    class Clock:
        now = late

        def __call__(self):
            return self.now

    c = make(settings, Clock(), prices)
    sid = await new_space(c)
    report = await run_income(c, sid)
    months = {k[2] for k in rows(c, sid) if k[0] == "own_payment"}
    assert months == {"2026-11", "2026-12"} and report.outcome == "planned"      # el riesgo que el ancla evita
