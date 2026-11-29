"""Criterio de cierre: el guion de Lucía produce EXACTAMENTE las cifras de la spec (spec §2, functional §11).

Reloj fijo `2026-11-28T15:00:00Z` (vie 10:00 en Lima), tasa de prueba ARS 1.750 y S/ 3,75 por USD, dos cobros
1.200 + 800 y un corte de demo a los 10 s.
"""

from __future__ import annotations

from .conftest import demo_cut, run_scheduler


def _collections(api):
    return api.two_collections()


def test_los_cobros_se_acumulan_y_no_mueven_nada(api):
    r = _collections(api)
    assert r.status_code == 200, r.text
    period = r.json()["period"]
    assert r.json()["collection"]["payer_label"] == "Proyecto freelance"
    assert period["collected"]["display"] == "USD 2.000,00" and period["last_cut_at"] is None
    assert [c["amount"]["display"] for c in period["collections"]] == ["USD 1.200,00", "USD 800,00"]
    assert [c["payer_label"] for c in period["collections"]] == ["Cliente de EE. UU.", "Proyecto freelance"]
    assert period["collections"][0]["occurred_local"] == "sáb 28-nov 10:00"
    # el agente no movió nada: solo hay vista previa
    assert api.get("/feed").json()["intents"] == []
    st = api.get("/state").json()
    assert st["balances"]["spendable"]["display"] == "USD 2.000,00" and st["balances"]["reserved"]["display"] == "USD 0,00"
    assert st["period"]["collected"]["display"] == "USD 2.000,00" and st["period"]["collections_count"] == 2
    pv = period["preview"]
    assert pv["option_key"] == "as_mandated" and pv["trimmed"] is False
    assert pv["buffer_reserved"]["display"] == "USD 300,00" and pv["buffer_required"]["display"] == "USD 300,00"
    assert [m["required"] for m in pv["moves"]] == [m["debit"] for m in pv["moves"]]    # sin recorte: requerido = proyectado
    assert [m["debit"]["display"] for m in pv["moves"]] == ["USD 480,00", "USD 40,00", "USD 51,43", "USD 114,29",
                                                              "USD 304,28"]
    assert period["month_progress"]["obligations_covered"] == 0 and period["month_progress"]["obligations_total"] == 2
    assert period["month_progress"]["expected_month"]["display"] == "USD 2.000,00"


def test_simular_corte_produce_el_reparto_exacto(api, app, clock):
    _collections(api)
    r = api.post("/demo/cut", {"in_seconds": 10})
    assert r.status_code == 200, r.text
    nxt = r.json()["next_cut"]
    assert nxt["trigger"] == "demo" and nxt["seconds_left"] == 10 and nxt["scheduled_for"] == "2026-11-28T15:00:10.000Z"
    assert api.get("/state").json()["period"]["next_cut"] == {**nxt, "seconds_left": 10}
    clock.advance(seconds=10)
    run_scheduler(app)
    cut = api.get(f"/cuts/{api.get('/cuts').json()['cuts'][0]['id']}").json()

    assert cut["outcome"] == "planned" and cut["trigger"] == "demo" and cut["base"]["display"] == "USD 2.000,00"
    assert cut["buffer_reserved"]["display"] == "USD 300,00" and cut["scheduled_local"] == "sáb 28-nov 10:00"
    assert [c["amount"]["display"] for c in cut["collections"]] == ["USD 1.200,00", "USD 800,00"]
    rows = cut["intents"]
    assert [i["status"] for i in rows] == ["executed", "executed", "executed", "pending_approval", "executed"]
    rent, phone, graciela, tomas, ahorro = rows
    assert (rent["debit"]["display"], rent["pay"]["display"]) == ("USD 480,00", "S/ 1.800,00")
    assert (phone["debit"]["display"], phone["pay"]["display"]) == ("USD 40,00", "S/ 150,00")
    assert (graciela["debit"]["display"], graciela["pay"]["display"]) == ("USD 51,43", "ARS 90.000,00")
    assert (tomas["debit"]["display"], tomas["pay"]["display"]) == ("USD 114,29", "ARS 200.000,00")
    assert (ahorro["debit"]["display"], ahorro["pay"]["display"]) == ("USD 304,28", "USD 304,28")
    assert [i["obligation_month"] for i in rows] == ["2026-11", "2026-11", None, None, None]    # los pagos son los vencidos
    assert all(i["cut_run_id"] == cut["id"] and i["plan_id"] == cut["plan_id"] for i in rows)
    assert tomas["verdict"]["primary_code"] == "NEEDS_APPROVAL_ABOVE_THRESHOLD"
    assert tomas["approval"]["decision"] is None and tomas["approval"]["seconds_left"] == 900
    assert tomas["approval"]["window_minutes"] == 15 and tomas["approval"]["decided_via"] is None
    assert graciela["verdict"]["primary_code"] == "WITHIN_MANDATE"
    assert cut["choice"] == {"option_key": "as_mandated", "chosen_by": "single_option", "reason_code": "AS_MANDATED",
                             "trim_reason": None}
    assert cut["pending_approvals"] == 1
    assert cut["explanation"] == (
        "Corte del sáb 28-nov 10:00: repartí USD 2.000,00 que cobraste en el período. Pagos propios USD 520,00, "
        "apoyo USD 165,72, reserva USD 300,00, ahorro USD 304,28. Necesita tu OK: USD 114,29 para Tomás.")

    st = api.get("/state").json()
    assert st["balances"]["free"]["display"] == "USD 710,00"
    assert st["balances"]["reserved"]["display"] == "USD 114,29"
    assert st["balances"]["goal"]["amount"]["display"] == "USD 844,28"
    assert st["balances"]["goal"]["target"]["display"] == "USD 1.200,00"
    assert st["balances"]["goal"]["yield_month"]["amount"]["display"] == "USD 2,53"
    assert st["pending_approvals"] == 1 and st["period"]["collections_count"] == 0
    assert st["month"]["support_committed"]["display"] == "USD 165,72"
    assert st["month"]["support_cap"]["display"] == "USD 300,00" and st["month"]["saved"]["display"] == "USD 304,28"
    assert st["latest_cut"]["id"] == cut["id"] and st["latest_cut"]["pending_approvals"] == 1
    assert st["telegram"] == {"mode": "off", "bot_username": None, "owner_linked": False}
    assert st["timezone"] == "America/Lima"
    # lo cobrado ya está repartido: el período queda vacío y la fecha del último corte se ve
    period = api.get("/period").json()
    assert period["collections"] == [] and period["collected"]["display"] == "USD 0,00" and period["preview"] is None
    assert period["last_cut_at"] == "2026-11-28T15:00:10.000Z"
    assert period["month_progress"]["obligations_covered"] == 2


def test_aprobar_a_tomas_lo_ejecuta_y_tu_mes_cierra_el_guion(api, app, clock):
    _collections(api)
    cut = demo_cut(api, app, clock)
    tomas = cut["intents"][3]
    before = api.get("/summary").json()
    assert before["free"]["display"] == "USD 710,00" and before["support"]["display"] == "USD 51,43"
    assert before["pending_ok"]["display"] == "USD 114,29"      # con Tomás pendiente el libre ya es el mismo
    assert [line["key"] for line in before["lines"]] == ["came_in", "own_payments", "support", "saved", "buffer",
                                                         "pending_ok"]

    r = api.post(f"/approvals/{tomas['approval']['id']}/decision", {"decision": "approve"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "executed" and r.json()["execution"]["outcome"] == "succeeded"
    assert r.json()["approval"]["decided_via"] == "web"
    assert r.json()["execution"]["rail"] == {"token": "ARGt", "network": "arbitrum", "simulated": True,
                                              "quote": {"rate": "1750", "source": "belo_public_api",
                                                        "pair_code": None, "fetched_at": None}}
    s = api.get("/summary").json()
    assert s["free"]["display"] == "USD 710,00" and s["free_label"] == "Libre"
    assert [(line["key"], line["sign"], line["amount"]["display"]) for line in s["lines"]] == [
        ("came_in", "+", "USD 2.000,00"), ("own_payments", "-", "USD 520,00"), ("support", "-", "USD 165,72"),
        ("saved", "-", "USD 304,28"), ("buffer", "-", "USD 300,00")]
    assert s["text"] == ("En noviembre entraron USD 2.000,00. Pagaste USD 520,00 de lo tuyo, apoyaste con USD 165,72 "
                         "(la luz y el gas de Graciela y la cuota de la facultad de Tomás), guardaste USD 304,28 y "
                         "dejaste USD 300,00 de reserva. Libre: USD 710,00.")
    assert [(p["beneficiary"], p["debit"]["display"]) for p in s["support_by_purpose"]] == [
        ("Graciela", "USD 51,43"), ("Tomás", "USD 114,29")]
    assert s["yield"]["amount"]["display"] == "USD 2,53" and s["yield"]["simulated"] is True
    assert s["yield"]["label"] == "Rendimiento generado este mes · variable, puede bajar · simulado"
    assert api.get("/state").json()["balances"]["reserved"]["display"] == "USD 0,00"


def test_rechazar_a_tomas_libera_la_reserva_y_sube_el_libre(api, app, clock):
    _collections(api)
    tomas = demo_cut(api, app, clock)["intents"][3]
    r = api.post(f"/approvals/{tomas['approval']['id']}/decision", {"decision": "reject"})
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    assert r.json()["explanation"]["text"] == ("No envié ARS 200.000,00 a Tomás · Rosario: elegiste «No enviar». "
                                                "La reserva quedó libre.")
    s = api.get("/summary").json()
    assert s["free"]["display"] == "USD 824,29" and s["pending_ok"]["display"] == "USD 0,00"


def test_dejar_caducar_a_tomas_lo_rechaza_y_libera_la_reserva(api, app, clock):
    _collections(api)
    tomas = demo_cut(api, app, clock)["intents"][3]
    clock.advance(minutes=15, seconds=1)
    # sin barrido todavía: la caducidad sale del reloj
    feed = api.get("/feed").json()["intents"]
    assert next(i for i in feed if i["id"] == tomas["id"])["status"] == "expired"
    r = api.post(f"/approvals/{tomas['approval']['id']}/decision", {"decision": "approve"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "APPROVAL_EXPIRED"
    st = api.get("/state").json()
    assert st["balances"]["reserved"]["display"] == "USD 0,00" and st["pending_approvals"] == 0
    tm = next(i for i in api.get("/feed").json()["intents"] if i["id"] == tomas["id"])
    assert tm["status"] == "expired" and tm["execution"] is None and tm["approval"]["decided_via"] == "system"
    assert tm["explanation"]["text"] == ("No envié ARS 200.000,00 a Tomás · Rosario: pasó el plazo de 15 min sin tu OK. "
                                         "La reserva quedó libre.")


def test_frases_exactas(api, app, clock):
    _collections(api)
    cut = demo_cut(api, app, clock)
    rent, phone, graciela, tomas, ahorro = (i["explanation"]["text"] for i in cut["intents"])
    assert rent == ("Pagué S/ 1.800,00 (USD 480,00) de Alquiler · Lima con tu Visa virtual: es tu pago fijo del día 5. "
                    "Está dentro del plan que firmaste.")
    assert graciela == ("Envié ARS 90.000,00 (USD 51,43) a Graciela para luz y gas por transferencia (simulada) al "
                        "destino registrado. Está dentro del plan que firmaste.")
    assert tomas == ("Preparé ARS 200.000,00 (USD 114,29) para Tomás (cuota de la facultad). "
                     "Supera tu umbral de USD 100,00: necesita tu OK. Queda reservado; si no respondes antes de las "
                     "10:15, no se envía.")
    assert ahorro == ("Aparté USD 304,28 en dólares digitales en tu meta «Viaje a Rosario» "
                      "(USD 844,28 de USD 1.200,00). El rendimiento es variable y puede bajar: no está garantizado. "
                      "Te propongo poner USD 304,28 en tu alcancía «Viaje a Rosario» (USDC, 2,32 % anual): es la de "
                      "tu meta y está en dólares, como tu ahorro. Rendiría ~USD 0,59 al mes (estimado; la tasa es "
                      "variable y puede bajar). «Fondo flexible» rinde más (USDT, 3,33 %), pero no es la de tu meta: si prefieres "
                      "rendimiento, cámbialo tú. Elo propone; no mueve dinero.")
    assert phone.startswith("Pagué S/ 150,00 (USD 40,00) de Celular e internet")


def test_el_usuario_no_ve_cripto_el_token_solo_va_en_el_rail(api, app, clock):
    _collections(api)
    cut = demo_cut(api, app, clock)
    assert cut["intents"][4]["execution"]["rail"]["token"] == "USDT"
    for i in cut["intents"]:
        # la única frase que nombra la moneda es la de dónde ahorrar: la alcancía se llama por su moneda en belo
        text = i["explanation"]["text"].split(" Te propongo poner ")[0]
        visible = f"{text} {i['pay']['display']} {i['debit']['display']}"
        assert "USDT" not in visible and "USDC" not in visible
    st = api.get("/state").json()
    assert st["balances"]["goal"]["amount"]["currency"] == "USDT"
    assert "USDT" not in st["balances"]["goal"]["amount"]["display"]
    assert "USDT" not in st["balances"]["goal"]["yield_month"]["amount"]["display"]
