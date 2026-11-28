"""«Tu equipo»: pagar a un colaborador cuando entra el cobro de su proyecto, con las guardas del apoyo familiar.

Reloj fijo `2026-11-28T15:00:00Z`. La tasa ARS de este archivo es 1.730, la que produce las cifras de la toma del pitch
(`build-in-public/pitch/tomas/cifras.md`): Graciela USD 52,03 y Tomás USD 115,61.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest

from apoyo.api.presenter import Presenter
from apoyo.cuts import team_due_at
from apoyo.domain import MandateRules, Money, is_team_role
from apoyo.domain.types import FxRate, PlannerState
from apoyo.explain import PROPOSAL_NOTE
from apoyo.planner import build_menu
from apoyo.prices import FixedPriceFeed
from apoyo.telegram import texts
from apoyo.views import AppViews

from .conftest import demo_cut
from .helpers import lucia_rules, make, new_space
from .test_belo_real import TXS, FakeMcp, link, real_settings, tx  # noqa: F401  (fixtures y helpers del vínculo real)

ARJUN_NOTE = ("Pagué USD {amount} a Arjun por el proyecto. Por banco te habría costado comisión y días; "
              "por belo, minutos.")
FX = {"ARS": FxRate(Decimal("1730"), "belo_public_api"), "PEN": FxRate(Decimal("3.75"), "simulated_fixed")}


@pytest.fixture
def prices() -> FixedPriceFeed:
    return FixedPriceFeed(ars=Decimal("1730"))


# ---------------------------------------------------------------- las cifras de la demo NO cambian sin el proyecto
def test_sin_cobro_del_proyecto_el_corte_de_lucia_da_las_cifras_de_cifras_md(api, app, clock):
    api.collect("us_client", "c1")
    cut = demo_cut(api, app, clock)
    assert cut["outcome"] == "planned" and cut["base"]["display"] == "USD 1.200,00"
    assert [c["payer_label"] for c in cut["collections"]] == ["Cliente de EE. UU."]
    rows = cut["intents"]
    assert [(i["kind"], i["team"]) for i in rows] == [("own_payment", False), ("own_payment", False),
                                                      ("support_transfer", False), ("support_transfer", False),
                                                      ("savings_conversion", False)]
    rent, phone, graciela, tomas, ahorro = rows
    assert (rent["debit"]["display"], phone["debit"]["display"]) == ("USD 480,00", "USD 40,00")
    assert (graciela["debit"]["display"], graciela["status"]) == ("USD 52,03", "executed")
    assert (tomas["debit"]["display"], tomas["status"]) == ("USD 115,61", "pending_approval")
    assert ahorro["debit"]["display"] == "USD 63,70"
    assert cut["buffer_reserved"]["display"] == "USD 300,00"
    assert "equipo" not in cut["explanation"].lower()
    summary = api.get("/summary").json()
    assert summary["free"]["display"] == "USD 148,66"
    assert [line["key"] for line in summary["lines"]] == ["came_in", "own_payments", "support", "saved", "buffer",
                                                          "pending_ok"]
    assert summary["support"]["display"] == "USD 52,03" and summary["pending_ok"]["display"] == "USD 115,61"
    assert summary["team"]["amount_minor"] == 0 and "equipo" not in summary["text"]


def test_el_plan_de_lucia_ya_trae_a_arjun_pero_sin_proyecto_no_se_le_paga(api):
    mv = api.get("/mandate").json()
    team = mv["mandate"]["rules"]["team"]
    assert len(team) == 1 and team[0]["pay_amount_minor"] == 25_000 and team[0]["pay_currency"] == "USD"
    arjun = next(b for b in mv["beneficiaries"] if b["display_name"] == "Arjun")
    assert arjun["relationship"] == "colaborador" and arjun["destinations"][0]["kind"] == "belo_tag"
    assert arjun["destinations"][0]["verification"]["status"] == "verified"
    assert mv["mandate"]["rules"]["priority_order"] == ["obligations", "team", "support", "buffer", "savings"]
    assert any(line.startswith("Equipo: a Arjun le pago USD 250,00 cuando cobras «Proyecto con agencia»")
               for line in mv["mandate"]["rules_plain"])
    assert "Orden de prioridad: pagos propios, equipo, apoyo, reserva, ahorro." in mv["mandate"]["rules_plain"]


# ---------------------------------------------------------------- con el cobro del proyecto
def test_el_cobro_del_proyecto_paga_a_arjun_antes_que_el_apoyo_y_pide_ok_sobre_el_umbral(api, app, clock):
    api.collect("us_client", "c1")
    api.collect("agency_project", "c2")
    period = api.get("/period").json()
    assert [c["payer_label"] for c in period["collections"]] == ["Cliente de EE. UU.",
                                                                 "Proyecto con agencia de EE. UU."]
    pv = period["preview"]
    assert [m["team"] for m in pv["moves"]] == [False, False, True, False, False, False]
    assert pv["moves"][2]["label"] == "Equipo (proyecto)" and pv["moves"][2]["purpose"] == "proyecto"

    cut = demo_cut(api, app, clock)
    assert cut["base"]["display"] == "USD 2.000,00"
    got = [(i["kind"], i["team"], i["debit"]["display"], i["status"]) for i in cut["intents"]]
    assert got == [("own_payment", False, "USD 480,00", "executed"),
                   ("own_payment", False, "USD 40,00", "executed"),
                   ("support_transfer", True, "USD 250,00", "pending_approval"),     # 250 supera el umbral de USD 100
                   ("support_transfer", False, "USD 52,03", "executed"),
                   ("support_transfer", False, "USD 115,61", "pending_approval"),
                   ("savings_conversion", False, "USD 228,70", "executed")]
    arjun = cut["intents"][2]
    assert arjun["beneficiary"]["display_name"] == "Arjun" and arjun["purpose"] == "proyecto"
    assert arjun["destination"]["kind"] == "belo_tag"
    assert arjun["verdict"]["primary_code"] == "NEEDS_APPROVAL_ABOVE_THRESHOLD"
    assert arjun["explanation"]["text"].startswith("Preparé USD 250,00 para Arjun (proyecto).")
    assert cut["buffer_reserved"]["display"] == "USD 300,00"
    assert "Necesita tu OK: USD 250,00 para Arjun y USD 115,61 para Tomás." in cut["explanation"]
    assert "tu equipo USD 250,00, apoyo USD 167,64" in cut["explanation"]

    done = api.post(f"/approvals/{arjun['approval']['id']}/decision", {"decision": "approve"}).json()
    assert done["status"] == "executed" and done["team"] is True
    assert done["execution"]["rail"]["token"] == "USDT"
    assert done["explanation"]["template_id"] == "team.executed"
    assert done["explanation"]["text"].startswith(ARJUN_NOTE.format(amount="250,00"))
    assert done["explanation"]["text"].endswith("Lo aprobaste tú.")

    summary = api.get("/summary").json()
    assert [line["key"] for line in summary["lines"]][:3] == ["came_in", "own_payments", "team"]
    assert next(line for line in summary["lines"] if line["key"] == "team") == {
        "key": "team", "label": "Tu equipo", "sign": "-", "amount": summary["team"]}
    assert summary["team"]["display"] == "USD 250,00" and summary["support"]["display"] == "USD 52,03"
    assert [p["beneficiary"] for p in summary["team_payments"]] == ["Arjun"]
    assert [p["beneficiary"] for p in summary["support_by_purpose"]] == ["Graciela"]
    assert "pagaste USD 250,00 a tu equipo, apoyaste con USD 52,03" in summary["text"]


def test_el_pago_a_arjun_no_gasta_el_tope_del_apoyo_familiar(api, app, clock):
    """Con el cobro del proyecto el tope mensual (15 % de USD 2.000 = USD 300) no se parte con el equipo."""
    api.collect("us_client", "c1")
    api.collect("agency_project", "c2")
    cut = demo_cut(api, app, clock)
    assert cut["choice"]["reason_code"] == "AS_MANDATED"
    month = api.get("/state").json()["month"]
    assert month["support_cap"]["display"] == "USD 300,00" and month["support_committed"]["display"] == "USD 167,64"


def test_el_proyecto_cobrado_despues_de_un_corte_previo_paga_solo_al_equipo(api, app, clock):
    api.collect("us_client", "c1")
    demo_cut(api, app, clock)
    clock.advance(minutes=1)
    api.collect("agency_project", "c2")
    cut = demo_cut(api, app, clock)
    assert cut["base"]["display"] == "USD 800,00"
    paid = [(i["beneficiary"]["display_name"], i["debit"]["display"]) for i in cut["intents"]
            if i["kind"] == "support_transfer"]
    assert paid == [("Arjun", "USD 250,00")]


def _sign_with_team_amount(api, minor: int) -> None:
    mv = api.get("/mandate").json()
    rules = mv["mandate"]["rules"]
    rules["team"][0]["pay_amount_minor"] = minor
    r = api.post("/mandate", {"base_version": mv["mandate"]["version"], "rules": rules, "acknowledged_warnings": []})
    assert r.status_code == 200, r.text


def test_bajo_el_umbral_el_pago_a_arjun_sale_automatico_con_su_explicacion(api, app, clock):
    _sign_with_team_amount(api, 9_000)
    api.collect("agency_project", "c2")
    cut = demo_cut(api, app, clock)
    team = [i for i in cut["intents"] if i["team"]]
    assert len(team) == 1 and team[0]["status"] == "executed" and team[0]["approval"] is None
    assert team[0]["verdict"]["outcome"] == "auto"
    assert team[0]["explanation"]["text"] == ARJUN_NOTE.format(amount="90,00") + " Está dentro del plan que firmaste."
    assert team[0]["execution"]["rail"]["token"] == "USDT" and team[0]["execution"]["rail"]["simulated"] is True
    assert "tu equipo USD 90,00" in cut["explanation"]


def test_el_pago_a_arjun_respeta_el_tope_por_movimiento(api, app, clock):
    """USD 260 supera el tope por movimiento (USD 250): se frena aunque sea trabajo ya hecho."""
    _sign_with_team_amount(api, 26_000)
    api.collect("agency_project", "c2")
    cut = demo_cut(api, app, clock)
    arjun = next(i for i in cut["intents"] if i["team"])
    assert arjun["status"] == "blocked" and arjun["verdict"]["primary_code"] == "OVER_PER_MOVE_CAP"


def test_sin_confirmar_la_palabra_secreta_no_se_le_paga_a_un_colaborador_nuevo(api, app, clock):
    mv = api.get("/mandate").json()
    ben = api.post("/beneficiaries", {"display_name": "Meera", "relationship": "Colaboradora"}).json()
    r = api.post("/destinations", {"beneficiary_id": ben["id"], "kind": "belo_tag", "address": "meera.dev",
                                   "label": "Meera · belo", "secret_word": "girasol", "secret_shared_by_call": True})
    assert r.status_code == 200, r.text
    dest = r.json()["destination"]
    assert dest["verification"]["status"] == "pending_verification"
    rules = mv["mandate"]["rules"]
    rules["team"] = [{"beneficiary_id": ben["id"], "destination_id": dest["id"], "project": "Proyecto con agencia",
                      "pay_amount_minor": 5_000, "pay_currency": "USD"}]
    signed = api.post("/mandate", {"base_version": mv["mandate"]["version"], "rules": rules,
                                   "acknowledged_warnings": []})
    assert signed.status_code == 200, signed.text
    api.collect("agency_project", "c2")
    cut = demo_cut(api, app, clock)
    meera = next(i for i in cut["intents"] if i["team"])
    assert meera["status"] == "blocked" and meera["verdict"]["primary_code"] == "DESTINATION_NOT_VERIFIED"


# ---------------------------------------------------------------- registro del colaborador y firma del plan
def test_un_colaborador_recibe_en_un_belo_con_palabra_secreta_como_la_familia(api, app):
    ben = api.post("/beneficiaries", {"display_name": "Meera", "relationship": "colaboradora"}).json()
    base = {"beneficiary_id": ben["id"], "label": "Meera · belo", "secret_word": "girasol",
            "secret_shared_by_call": True}
    bank = api.post("/destinations", {**base, "kind": "bank_account", "address": "0170000000000099999999"})
    assert bank.status_code == 422 and bank.json()["error"]["code"] == "DESTINATION_INVALID"
    assert "KIND_NOT_ALLOWED" in str(bank.json()["error"]["details"])
    no_word = api.post("/destinations", {**base, "kind": "belo_tag", "address": "meera.dev", "secret_word": None})
    assert no_word.status_code == 422 and "SECRET_REQUIRED" in str(no_word.json()["error"]["details"])
    ok = api.post("/destinations", {**base, "kind": "belo_tag", "address": "@Meera.Dev"})
    assert ok.status_code == 200 and ok.json()["destination"]["verification"]["status"] == "pending_verification"
    tron = "TNPeeaaFB7K9cmo4uQpcU32zGK8G1NYqeL"
    usdt = api.post("/destinations", {**base, "kind": "belo_tag", "address": tron, "label": "Meera · USDT"})
    assert usdt.status_code == 200, usdt.text
    space_id = api.get("/state").json()["space_id"]
    stored = [d["address_normalized"] for d in app.state.container.ledger.destinations(space_id)
              if d["beneficiary_id"] == ben["id"]]
    assert stored == ["meera.dev", tron]        # el usuario se normaliza; la dirección USDT conserva sus mayúsculas


def test_un_familiar_sigue_pudiendo_usar_cuenta_bancaria(api):
    ben = api.post("/beneficiaries", {"display_name": "Rosa", "relationship": "abuela"}).json()
    r = api.post("/destinations", {"beneficiary_id": ben["id"], "kind": "bank_account",
                                   "address": "0170000000000011112222", "label": "Rosa · banco",
                                   "secret_word": "girasol", "secret_shared_by_call": True})
    assert r.status_code == 200, r.text


def test_la_firma_valida_roles_del_equipo_y_del_apoyo(api):
    mv = api.get("/mandate").json()
    graciela = next(b for b in mv["beneficiaries"] if b["display_name"] == "Graciela")
    arjun = next(b for b in mv["beneficiaries"] if b["display_name"] == "Arjun")
    rules = mv["mandate"]["rules"]
    version = mv["mandate"]["version"]

    bad = {**rules, "team": [{**rules["team"][0], "beneficiary_id": graciela["id"],
                              "destination_id": graciela["destinations"][0]["id"]}]}
    r = api.post("/mandate", {"base_version": version, "rules": bad, "acknowledged_warnings": []})
    assert r.status_code == 422
    assert {"path": f"beneficiary_id:{graciela['id']}", "code": "TEAM_BENEFICIARY_NOT_COLLABORATOR"} \
        in r.json()["error"]["details"]

    bad = {**rules, "support": [{**rules["support"][0], "beneficiary_id": arjun["id"],
                                 "destination_id": arjun["destinations"][0]["id"]}]}
    r = api.post("/mandate", {"base_version": version, "rules": bad, "acknowledged_warnings": []})
    assert {"path": f"beneficiary_id:{arjun['id']}", "code": "SUPPORT_BENEFICIARY_IS_TEAM"} \
        in r.json()["error"]["details"]

    dup = {**rules, "team": [rules["team"][0], rules["team"][0]]}
    r = api.post("/mandate", {"base_version": version, "rules": dup, "acknowledged_warnings": []})
    assert {"path": "team", "code": "DUPLICATE_KEY"} in r.json()["error"]["details"]


# ---------------------------------------------------------------- piezas puras
def test_un_plan_firmado_antes_del_equipo_se_lee_con_el_equipo_antes_del_apoyo():
    old = lucia_rules(priority_order=["savings", "obligations", "support", "buffer"])
    assert old.priority_order == ["savings", "obligations", "team", "support", "buffer"] and old.team == []
    assert MandateRules.from_json(old.canonical_json()).priority_order == old.priority_order
    same = lucia_rules(priority_order=["obligations", "support", "buffer", "savings"])
    assert same.priority_order == ["obligations", "team", "support", "buffer", "savings"]


@pytest.mark.parametrize("text,expected", [("colaborador", True), ("Colaboradora", True), ("  COLABORADOR ", True),
                                           ("equipo", True), ("mamá", False), ("", False), (None, False),
                                           ("colaborador de mi mamá", False)])
def test_rol_equipo(text, expected):
    assert is_team_role(text) is expected


def _team_rules(**over):
    return lucia_rules(team=[{"beneficiary_id": "b-arjun", "destination_id": "d-arjun",
                              "project": "Proyecto con agencia", "pay_amount_minor": 25_000, "pay_currency": "USD"}],
                       **over)


def test_el_proyecto_se_reconoce_sin_mayusculas_ni_tildes_en_la_contraparte_o_la_descripcion():
    rules = _team_rules()
    assert len(team_due_at(rules, [("Proyecto con AGENCIA de EE. UU.", None)])) == 1
    assert len(team_due_at(rules, [(None, "pago del proyecto con agéncia")])) == 1
    assert team_due_at(rules, [("Cliente de EE. UU.", "Proyecto freelance")]) == []
    assert team_due_at(rules, []) == []
    assert team_due_at(lucia_rules(), [("Proyecto con agencia", None)]) == []


def test_planificador_orden_por_defecto_pagos_equipo_apoyo_reserva_ahorro():
    rules = _team_rules()
    due = [(ob, "2026-11") for ob in rules.obligations]
    menu = build_menu(rules, Money(200_000, "USD"), PlannerState(income_month=200_000), FX, due, rules.team)
    keys = [m.move_key for m in menu.options[0].moves]
    assert keys == ["ob:rent:2026-11", "ob:phone_internet:2026-11", "team:b-arjun:proyecto con agencia",
                    "sup:b-graciela", "sup:b-tomas", "sav:Viaje a Rosario"]
    team = menu.options[0].moves[2]
    assert team.team and team.kind == "support_transfer" and team.purpose == "proyecto"
    assert team.debit == Money(25_000, "USD") and team.pay == Money(25_000, "USD")


def test_planificador_sin_cobro_del_proyecto_no_agrega_nada():
    rules = _team_rules()
    due = [(ob, "2026-11") for ob in rules.obligations]
    state = PlannerState(income_month=120_000)
    with_rule = build_menu(rules, Money(120_000, "USD"), state, FX, due, [])
    assert with_rule == build_menu(lucia_rules(), Money(120_000, "USD"), state, FX, due)


# ---------------------------------------------------------------- belo real: solo propuesta
async def test_en_una_cuenta_real_el_pago_al_equipo_es_una_propuesta_y_no_mueve_dinero(real_settings, clock, prices):
    mcp = FakeMcp([*TXS, tx("d9", "deposit", "800.00", "2026-11-26T15:00:00Z", cur="USDT",
                            desc="Proyecto con agencia de EE. UU.")])
    c = make(real_settings, clock, prices, belo_mcp_reader=mcp)
    sid = await new_space(c, kind="owner")
    link(c, sid)
    report = await c.pipeline.run_cut(sid, clock.now, "schedule")
    cut = await Presenter(c).cut_json(c.ledger.cut_run(report.cut_run_id))
    team = [i for i in cut["intents"] if i["team"]]
    assert len(team) == 1 and team[0]["status"] == "proposed" and team[0]["execution"] is None
    assert team[0]["verdict"] is None and team[0]["explanation"]["template_id"] == "team.proposed"
    assert team[0]["explanation"]["text"] == "Propongo pagar USD 250,00 a Arjun por el proyecto. " + PROPOSAL_NOTE
    assert "Pagué" not in team[0]["explanation"]["text"] and "minutos" not in team[0]["explanation"]["text"]
    n = lambda t: c.ledger.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # noqa: E731
    assert n("policy_verdicts") == n("execution_starts") == n("execution_results") == 0
    assert "tu equipo USD 250,00" in cut["explanation"] and PROPOSAL_NOTE in cut["explanation"]
    summary = await Presenter(c).summary(sid, "2026-11")
    assert summary["team"]["display"] == "USD 250,00" and "pagar USD 250,00 a tu equipo" in summary["text"]
    assert any(line["label"] == "Tu equipo (propuesta)" for line in summary["lines"])


# ---------------------------------------------------------------- Telegram
def test_el_aviso_de_telegram_trae_la_linea_del_equipo_y_el_mismo_aprobar_no_enviar(api, app, clock):
    api.collect("us_client", "c1")
    api.collect("agency_project", "c2")
    cut = demo_cut(api, app, clock)
    views = AppViews()
    views.bind(app.state.container)
    notice = asyncio.run(views.cut_notice(api.get("/state").json()["space_id"], cut["id"]))
    assert "tu equipo USD 250,00" in notice.text
    assert next(line for line in notice.lines if "Arjun" in line).startswith("Preparé USD 250,00 para Arjun (proyecto).")
    assert sorted(a.text.split(" para ")[1].split(" ")[0] for a in notice.approvals) == ["Arjun", "Tomás"]
    assert texts.APPROVE_LABEL == "Aprobar" and texts.REJECT_LABEL == "No enviar"
    assert "pagarte lo del proyecto" in texts.verification_request("Lucía", "Arjun", "Arjun · belo", "****gner", True)
    assert "enviarte apoyo" in texts.verification_request("Lucía", "Graciela", "x", "****1234")
