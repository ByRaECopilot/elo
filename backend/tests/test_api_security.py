"""API: sesión, CSRF, aislamiento entre espacios, pausa, kill switch, límites y firma del mandato."""

from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from apoyo.app import create_app

from .conftest import ORIGIN, Api, demo_cut
from .helpers import make, new_space, run_income


def second_client(app) -> Api:
    a = Api(TestClient(app, base_url=ORIGIN))
    a.login()
    return a


# ---------------------------------------------------------------- sesión y CSRF
def test_sin_cookie_todo_get_es_401(app):
    with TestClient(app, base_url=ORIGIN) as c:
        for path in ("/state", "/feed", "/mandate", "/summary", "/session"):
            r = c.get(f"/api/v1{path}")
            assert r.status_code == 401 and r.json()["error"]["code"] == "NO_SESSION", path


def test_health_publico_solo_dice_si_esta_ok_y_no_necesita_sesion(app):
    with TestClient(app, base_url=ORIGIN) as c:
        assert c.get("/api/v1/health").json() == {"status": "ok"}
        assert c.get("/api/health").json() == {"status": "ok"}


def test_el_detalle_del_health_pide_el_token_de_operador(settings, clock, prices):
    app = create_app(replace(settings, health_token="token-de-operador"), clock=clock, prices=prices)
    detail = {"db": "ok", "price_feed": "ok", "llm": "disabled", "llm_model": "deepseek-chat",
              "provider": "simulated", "telegram": "off", "status": "ok"}
    with TestClient(app, base_url=ORIGIN) as c:
        assert c.get("/api/v1/health", headers={"X-Health-Token": "otro"}).json() == {"status": "ok"}
        assert c.get("/api/v1/health", headers={"X-Health-Token": "token-de-operador"}).json() == detail


def test_sin_token_configurado_ningun_valor_abre_el_detalle(app):
    with TestClient(app, base_url=ORIGIN) as c:
        assert c.get("/api/v1/health", headers={"X-Health-Token": ""}).json() == {"status": "ok"}


@pytest.mark.parametrize("headers", [{}, {"X-Forwarded-For": "127.0.0.1"}])
def test_el_detalle_del_health_se_abre_desde_localhost_solo_sin_proxy(app, headers):
    """Una llamada directa desde el propio contenedor ve el detalle; una que pasó por el proxy (trae X-Forwarded-For,
    aunque diga 127.0.0.1) no."""
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 50000)) as c:
        body = c.get("/api/v1/health", headers=headers).json()
        assert ("db" in body) == (not headers)


def test_post_sin_origin_o_con_origin_ajeno_es_403(api):
    for headers in ({"X-CSRF-Token": api.csrf}, {"X-CSRF-Token": api.csrf, "Origin": "https://evil.example"}):
        r = api.client.post("/api/v1/pause", json={"paused": True}, headers=headers)
        assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_FAILED"
    assert api.get("/state").json()["paused"] is False


def test_post_sin_csrf_o_con_csrf_de_otra_sesion_es_403(app, api):
    other = second_client(app)
    for token in ("", "inventado", other.csrf):
        r = api.client.post("/api/v1/pause", json={"paused": True}, headers={"Origin": ORIGIN, "X-CSRF-Token": token})
        assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_FAILED", token
    assert api.get("/state").json()["paused"] is False


def test_crear_sesion_exige_origin_y_siempre_crea_un_espacio_nuevo(app):
    with TestClient(app, base_url=ORIGIN) as c:
        assert c.post("/api/v1/session").status_code == 403
        r1 = c.post("/api/v1/session", headers={"Origin": ORIGIN}).json()
        csrf_again = c.get("/api/v1/session").json()
        assert csrf_again == r1                                   # recargar la página no pierde el token
        r2 = c.post("/api/v1/session", headers={"Origin": ORIGIN}).json()
        assert r2["space_id"] != r1["space_id"] and r2["csrf_token"] != r1["csrf_token"]
        assert c.get("/api/v1/session").json() == r2             # la cookie nueva reemplazó a la anterior


def test_cookie_httponly_samesite_strict(app):
    with TestClient(app, base_url=ORIGIN) as c:
        r = c.post("/api/v1/session", headers={"Origin": ORIGIN})
        sc = r.headers["set-cookie"].lower()
        assert "httponly" in sc and "samesite=strict" in sc and "path=/" in sc


def test_rate_limit_de_sesiones_por_ip_y_los_reinicios_con_sesion_no_cuentan(settings, clock, prices):
    app = create_app(replace(settings, session_rate_per_hour=2), clock=clock, prices=prices)
    h = {"Origin": ORIGIN}
    with TestClient(app, base_url=ORIGIN) as a, TestClient(app, base_url=ORIGIN) as b,             TestClient(app, base_url=ORIGIN) as c:
        assert a.post("/api/v1/session", headers=h).status_code == 200
        for _ in range(5):                                         # reinicios con sesión válida: no cuentan
            assert a.post("/api/v1/session", headers=h).status_code == 200
        assert b.post("/api/v1/session", headers=h).status_code == 200
        r = c.post("/api/v1/session", headers=h)                   # tercera alta anónima de la hora
        assert r.status_code == 429 and r.json()["error"]["code"] == "RATE_LIMITED"
        assert int(r.headers["retry-after"]) >= 1


def test_limite_de_la_demo_por_sesion(settings, clock, prices):
    app = create_app(replace(settings, demo_rate_per_10min=2), clock=clock, prices=prices)
    with TestClient(app, base_url=ORIGIN) as c:
        a = Api(c)
        a.login()
        assert a.collect(crid="a").status_code == 200
        assert a.post("/demo/cut", {"in_seconds": 10}).status_code == 200
        r = a.post("/demo/cut", {"in_seconds": 10})
        assert r.status_code == 429 and r.json()["error"]["code"] == "RATE_LIMITED"


def test_cuerpo_demasiado_grande_y_cabeceras(api):
    r = api.client.post("/api/v1/mandate/draft", content=b"x" * 20_000,
                        headers={"Origin": ORIGIN, "X-CSRF-Token": api.csrf, "Content-Type": "application/json"})
    assert r.status_code == 413
    h = api.client.get("/api/v1/state").headers
    assert h["x-content-type-options"] == "nosniff" and "frame-ancestors 'none'" in h["content-security-policy"]


# ---------------------------------------------------------------- aislamiento entre espacios
def test_un_espacio_no_ve_ni_decide_lo_de_otro(app, api, clock):
    api.two_collections()
    cut = demo_cut(api, app, clock)
    tomas = cut["intents"][3]
    other = second_client(app)
    assert other.get("/feed").json()["intents"] == [] and other.get("/cuts").json()["cuts"] == []
    assert other.get("/state").json()["pending_approvals"] == 0 and other.get("/period").json()["collections"] == []
    r = other.post(f"/approvals/{tomas['approval']['id']}/decision", {"decision": "approve"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"          # nunca 403: no revela existencia
    r = other.get(f"/cuts/{cut['id']}")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    assert other.get("/cuts/inexistente").status_code == 404
    assert next(i for i in api.get("/feed").json()["intents"] if i["id"] == tomas["id"])["status"] == "pending_approval"
    assert api.post("/approvals/inexistente/decision", {"decision": "approve"}).status_code == 404


def test_decidir_dos_veces_es_409_y_rechazar_libera_la_reserva(app, api, clock):
    api.two_collections()
    tomas = demo_cut(api, app, clock)["intents"][3]
    path = f"/approvals/{tomas['approval']['id']}/decision"
    r = api.post(path, {"decision": "reject"})
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    assert r.json()["explanation"]["text"].startswith("No envié ARS 200.000,00 a Tomás · Rosario: elegiste «No enviar».")
    again = api.post(path, {"decision": "approve"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "APPROVAL_ALREADY_DECIDED"
    assert api.get("/state").json()["balances"]["reserved"]["display"] == "USD 0,00"


def test_validacion_estricta_de_cuerpos(api):
    r = api.post("/pause", {"paused": True, "extra": 1})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert r.json()["error"]["details"][0]["path"] == "extra"
    good = {"payer": "us_client", "client_request_id": "a"}
    assert api.post("/demo/collection", {**good, "amount_minor": 12.5}).status_code == 422
    assert api.post("/demo/collection", {**good, "amount_minor": -3}).status_code == 422
    assert api.post("/demo/collection", {**good, "amount_minor": 0}).status_code == 422
    assert api.post("/demo/collection", {**good, "amount_minor": 10_000_000_001}).status_code == 422
    assert api.post("/demo/collection", {**good, "payer": "texto libre"}).status_code == 422
    assert api.post("/demo/collection", {**good, "client_request_id": ""}).status_code == 422
    assert api.post("/demo/collection", {**good, "client_request_id": "x" * 81}).status_code == 422
    assert api.post("/demo/collection", {**good, "nota": "x"}).status_code == 422
    for bad in (9, 3601, 12.5, "10"):
        assert api.post("/demo/cut", {"in_seconds": bad}).status_code == 422, bad
    assert api.post("/demo/cut", {"in_seconds": 10, "extra": 1}).status_code == 422
    assert api.post("/demo/income", {"client_request_id": "a"}).status_code == 404         # retirados
    assert api.post("/demo/message", {"preset": "uncle_beto_new_number"}).status_code == 404
    assert api.get("/summary?month=2026-13").status_code == 422
    assert api.get("/feed?limit=0").status_code == 422
    assert api.get("/cuts?limit=0").status_code == 422 and api.get("/cuts?limit=101").status_code == 422


# ---------------------------------------------------------------- pausa y kill switch
def test_pausa_no_ejecuta_nada_ni_automatico_y_la_aprobacion_pide_reanudar(app, api, clock):
    r = api.post("/pause", {"paused": True})
    assert r.json()["paused"] is True
    api.two_collections()
    cut = demo_cut(api, app, clock)
    assert cut["outcome"] == "paused" and cut["intents"] == [] and cut["base"]["display"] == "USD 0,00"
    assert cut["explanation"] == ("Corte del sáb 28-nov 10:00: tu agente estaba en pausa. No moví nada; lo cobrado "
                                  "pasa al próximo corte.")
    assert api.get("/state").json()["balances"]["spendable"]["display"] == "USD 2.000,00"   # nada salió
    api.post("/pause", {"paused": False})
    cut = demo_cut(api, app, clock, seconds=20)       # lo cobrado seguía sin repartir
    assert cut["outcome"] == "planned" and cut["base"]["display"] == "USD 2.000,00"
    assert cut["intents"][3]["status"] == "pending_approval"
    api.post("/pause", {"paused": True})
    approval = cut["intents"][3]["approval"]["id"]
    r = api.post(f"/approvals/{approval}/decision", {"decision": "approve"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "AGENT_PAUSED"
    # la decisión NO quedó escrita: al reanudar se puede aprobar
    api.post("/pause", {"paused": False})
    r = api.post(f"/approvals/{approval}/decision", {"decision": "approve"})
    assert r.status_code == 200 and r.json()["status"] == "executed"


class _HookedReader:
    """Lector cuyo `get_balances` dispara un efecto: simula una pausa/kill que llega justo antes de ejecutar."""

    provider = "simulated"

    def __init__(self, inner, hook) -> None:
        self.inner, self.hook = inner, hook

    def capabilities(self, space_id):
        return self.inner.capabilities(space_id)

    async def list_movements(self, space_id, since):
        return await self.inner.list_movements(space_id, since)

    async def get_balances(self, space_id):
        self.hook()
        return await self.inner.get_balances(space_id)


async def test_la_pausa_se_relee_justo_antes_de_ejecutar(settings, clock, prices):
    from apoyo.belo import SimulatedBelo
    from .helpers import Flaky

    belo = SimulatedBelo(settings.sim_db_path, clock)
    op = Flaky(belo, "ok")
    c = make(settings, clock, prices, belo=belo, operator=op)
    sid = await new_space(c)
    await c.controls.inject_income(sid, 200_000, "USD", "x")
    await c.pipeline.observer.sync(sid)
    # arranca el corte y, al leer el saldo para la PRIMERA ejecución, la persona pausa
    def after_all_initial_verdicts() -> bool:
        n = c.ledger.conn.execute("SELECT COUNT(*) FROM policy_verdicts WHERE stage='initial'").fetchone()[0]
        return n >= 5

    def pause_once():
        if after_all_initial_verdicts() and not c.ledger.is_paused(sid):
            c.ledger.add_pause(sid, True, None, clock())

    c.guardian.reader = _HookedReader(belo, pause_once)
    report = await c.pipeline.run_cut(sid, clock(), "schedule")
    assert report.outcome == "planned"
    st = {r["purpose"] or r["kind"]: r["status"] for r in c.ledger.intents_with_status(sid, clock())}
    assert st["luz y gas"] == "blocked" and st["own_payment"] == "blocked" and st["Viaje a Rosario"] == "blocked"
    assert op.calls == 0                      # el proveedor nunca fue llamado
    codes = c.ledger.conn.execute("SELECT codes_json FROM policy_verdicts WHERE stage='pre_execution'").fetchall()
    assert len(codes) == 4 and all("PAUSED" in r["codes_json"] for r in codes)


async def test_kill_switch_global_releido_y_corta_el_corte(settings, clock, prices, tmp_path):
    from datetime import timedelta

    from apoyo.belo import SimulatedBelo
    from .helpers import Flaky

    belo = SimulatedBelo(settings.sim_db_path, clock)
    op = Flaky(belo, "ok")
    c = make(settings, clock, prices, belo=belo, operator=op)
    sid = await new_space(c)
    kill = tmp_path / "KILL_SWITCH"
    await c.controls.inject_income(sid, 200_000, "USD", "x")
    await c.pipeline.observer.sync(sid)
    def kill_once():
        n = c.ledger.conn.execute("SELECT COUNT(*) FROM policy_verdicts WHERE stage='initial'").fetchone()[0]
        if n >= 5:
            kill.write_text("1")

    c.guardian.reader = _HookedReader(belo, kill_once)
    await c.pipeline.run_cut(sid, clock(), "schedule")
    assert op.calls == 0
    rows = c.ledger.conn.execute("SELECT codes_json FROM policy_verdicts WHERE stage='pre_execution'").fetchall()
    assert len(rows) == 4 and all("GLOBAL_KILL_SWITCH" in r["codes_json"] for r in rows)
    c.guardian.reader = belo
    cut = await c.pipeline.run_cut(sid, clock() + timedelta(seconds=1), "schedule")   # con el archivo el corte ni arranca
    assert cut.outcome == "paused" and cut.intent_ids == []
    kill.unlink()


# ---------------------------------------------------------------- idempotencia y casos del ciclo
def test_el_mismo_cobro_no_se_acumula_dos_veces(api):
    first = api.collect(crid="same").json()
    again = api.collect(crid="same").json()
    assert again["movement_external_id"] == first["movement_external_id"]
    assert again["collection"]["movement_id"] == first["collection"]["movement_id"]
    assert again["period"]["collected"]["display"] == "USD 1.200,00"       # un solo cobro
    assert len(again["period"]["collections"]) == 1


async def test_un_corte_registrado_no_se_repite_y_devuelve_el_mismo_plan(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c)
    first = await run_income(c, sid)
    again = await c.pipeline.run_cut(sid, clock(), "schedule")
    assert again.cut_run_id == first.cut_run_id and again.plan_id == first.plan_id
    assert again.intent_ids == first.intent_ids and again.outcome == "planned"
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM cut_runs").fetchone()[0] == 1
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM intents").fetchone()[0] == 5


def test_segundo_corte_del_mes_solo_ahorra_lo_ya_cubierto_no_se_repite(app, api, clock):
    api.two_collections()
    demo_cut(api, app, clock)
    api.collect("us_client", "c3", amount=200_000)
    second = demo_cut(api, app, clock, seconds=20)
    assert second["base"]["display"] == "USD 2.000,00"                  # lo ahorrado y la reserva de antes no vuelven
    assert [(i["kind"], i["debit"]["display"]) for i in second["intents"]] == [("savings_conversion", "USD 600,00")]
    assert second["buffer_reserved"]["display"] == "USD 0,00"


async def test_dos_disparos_del_mismo_instante_planifican_una_sola_vez(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c)
    await c.controls.inject_income(sid, 200_000, "USD", "x")
    first, second = await asyncio_gather(c.pipeline.run_cut(sid, clock(), "schedule"),
                                         c.pipeline.run_cut(sid, clock(), "schedule"))
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM plans").fetchone()[0] == 1
    assert first.cut_run_id == second.cut_run_id and first.intent_ids == second.intent_ids


async def asyncio_gather(*aws):
    import asyncio

    return await asyncio.gather(*aws)


async def test_sin_mandato_no_se_mueve_nada(settings, clock, prices):
    c = make(settings, clock, prices)
    sid = await new_space(c, seed=False)
    await c.controls.inject_income(sid, 200_000, "USD", "x")
    report = await c.pipeline.run_cut(sid, clock(), "schedule")
    assert report.outcome == "no_mandate" and report.intent_ids == [] and report.plan_id is None
    assert c.ledger.conn.execute("SELECT COUNT(*) FROM intents").fetchone()[0] == 0
    row = c.ledger.cut_run(report.cut_run_id)
    assert row["mandate_version_id"] is None and row["base_minor"] == 0


async def test_sin_cotizacion_el_apoyo_se_frena_y_lo_propio_sigue(settings, clock):
    from apoyo.prices import FixedPriceFeed

    c = make(settings, clock, FixedPriceFeed(settings, ars=None))
    sid = await new_space(c)
    report = await run_income(c, sid)
    rows = {r["purpose"] or r["kind"]: r for r in c.ledger.intents_with_status(sid, clock())}
    assert rows["luz y gas"]["status"] == "blocked" and rows["cuota de la facultad"]["status"] == "blocked"
    assert rows["own_payment"]["status"] == "executed"
    v = c.ledger.latest_verdict(rows["luz y gas"]["id"])
    assert v["primary_code"] == "FX_QUOTE_UNAVAILABLE"
    assert report.outcome == "planned"


# ---------------------------------------------------------------- mandato
def _rules_json(api, **over):
    mv = api.get("/mandate").json()
    rules = mv["mandate"]["rules"]
    rules.update(over)
    return mv["mandate"]["version"], rules


def test_get_mandate_trae_plan_en_lenguaje_simple(api):
    mv = api.get("/mandate").json()
    assert mv["mandate"]["version"] == 1 and mv["mandate"]["source"] == "preset"
    plain = mv["mandate"]["rules_plain"]
    assert "Apoyo a Graciela (luz y gas): ARS 90.000,00 al mes, repartido en tus cortes." in plain
    assert plain[0] == ("Cortes: el día 15 de cada mes a las 18:00 y el último día de cada mes a las 18:00 "
                        "(hora de Lima).")
    assert "Tienes 15 min para dar tu OK; si no respondes, no se envía." in plain
    assert mv["timezone"] == "America/Lima" and mv["latest_draft"] is None
    assert mv["mandate"]["rules"]["approval_window_minutes"] == 15
    assert [b["display_name"] for b in mv["beneficiaries"]] == ["Graciela", "Tomás", "Arjun"]
    assert mv["beneficiaries"][0]["destinations"][0]["masked_address"].endswith("5678")
    assert {d["label"] for d in mv["own_destinations"]} == {"Alquiler · Lima", "Celular e internet", "Viaje a Rosario"}


def test_firmar_un_mandato_nuevo_ahorro_primero_y_conflictos(app, api, clock):
    version, rules = _rules_json(api, priority_order=["savings", "obligations", "support", "buffer"])
    ok = api.post("/mandate", {"base_version": version, "rules": rules, "acknowledged_warnings": []})
    assert ok.status_code == 200 and ok.json()["version"] == 2 and ok.json()["source"] == "form"
    assert ok.json()["rules_plain"][-1].startswith("Orden de prioridad: ahorro, pagos propios")
    stale = api.post("/mandate", {"base_version": version, "rules": rules, "acknowledged_warnings": []})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "MANDATE_VERSION_CONFLICT"
    # y el siguiente corte aparta primero el ahorro
    api.two_collections()
    cut = demo_cut(api, app, clock)
    assert cut["intents"][0]["kind"] == "savings_conversion" and cut["intents"][0]["debit"]["display"] == "USD 600,00"


def test_apoyo_antes_que_propios_exige_acuse_expreso(api):
    version, rules = _rules_json(api, priority_order=["support", "obligations", "buffer", "savings"])
    r = api.post("/mandate", {"base_version": version, "rules": rules, "acknowledged_warnings": []})
    assert r.status_code == 422 and r.json()["error"]["code"] == "MANDATE_INVALID"
    assert r.json()["error"]["details"] == [{"path": "priority_order", "code": "SUPPORT_BEFORE_OBLIGATIONS"}]
    ok = api.post("/mandate", {"base_version": version, "rules": rules,
                               "acknowledged_warnings": ["SUPPORT_BEFORE_OBLIGATIONS"]})
    assert ok.status_code == 200


def test_el_mandato_rechaza_destinos_ajenos_y_campos_desconocidos(app, api):
    version, rules = _rules_json(api)
    other = second_client(app)
    foreign = {**rules}
    r = other.post("/mandate", {"base_version": 1, "rules": foreign, "acknowledged_warnings": []})
    assert r.status_code == 422 and r.json()["error"]["code"] == "MANDATE_INVALID"
    r = api.post("/mandate", {"base_version": version, "rules": {**rules, "destino_nuevo": "x"},
                              "acknowledged_warnings": []})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    r = api.post("/mandate", {"base_version": version, "rules": {**rules, "buffer_target_minor": 300.5},
                              "acknowledged_warnings": []})
    assert r.status_code == 422                                                      # monto no entero


def test_se_firma_sin_los_apoyos_pendientes_pero_nunca_un_apoyo_a_alguien_sin_registrar_ni_sin_monto(api):
    version, rules = _rules_json(api)
    graciela = rules["support"][0]
    # los apoyos que la persona dejó pendientes no viajan: el plan se firma con lo demás
    ok = api.post("/mandate", {"base_version": version, "rules": {**rules, "support": []}, "acknowledged_warnings": []})
    assert ok.status_code == 200 and ok.json()["rules"]["support"] == []
    # un apoyo a una persona que no está registrada se rechaza
    ghost = {**graciela, "beneficiary_id": "ben-que-no-existe"}
    r = api.post("/mandate", {"base_version": 2, "rules": {**rules, "support": [ghost]}, "acknowledged_warnings": []})
    assert r.status_code == 422 and r.json()["error"]["code"] == "MANDATE_INVALID"
    assert {"path": "beneficiary_id:ben-que-no-existe", "code": "UNKNOWN_BENEFICIARY"} in r.json()["error"]["details"]
    # y uno sin monto no pasa ni el esquema
    r = api.post("/mandate", {"base_version": 2, "rules": {**rules, "support": [{**graciela, "pay_amount_minor": 0}]},
                              "acknowledged_warnings": []})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_borrador_sin_modelo_devuelve_formulario_vacio_con_aviso(api):
    r = api.post("/mandate/draft", {"text": "pago mi alquiler y apoyo a mi mamá"})
    assert r.status_code == 200
    assert r.json()["rules"] == {}
    assert r.json()["warnings"] == ["No pude leer tu texto. Te dejo el formulario vacío para que lo completes tú."]
    assert api.get("/state").json()["llm_status"] == "disabled"
    assert api.post("/mandate/draft", {"text": ""}).status_code == 422
    assert api.post("/mandate/draft", {"text": "x" * 2001}).status_code == 422


# ---------------------------------------------------------------- pentest 2026-11-28 · A-1 (espacios demo sin tope)
def test_reiniciar_con_sesion_tiene_su_propio_tope_y_termina_en_429(settings, clock, prices):
    app = create_app(replace(settings, reset_rate_per_hour=3), clock=clock, prices=prices)
    h = {"Origin": ORIGIN}
    with TestClient(app, base_url=ORIGIN) as c:
        assert c.post("/api/v1/session", headers=h).status_code == 200          # alta anónima
        codes = [c.post("/api/v1/session", headers=h).status_code for _ in range(5)]   # cada vuelta con la cookie vigente
        assert codes == [200, 200, 200, 429, 429]


def test_reusar_la_cookie_original_no_evade_el_tope_por_ip(settings, clock, prices):
    """Tras el primer reinicio la cookie original queda revocada: repetirla cuenta como alta anónima y topa."""
    app = create_app(replace(settings, session_rate_per_hour=3), clock=clock, prices=prices)
    h = {"Origin": ORIGIN}
    with TestClient(app, base_url=ORIGIN) as c:
        assert c.post("/api/v1/session", headers=h).status_code == 200
        original = c.cookies.get("apoyo_sid")
        codes = []
        for _ in range(5):
            c.cookies.clear()
            c.cookies.set("apoyo_sid", original)
            codes.append(c.post("/api/v1/session", headers=h).status_code)
        assert codes == [200, 200, 200, 429, 429]       # 1.ª: reinicio válido; luego altas anónimas


def test_el_tope_de_reinicios_no_consume_el_de_altas_anonimas(settings, clock, prices):
    app = create_app(replace(settings, reset_rate_per_hour=1, session_rate_per_hour=2), clock=clock, prices=prices)
    h = {"Origin": ORIGIN}
    with TestClient(app, base_url=ORIGIN) as a, TestClient(app, base_url=ORIGIN) as b:
        assert a.post("/api/v1/session", headers=h).status_code == 200
        assert a.post("/api/v1/session", headers=h).status_code == 200          # el único reinicio de la hora
        assert a.post("/api/v1/session", headers=h).status_code == 429
        assert b.post("/api/v1/session", headers=h).status_code == 200          # la segunda alta anónima sigue libre


def test_abrir_una_sesion_nueva_revoca_la_anterior(app):
    h = {"Origin": ORIGIN}
    with TestClient(app, base_url=ORIGIN) as c:
        c.post("/api/v1/session", headers=h)
        old = c.cookies.get("apoyo_sid")
        c.post("/api/v1/session", headers=h)                                     # reinicio: la cookie nueva reemplaza
        new = c.cookies.get("apoyo_sid")
        assert new != old and c.get("/api/v1/session").status_code == 200
        c.cookies.clear()
        c.cookies.set("apoyo_sid", old)                                          # quien guardó la anterior no entra
        assert c.get("/api/v1/session").status_code == 401
        assert c.get("/api/v1/state").status_code == 401


# ---------------------------------------------------------------- pentest 2026-11-28 · M-1 (el logout no revocaba)
def test_cerrar_sesion_la_revoca_en_el_servidor(app):
    h = {"Origin": ORIGIN}
    with TestClient(app, base_url=ORIGIN) as c:
        r = c.post("/api/v1/session", headers=h).json()
        saved = c.cookies.get("apoyo_sid")
        assert c.post("/api/v1/session/logout", headers=h).status_code == 200
        c.cookies.clear()
        c.cookies.set("apoyo_sid", saved)                                        # la cookie copiada antes de salir
        assert c.get("/api/v1/session").status_code == 401
        assert c.post("/api/v1/pause", json={"paused": True},
                      headers={**h, "X-CSRF-Token": r["csrf_token"]}).status_code == 401


def test_la_revocacion_sobrevive_a_un_reinicio_del_servidor(settings, clock, prices, tmp_path):
    settings = replace(settings, session_revocations_db_path=str(tmp_path / "rev.sqlite"))
    h = {"Origin": ORIGIN}
    with TestClient(create_app(settings, clock=clock, prices=prices), base_url=ORIGIN) as c:
        c.post("/api/v1/session", headers=h)
        saved = c.cookies.get("apoyo_sid")
        c.post("/api/v1/session/logout", headers=h)
    with TestClient(create_app(settings, clock=clock, prices=prices), base_url=ORIGIN) as c2:
        c2.cookies.set("apoyo_sid", saved)
        assert c2.get("/api/v1/session").status_code == 401


# ---------------------------------------------------------------- pentest 2026-11-28 · B-1 (plan sin tope superior)
def _sign_with(api, mutate):
    version, rules = _rules_json(api)
    mutate(rules)
    return api.post("/mandate", {"base_version": version, "rules": rules, "acknowledged_warnings": []})


def test_el_plan_rechaza_montos_por_encima_del_tope(api):
    for field in ("pay_amount_minor",):
        r = _sign_with(api, lambda rules: rules["obligations"][0].update({field: 2 ** 70}))
        assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
        assert any(d["code"] == "less_than_equal" for d in r.json()["error"]["details"])
    for field in ("approval_threshold_minor", "per_move_cap_minor", "buffer_target_minor",
                  "expected_monthly_income_minor"):
        r = _sign_with(api, lambda rules: rules.update({field: 10_000_000_001}))
        assert r.status_code == 422, field
    assert _sign_with(api, lambda rules: rules.update({"approval_threshold_minor": 10_000_000_000})).status_code == 200


def test_el_plan_rechaza_textos_y_listas_demasiado_largos(api):
    r = _sign_with(api, lambda rules: rules["obligations"][0].update({"label": "x" * 81}))
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert _sign_with(api, lambda rules: rules["support"][0].update({"purpose": "x" * 81})).status_code == 422
    assert _sign_with(api, lambda rules: rules["savings"].update({"goal_name": "x" * 81})).status_code == 422
    assert _sign_with(api, lambda rules: rules["obligations"][0].update({"key": "k" * 81})).status_code == 422
    assert _sign_with(api, lambda rules: rules.update({"obligations": rules["obligations"] * 11})).status_code == 422
    assert _sign_with(api, lambda rules: rules["savings"].update({"goal_name": "x" * 80})).status_code == 200
