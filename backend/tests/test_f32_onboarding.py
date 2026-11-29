"""F-32 · Onboarding de Elo: borrador por espacio, compositor, avance N/5 y rutas GET/PUT /onboarding.

Nada de esto mueve dinero: las rutas escriben solo en `onboarding.sqlite`; firmar sigue siendo `POST /mandate`."""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apoyo.app import create_app
from apoyo.onboarding.compose import ONBOARDING_DEFAULTS, OnboardingDefaults, can_compose, compose_rules, progress, row_issues
from apoyo.onboarding.model import OnboardingDraft, PaymentRow
from apoyo.onboarding.store import OnboardingStore, RevisionConflict

from .conftest import ORIGIN, Api
from .test_belo_link import belo_settings, connected, oauth, reader  # noqa: F401  (fixtures compartidas)
from .test_belo_link import web as belo_web
from .test_f17_auth import FakeIdentity, as_api, login, tok

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


def pay(**kw) -> PaymentRow:
    base = {"id": "p-1", "kind": "support", "beneficiary_id": "ben-1", "destination_id": "dst-1", "amount_minor": 9_000_000,
            "currency": "ARS", "purpose": "luz y gas"}
    return PaymentRow.model_validate({**base, **kw})


def draft(*rows: PaymentRow, goal=200_000, threshold=10_000) -> OnboardingDraft:
    return OnboardingDraft(income_goal_minor=goal, approval_threshold_minor=threshold, payments=list(rows))


def obligation(**kw) -> PaymentRow:
    base = {"id": "p-2", "kind": "obligation", "beneficiary_id": None, "destination_id": "dst-2", "amount_minor": 180_000,
            "currency": "PEN", "due_day": 5, "purpose": None}
    return PaymentRow.model_validate({**base, **kw})


def team(**kw) -> PaymentRow:
    base = {"id": "p-3", "kind": "team", "beneficiary_id": "ben-2", "destination_id": "dst-3", "amount_minor": 30_000,
            "currency": "USD", "project": "Proyecto con agencia", "purpose": None}
    return PaymentRow.model_validate({**base, **kw})


# ------------------------------------------------------------------------------------------ compositor
def test_cada_tipo_de_fila_va_a_su_regla_del_plan():
    rules = compose_rules(draft(pay(), obligation(), team()), {"dst-2": "Alquiler · Lima"}.get)
    assert [(o.key, o.label, o.due_day) for o in rules.obligations] == [("p-2", "Alquiler · Lima", 5)]
    assert [(s.beneficiary_id, s.purpose, s.pay_currency) for s in rules.support] == [("ben-1", "luz y gas", "ARS")]
    assert [(t.beneficiary_id, t.project) for t in rules.team] == [("ben-2", "Proyecto con agencia")]
    assert rules.expected_monthly_income_minor == 200_000 and rules.approval_threshold_minor == 10_000


def test_etiqueta_y_proposito_por_defecto_cuando_la_persona_no_los_escribe():
    rules = compose_rules(draft(pay(purpose=None), obligation()), lambda _: None)
    assert rules.support[0].purpose == "apoyo" and rules.obligations[0].label == "Pago"
    assert compose_rules(draft(obligation(label="Mi alquiler")), lambda _: "Otro").obligations[0].label == "Mi alquiler"


def test_los_valores_fijos_vienen_de_un_solo_lugar():
    rules = compose_rules(draft(pay(), goal=200_000), lambda _: None)
    d = ONBOARDING_DEFAULTS
    assert rules.support_cap_income_bps == d.support_cap_income_bps == 10_000          # D1
    assert rules.buffer_target_minor == 20_000                                          # D2: 10 % de la meta
    assert (rules.savings.surplus_bps, rules.savings.goal_name, rules.savings.goal_target_minor) == (0, "Mi meta", 200_000)  # D3
    assert rules.priority_order == ["obligations", "team", "support", "buffer", "savings"]
    assert rules.approval_window_minutes == 15 and len(rules.cut_schedule.rules) == 2 and rules.bag is None


def _cuts(**kw):
    rules = compose_rules(draft(pay()).model_copy(update=kw), lambda _: None)
    return [r.model_dump() for r in rules.cut_schedule.rules]


def test_el_plan_de_cortes_por_defecto_es_15_y_fin_de_mes_a_las_18():
    assert OnboardingDraft().cut_plan == "twice_monthly"
    assert _cuts() == [{"kind": "monthly_day", "day": 15, "time": "18:00"}, {"kind": "month_end", "time": "18:00"}]


def test_un_borrador_guardado_sin_cut_plan_se_lee_con_el_default():
    assert OnboardingDraft.model_validate_json('{"belo_skipped": false, "payments": []}').cut_plan == "twice_monthly"


def test_el_plan_de_cortes_solo_fin_de_mes():
    assert _cuts(cut_plan="month_end") == [{"kind": "month_end", "time": "18:00"}]


@pytest.mark.parametrize("day", [1, 10, 28])
def test_el_plan_de_cortes_un_dia_fijo(day):
    plan = OnboardingDraft.model_validate({"cut_plan": {"monthly_day": day}}).cut_plan
    assert _cuts(cut_plan=plan) == [{"kind": "monthly_day", "day": day, "time": "18:00"}]


def test_la_hora_del_corte_elegida_viaja_a_todas_las_reglas():
    assert OnboardingDraft().cut_time is None
    assert _cuts(cut_time="09:00") == [{"kind": "monthly_day", "day": 15, "time": "09:00"},
                                       {"kind": "month_end", "time": "09:00"}]
    assert _cuts(cut_plan="month_end", cut_time="00:00") == [{"kind": "month_end", "time": "00:00"}]
    assert _cuts(cut_time=None)[0]["time"] == "18:00"


def test_un_borrador_guardado_sin_cut_time_se_lee_con_18():
    d = OnboardingDraft.model_validate_json('{"belo_skipped": false, "payments": [], "cut_plan": "month_end"}')
    assert d.cut_time is None
    assert _cuts(cut_plan=d.cut_plan, cut_time=d.cut_time) == [{"kind": "month_end", "time": "18:00"}]


def test_la_reserva_tiene_un_minimo_de_un_dolar():
    assert compose_rules(draft(pay(), goal=500), lambda _: None).buffer_target_minor == 100


def test_cambiar_un_default_cambia_el_plan():
    rules = compose_rules(draft(pay()), lambda _: None, OnboardingDefaults(support_cap_income_bps=1500))
    assert rules.support_cap_income_bps == 1500


def test_el_tope_por_envio_nunca_iguala_al_umbral_si_la_meta_es_mayor():
    rules = compose_rules(draft(pay(), goal=200_000, threshold=10_000), lambda _: None)
    assert rules.per_move_cap_minor == 200_000 > rules.approval_threshold_minor      # si fueran iguales el OK nunca se pediría
    assert compose_rules(draft(pay(), goal=5_000, threshold=10_000), lambda _: None).per_move_cap_minor == 10_000


def test_sin_meta_o_sin_tope_no_hay_plan():
    assert not can_compose(OnboardingDraft(payments=[pay()]))
    assert not can_compose(draft())
    with pytest.raises(ValueError):
        compose_rules(OnboardingDraft(payments=[pay()]), lambda _: None)


# ------------------------------------------------------------------------------------------ forma de la fila
@pytest.mark.parametrize("bad", [
    {"kind": "support", "beneficiary_id": None},                         # el apoyo necesita persona
    {"kind": "obligation", "beneficiary_id": "ben-1", "due_day": 5},     # el pago no lleva persona
    {"kind": "obligation", "beneficiary_id": None, "due_day": None},     # el pago necesita día
    {"due_day": 5},                                                      # el día es solo del pago
    {"project": "x"},                                                    # el proyecto es solo del equipo
    {"label": "x"},                                                      # la etiqueta es solo del pago
    {"id": "Con Espacios"}, {"id": ""}, {"amount_minor": 0}, {"currency": "EUR"}, {"kind": "ahorro"},
])
def test_forma_invalida_de_la_fila(bad):
    with pytest.raises(ValueError):
        pay(**bad)


def test_el_equipo_exige_proyecto_y_el_pago_acepta_dia_1_a_28():
    with pytest.raises(ValueError):
        team(project=None)
    for day in (0, 29):
        with pytest.raises(ValueError):
            obligation(due_day=day)
    assert obligation(due_day=28).due_day == 28


def test_maximo_veinte_filas_por_tipo():
    rows = [pay(id=f"p-{i}") for i in range(21)]
    with pytest.raises(ValueError):
        OnboardingDraft(payments=rows)
    assert len(OnboardingDraft(payments=rows[:20]).payments) == 20


# ------------------------------------------------------------------------------------------ avance N/5
def test_avance_vacio_a_medias_y_firmado():
    empty = progress(draft=OnboardingDraft(), intro_seen=False, signed=False, has_contacts=False, issues=[], belo_ok=False)
    assert (empty["steps_done"], empty["steps_total"], empty["next_step"], empty["completed"]) == (0, 6, "intro", False)
    seen = progress(draft=OnboardingDraft(), intro_seen=True, signed=False, has_contacts=False, issues=[], belo_ok=False)
    assert seen["next_step"] == "belo" and seen["steps_done"] == 0          # el saludo no cuenta
    linked = progress(draft=OnboardingDraft(), intro_seen=True, signed=False, has_contacts=False, issues=[], belo_ok=True)
    assert (linked["steps_done"], linked["next_step"]) == (1, "income_goal")
    partial = progress(draft=OnboardingDraft(income_goal_minor=1), intro_seen=True, signed=False, has_contacts=True,
                       issues=[], belo_ok=True)
    assert (partial["steps_done"], partial["next_step"]) == (3, "payments")
    ready = progress(draft=draft(pay()), intro_seen=True, signed=False, has_contacts=True, issues=[], belo_ok=True)
    assert (ready["steps_done"], ready["next_step"]) == (5, "sign")
    signed = progress(draft=OnboardingDraft(), intro_seen=False, signed=True, has_contacts=False, issues=[], belo_ok=False)
    assert (signed["steps_done"], signed["next_step"], signed["completed"]) == (6, None, True)
    assert all(s["done"] for s in signed["steps"])


def test_omitir_belo_da_el_paso_por_hecho():
    skipped = OnboardingDraft(belo_skipped=True)
    out = progress(draft=skipped, intro_seen=True, signed=False, has_contacts=False, issues=[], belo_ok=False)
    assert out["steps"][0] == {"key": "belo", "done": True} and out["next_step"] == "income_goal"


def test_una_fila_con_problemas_no_cuenta_como_pago():
    bad = [{"row_id": "p-1", "path": "destination_id:dst-1", "code": "UNREGISTERED_DESTINATION"}]
    out = progress(draft=draft(pay()), intro_seen=True, signed=False, has_contacts=True, issues=bad, belo_ok=True)
    assert next(s for s in out["steps"] if s["key"] == "payments")["done"] is False
    ok = progress(draft=draft(pay(), pay(id="p-9")), intro_seen=True, signed=False, has_contacts=True, issues=bad, belo_ok=True)
    assert next(s for s in ok["steps"] if s["key"] == "payments")["done"] is True


def test_los_problemas_de_la_firma_se_ligan_a_su_fila():
    d = draft(pay(), obligation(), team(), team(id="p-4"))
    details = [{"path": "destination_id:dst-1", "code": "UNREGISTERED_DESTINATION"},
               {"path": "destination_id:dst-2", "code": "OBLIGATION_DESTINATION_KIND"},
               {"path": "team", "code": "DUPLICATE_KEY"},
               {"path": "cut_schedule.rules", "code": "DUPLICATE_CUT_RULE"}]
    got = {(i["row_id"], i["code"]) for i in row_issues(details, d)}
    assert got == {("p-1", "UNREGISTERED_DESTINATION"), ("p-2", "OBLIGATION_DESTINATION_KIND"),
                   ("p-3", "DUPLICATE_KEY"), ("p-4", "DUPLICATE_KEY"), (None, "DUPLICATE_CUT_RULE")}


# ------------------------------------------------------------------------------------------ almacén
def test_el_almacen_sube_la_revision_y_protege_de_dos_pestanas(tmp_path):
    path = str(tmp_path / "sub" / "onboarding.sqlite")
    store = OnboardingStore(path)
    assert store.get("s1") is None
    first = store.put("s1", 0, draft(pay()), False, NOW)
    assert (first.revision, first.intro_seen_at) == (1, None) and first.draft == draft(pay())
    with pytest.raises(RevisionConflict):
        store.put("s1", 0, OnboardingDraft(), False, NOW)
    assert store.put("s1", 1, OnboardingDraft(), True, NOW).revision == 2
    again = store.put("s1", 2, OnboardingDraft(), False, NOW)       # `false` no borra la marca
    assert again.intro_seen_at is not None and again.revision == 3
    assert store.get("s2") is None                                   # un espacio no ve el borrador de otro
    assert OnboardingStore(path).get("s1").revision == 3             # sobrevive al reinicio


# ------------------------------------------------------------------------------------------ rutas
@pytest.fixture
def ident():
    return FakeIdentity()


@pytest.fixture
def web(settings, clock, prices, ident):
    app = create_app(settings, clock=clock, prices=prices, id_verifier=ident)
    with TestClient(app, base_url=ORIGIN) as client:
        yield client, app.state.container


def new_owner(client, uid="uid-nuevo") -> Api:
    return as_api(client, login(client, tok(uid=uid)).json())


def put(api: Api, rev: int, **kw):
    body = {"base_revision": rev, "intro_seen": True, "income_goal_minor": None, "approval_threshold_minor": None,
            "payments": [], **kw}
    return api.client.put("/api/v1/onboarding", json=body, headers={"Origin": ORIGIN, "X-CSRF-Token": api.csrf})


def biller(api: Api, label="Alquiler · Lima") -> str:
    r = api.post("/destinations", {"kind": "biller", "address": f"biller:{label.lower()}", "label": label})
    assert r.status_code == 200, r.text
    return r.json()["destination"]["id"]


def family(api: Api, name="Graciela") -> tuple[str, str]:
    ben = api.post("/beneficiaries", {"display_name": name, "relationship": "mamá"}).json()["id"]
    r = api.post("/destinations", {"beneficiary_id": ben, "kind": "bank_account", "address": "0170000000000099887766",
                                   "label": f"{name} · cuenta", "secret_word": "Mandarina", "secret_shared_by_call": True})
    assert r.status_code == 200, r.text
    return ben, r.json()["destination"]["id"]


def test_cuenta_nueva_arranca_vacia_en_el_saludo(web):
    client, _ = web
    v = new_owner(client).get("/onboarding").json()
    assert v["revision"] == 0 and v["mandate_version"] == 0 and v["completed"] is False
    assert (v["intro_seen"], v["steps_done"], v["steps_total"], v["next_step"]) == (False, 1, 6, "intro")      # sin belo en el servidor, ese paso no aplica
    assert [s["key"] for s in v["steps"]] == ["belo", "income_goal", "contacts", "payments", "approval_threshold", "sign"]
    assert v["draft"] == {"belo_skipped": False, "income_goal_minor": None, "approval_threshold_minor": None, "payments": [],
                         "cut_plan": "twice_monthly", "cut_time": None}
    assert v["belo_connected"] is False
    assert (v["rules_preview"], v["issues"], v["can_sign"]) == (None, [], False)


def test_cada_paso_se_guarda_y_al_volver_retoma_donde_quedo(web):
    client, _ = web
    api = new_owner(client)
    v = put(api, 0, intro_seen=True).json()
    assert (v["revision"], v["intro_seen"], v["next_step"]) == (1, True, "income_goal")
    v = put(api, 1, income_goal_minor=200_000).json()
    assert (v["steps_done"], v["next_step"]) == (2, "contacts")
    biller(api)
    assert api.get("/onboarding").json()["next_step"] == "payments"          # los contactos salen del registro
    other = new_owner(client)                                                 # otro dispositivo: misma cuenta
    assert other.get("/onboarding").json()["revision"] == 2 and other.get("/onboarding").json()["next_step"] == "payments"


def test_flujo_completo_firma_con_las_reglas_del_preview_y_deja_plan_v1(web):
    client, c = web
    api = new_owner(client)
    ben, dst_family = family(api)
    dst_rent = biller(api)
    rows = [{"id": "p-1", "kind": "support", "beneficiary_id": ben, "destination_id": dst_family,
             "amount_minor": 9_000_000, "currency": "ARS", "purpose": "luz y gas"},
            {"id": "p-2", "kind": "obligation", "beneficiary_id": None, "destination_id": dst_rent,
             "amount_minor": 180_000, "currency": "PEN", "due_day": 5}]
    v = put(api, 0, income_goal_minor=200_000, approval_threshold_minor=10_000, payments=rows).json()
    assert v["issues"] == [] and v["can_sign"] is True and v["next_step"] == "sign" and v["steps_done"] == 5
    preview = v["rules_preview"]
    assert preview["per_move_cap_minor"] == 200_000 and preview["obligations"][0]["label"] == "Alquiler · Lima"
    r = api.post("/mandate", {"base_version": v["mandate_version"], "rules": preview, "acknowledged_warnings": []})
    assert r.status_code == 200, r.text
    assert (r.json()["version"], r.json()["source"]) == (1, "form")
    done = api.get("/onboarding").json()
    assert (done["completed"], done["steps_done"], done["next_step"], done["mandate_version"]) == (True, 6, None, 1)
    r = put(api, done["revision"], income_goal_minor=1)                       # no reabre un plan firmado
    assert (r.status_code, r.json()["error"]["code"]) == (409, "ONBOARDING_COMPLETED")


def test_una_revision_vieja_se_rechaza(web):
    client, _ = web
    api = new_owner(client)
    assert put(api, 0).status_code == 200
    r = put(api, 0, income_goal_minor=5)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "ONBOARDING_REVISION_CONFLICT")
    assert api.get("/onboarding").json()["draft"]["income_goal_minor"] is None


def test_referencias_rotas_no_rechazan_el_guardado_se_informan(web):
    client, _ = web
    api = new_owner(client)
    row = {"id": "p-1", "kind": "obligation", "beneficiary_id": None, "destination_id": "dst-ajeno",
           "amount_minor": 100, "currency": "USD", "due_day": 3}
    r = put(api, 0, income_goal_minor=100_000, approval_threshold_minor=5_000, payments=[row])
    assert r.status_code == 200
    v = r.json()
    assert v["issues"] == [{"row_id": "p-1", "path": "destination_id:dst-ajeno", "code": "UNREGISTERED_DESTINATION"}]
    assert v["can_sign"] is False and next(s for s in v["steps"] if s["key"] == "payments")["done"] is False


def test_un_destino_de_otro_espacio_es_un_problema_de_la_fila(web):
    client, _ = web
    foreign = biller(new_owner(client, "uid-otra"))
    api = new_owner(client, "uid-yo")
    row = {"id": "p-1", "kind": "obligation", "beneficiary_id": None, "destination_id": foreign, "amount_minor": 100,
           "currency": "USD", "due_day": 3}
    v = put(api, 0, income_goal_minor=100_000, approval_threshold_minor=5_000, payments=[row]).json()
    assert [i["code"] for i in v["issues"]] == ["UNREGISTERED_DESTINATION"] and v["rules_preview"] is not None


@pytest.mark.parametrize("override", [
    {"payments": [{"id": "p-1", "kind": "support", "beneficiary_id": None, "destination_id": "d", "amount_minor": 1,
                   "currency": "USD"}]},
    {"income_goal_minor": 0},
    {"income_goal_minor": 10_000_000_001},
    {"approval_threshold_minor": 1.5},
    {"extra": 1},
    {"cut_plan": "weekly"},
    {"cut_plan": {"monthly_day": 0}},
    {"cut_plan": {"monthly_day": 29}},
    {"cut_plan": {"monthly_day": 1.5}},
    {"cut_plan": {"monthly_day": True}},
    {"cut_plan": {"monthly_day": 5, "extra": 1}},
    {"cut_plan": None},
    {"cut_time": "24:00"},
    {"cut_time": "9:00"},
    {"cut_time": "18:60"},
    {"cut_time": "18"},
    {"cut_time": 18},
])
def test_cuerpo_mal_formado_es_422(web, override):
    client, _ = web
    r = put(new_owner(client), 0, **override)
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("plan,rules", [
    ("month_end", [{"kind": "month_end", "time": "18:00"}]),
    ({"monthly_day": 10}, [{"kind": "monthly_day", "day": 10, "time": "18:00"}]),
    ("twice_monthly", [{"kind": "monthly_day", "day": 15, "time": "18:00"}, {"kind": "month_end", "time": "18:00"}]),
])
def test_el_plan_de_cortes_se_guarda_y_llega_al_preview(web, plan, rules):
    client, _ = web
    api = new_owner(client)
    ben, dest = family(api)
    row = {"id": "p-1", "kind": "support", "beneficiary_id": ben, "destination_id": dest, "amount_minor": 1000, "currency": "USD"}
    v = put(api, 0, income_goal_minor=200_000, approval_threshold_minor=10_000, payments=[row], cut_plan=plan).json()
    assert v["draft"]["cut_plan"] == plan
    assert v["rules_preview"]["cut_schedule"]["rules"] == rules
    assert api.get("/onboarding").json()["draft"]["cut_plan"] == plan


def _put_con_pago(web, **kw):
    client, _ = web
    api = new_owner(client)
    ben, dest = family(api)
    row = {"id": "p-1", "kind": "support", "beneficiary_id": ben, "destination_id": dest, "amount_minor": 1000, "currency": "USD"}
    return api, put(api, 0, income_goal_minor=200_000, approval_threshold_minor=10_000, payments=[row], **kw).json()


def test_la_hora_del_corte_se_guarda_y_llega_al_preview(web):
    api, v = _put_con_pago(web, cut_time="07:00")
    assert v["draft"]["cut_time"] == "07:00"
    assert [r["time"] for r in v["rules_preview"]["cut_schedule"]["rules"]] == ["07:00", "07:00"]
    assert api.get("/onboarding").json()["draft"]["cut_time"] == "07:00"


def test_put_sin_cut_time_deja_18(web):
    _, v = _put_con_pago(web)
    assert v["draft"]["cut_time"] is None
    assert {r["time"] for r in v["rules_preview"]["cut_schedule"]["rules"]} == {"18:00"}


def test_put_sin_cut_plan_usa_el_default(web):
    client, _ = web
    v = put(new_owner(client), 0).json()
    assert v["draft"]["cut_plan"] == "twice_monthly"


def test_id_de_fila_repetido_es_422(web):
    client, _ = web
    row = {"id": "p-1", "kind": "support", "beneficiary_id": "b", "destination_id": "d", "amount_minor": 1, "currency": "USD"}
    r = put(new_owner(client), 0, payments=[row, row])
    assert r.status_code == 422 and r.json()["error"]["details"] == [{"path": "payments", "code": "DUPLICATE_ROW_ID"}]


def test_escribir_exige_sesion_origen_y_csrf(web):
    client, _ = web
    assert client.get("/api/v1/onboarding").status_code == 401
    api = new_owner(client)
    body = {"base_revision": 0, "intro_seen": True, "income_goal_minor": None, "approval_threshold_minor": None, "payments": []}
    assert client.put("/api/v1/onboarding", json=body, headers={"Origin": ORIGIN}).status_code == 403          # sin CSRF
    assert client.put("/api/v1/onboarding", json=body, headers={"X-CSRF-Token": api.csrf, "Origin": "http://x"}).status_code == 403
    client.cookies.clear()
    assert client.put("/api/v1/onboarding", json=body, headers={"Origin": ORIGIN}).status_code == 401


def test_la_demo_con_plan_sale_completa_sin_migrar_nada(web):
    client, _ = web
    demo = Api(client)
    demo.login()
    v = demo.get("/onboarding").json()
    assert (v["completed"], v["steps_done"], v["next_step"], v["mandate_version"]) == (True, 6, None, 1)
    assert demo.get("/state").json()["onboarding"] == {"completed": True, "steps_done": 6, "steps_total": 6, "next_step": None}
    assert put(demo, 0).status_code == 409


def test_state_de_una_cuenta_nueva_trae_el_bloque_onboarding_sin_belo(web):
    client, _ = web
    r = new_owner(client).get("/state")
    assert r.status_code == 200
    assert r.json()["onboarding"] == {"completed": False, "steps_done": 1, "steps_total": 6, "next_step": "intro"}


def test_un_espacio_no_lee_el_borrador_de_otro(web):
    client, _ = web
    put(new_owner(client, "uid-a"), 0, income_goal_minor=12_300)
    assert new_owner(client, "uid-b").get("/onboarding").json()["draft"]["income_goal_minor"] is None


# ------------------------------------------------------------------------------------------ paso «conecta tu belo»
def test_sin_vinculo_el_paso_de_belo_espera_y_omitirlo_lo_da_por_hecho(belo_web):
    client, _ = belo_web
    api = new_owner(client)
    v = put(api, 0, intro_seen=True).json()
    assert (v["belo_connected"], v["next_step"], v["steps_done"]) == (False, "belo", 0)
    assert v["steps"][0] == {"key": "belo", "done": False}
    v = put(api, 1, belo_skipped=True).json()
    assert v["draft"]["belo_skipped"] is True and (v["next_step"], v["steps_done"]) == ("income_goal", 1)
    assert api.get("/onboarding").json()["belo_connected"] is False                   # omitir no conecta nada


def test_con_belo_conectado_el_paso_ya_esta_hecho_sin_omitirlo(belo_web):
    client, _ = belo_web
    api = connected(client)
    put(api, 0, intro_seen=True)
    v = api.get("/onboarding").json()
    assert (v["belo_connected"], v["draft"]["belo_skipped"], v["next_step"]) == (True, False, "income_goal")
    assert v["steps"][0] == {"key": "belo", "done": True}


def test_el_onboarding_no_lee_a_belo(belo_web, reader):
    client, _ = belo_web
    api = connected(client)
    before = len(reader.calls)
    api.get("/onboarding")
    put(api, 0, intro_seen=True)
    assert len(reader.calls) == before


# ------------------------------------------------------------------------------------------ frontera de importaciones
FORBIDDEN = ("pipeline", "guardian", "executor", "belo_write", "vault_moves", "transfers")
ROOT = Path(__file__).resolve().parent.parent / "apoyo"


def offenders(source: str) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            found.add(base)
            found.update(f"{base}.{a.name}" for a in node.names)
    return {n for n in found if any(part in FORBIDDEN for part in n.split("."))}


def test_la_guarda_de_importaciones_detecta_cada_forma():                     # sonda negativa: sin ella la guarda no prueba nada
    assert offenders("import apoyo.pipeline")
    assert offenders("from apoyo.pipeline import Pipeline")
    assert offenders("from apoyo import guardian")
    assert offenders("from apoyo.belo_write import w")
    assert offenders("from apoyo.executor.x import y")
    assert not offenders("from apoyo.ledger import Ledger")


def test_onboarding_y_sus_rutas_no_tocan_dinero():
    files = [*(ROOT / "onboarding").glob("*.py"), ROOT / "api" / "onboarding_routes.py", ROOT / "api" / "mandate_checks.py"]
    assert len(files) >= 6
    for f in files:
        bad = offenders(f.read_text(encoding="utf-8"))
        assert not bad, f"{f.name} importa {bad}"
