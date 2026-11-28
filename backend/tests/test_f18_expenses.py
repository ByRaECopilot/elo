"""F-18: lo que Lucía paga con belo aparece solo en su actividad, el agente lo categoriza, ella corrige o agrega un
detalle (web y Telegram) y Tu mes en simple lo resta de libre. Sin red: el modelo y Telegram son falsos."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from apoyo.agent.intents import categorize_expense, classify_message
from apoyo.belo import CardDeclined
from apoyo.domain.expenses import amounts_in, guess_category, heuristic_claim, is_doubtful
from apoyo.domain.ports import NullNotifier
from apoyo.prices import FixedPriceFeed

from . import telegram_fakes as fk
from .conftest import ORIGIN, Api, demo_cut
from .helpers import make, new_space
from .telegram_helpers import LUCIA_CHAT, STRANGER, link_chat, make_tg, press, send

UBER = ("Taxi", 2_500)                       # S/ 25,00 = USD 6,67 (3,75 soles por dólar, redondeo hacia arriba)
PLAZA = ("Supermercado", 14_000)                # S/ 140,00 = USD 37,34
DELTA = ("Inversiones Delta S.A.C.", 6_000)  # S/ 60,00 = USD 16,00; las reglas no lo reconocen


async def pay(c, space: str, merchant: str, amount_minor: int, *, rid: str, currency: str = "PEN",
              usd: int | None = None) -> None:
    """Una compra con la Visa virtual del simulador, ya observada por el registro (sin categorizar todavía)."""
    if usd is None:
        usd, _, _ = await c.expenses.quote_usd(currency, amount_minor)
    await c.controls.inject_card_purchase(space, merchant=merchant, amount_minor=amount_minor, currency=currency,
                                          usd_debit_minor=usd, client_request_id=rid)
    await c.pipeline.observer.sync(space)


async def fund(c, space: str, amount: int = 200_000) -> None:
    await c.controls.inject_income(space, amount, "USD", "fund")


# ------------------------------------------------------------------------------------------ reglas sin red
@pytest.mark.parametrize("text,category", [
    ("Taxi", "transport"), ("Supermercado", "food"), ("Uber", "transport"), ("Plaza Vea", "food"), ("Netflix", "services"), ("Inkafarma", "health"),
    ("Cinemark", "leisure"), ("Ripley", "shopping"), ("Udemy", "education"), ("Alquiler de julio", "housing"),
    ("Inversiones Delta S.A.C.", "other"), ("", "other"), ("busco algo", "other"),
])
def test_categoria_por_comercio(text, category):
    assert guess_category(text) == category


def test_montos_en_texto_libre():
    assert amounts_in("gasté 25 soles") == [(2500, "PEN")]
    assert amounts_in("S/ 25,50") == [(2550, "PEN")]
    assert amounts_in("pagué 1.200,50 dólares") == [(120050, "USD")]
    assert amounts_in("12.5 usd") == [(1250, "USD")]
    assert amounts_in("1,200 pesos") == [(120000, "ARS")]
    assert amounts_in("sin cifras") == []


def test_lectura_de_un_gasto_contado():
    claim = heuristic_claim("gasté 25 soles en taxi al aeropuerto")
    assert (claim.amount_minor, claim.currency, claim.category, claim.note) == (2500, "PEN", "transport",
                                                                              "taxi al aeropuerto")
    assert heuristic_claim("quiero pagar el alquiler de 1800 soles cada mes") is None      # es un plan
    assert heuristic_claim("gasté 25 y 30") is None                                      # ambiguo: no se adivina
    assert heuristic_claim("hola") is None


def test_una_categoria_otros_que_nadie_eligio_es_una_duda():
    assert is_doubtful("other", "rules") and is_doubtful("other", "llm")
    assert not is_doubtful("other", "user") and not is_doubtful("food", "rules")


# ------------------------------------------------------------------------------------------ el agente
async def test_el_modelo_clasifica_un_gasto_y_el_monto_debe_estar_en_el_texto():
    llm = fk.FakeLLM(intent={"intent": "expense", "expense": {"amount": 25, "category": "transport", "note": "taxi"}})
    got = await classify_message(llm, "gasté 25 soles en taxi", "s1")
    assert got.intent == "expense" and got.source == "llm"
    assert (got.expense.amount_minor, got.expense.currency, got.expense.category) == (2500, "PEN", "transport")
    invented = fk.FakeLLM(intent={"intent": "expense", "expense": {"amount": 99, "category": "food"}})
    got = await classify_message(invented, "gasté 25 soles en taxi", "s1")
    assert got.source == "rules" and got.expense.amount_minor == 2500          # el monto inventado se descarta


async def test_modelo_caido_o_con_salida_invalida_lee_por_reglas():
    got = await classify_message(fk.FakeLLM(ok=False), "gasté 25 soles en Uber", None)
    assert got.intent == "expense" and got.source == "rules" and got.expense.category == "transport"
    bad = fk.FakeLLM(intent={"intent": "expense", "expense": {"amount": 25, "category": "inventada"}})
    assert (await classify_message(bad, "gasté 25 soles", None)).source == "rules"
    assert (await classify_message(fk.FakeLLM(ok=False), "hola", None)).intent == "plan"


async def test_categorizar_un_comercio_con_el_modelo():
    assert await categorize_expense(fk.FakeLLM(category="leisure"), "Inversiones Delta", "s1") == "leisure"
    assert await categorize_expense(fk.FakeLLM(category="other"), "Inversiones Delta", "s1") is None
    assert await categorize_expense(fk.FakeLLM(ok=False), "Inversiones Delta", "s1") is None
    assert await categorize_expense(fk.FakeLLM(category="inventada"), "Inversiones Delta", "s1") is None


# ------------------------------------------------------------------------------------------ web: Tu mes
def _free(api) -> int:
    return api.get("/summary").json()["free"]["amount_minor"]


def test_una_compra_con_la_tarjeta_aparece_categorizada_y_se_resta_de_libre(api, app, clock):
    api.two_collections()
    demo_cut(api, app, clock)
    free_before = _free(api)
    assert api.get("/expenses").json()["expenses"] == []        # los pagos propios del corte no son gastos

    r = api.post("/demo/card-purchase")
    assert r.status_code == 200, r.text
    [e] = r.json()["expenses"]
    assert (e["merchant"], e["category"], e["category_label"], e["categorized_by"], e["doubtful"]) == (
        "Taxi", "transport", "Transporte", "rules", False)
    assert e["amount"]["display"] == "S/ 25,00" and e["usd"]["display"] == "USD 6,67"
    assert e["fx"]["rate"] == "3.75" and e["note"] is None

    s = api.get("/summary").json()
    assert s["expenses"]["amount_minor"] == 667 and s["free"]["amount_minor"] == free_before - 667
    keys = [l["key"] for l in s["lines"]]
    assert keys[keys.index("buffer") + 1] == "expenses"
    assert next(l for l in s["lines"] if l["key"] == "expenses") == {
        "key": "expenses", "label": "Gastos", "sign": "-", "amount": s["expenses"]}
    assert s["expenses_by_category"] == [{
        "category": "transport", "label": "Transporte", "count": 1, "amount": s["expenses"],
        "original": [{"amount_minor": 2500, "currency": "PEN", "display": "S/ 25,00"}]}]
    assert "Pagaste USD 6,67 con belo (Transporte USD 6,67)." in s["text"]


def test_tres_compras_cifras_de_tu_mes_con_desglose(api, app, clock):
    api.two_collections()
    demo_cut(api, app, clock)
    free_before = _free(api)
    for _ in range(3):
        assert api.post("/demo/card-purchase").status_code == 200
    s = api.get("/summary").json()
    assert [(d["category"], d["amount"]["amount_minor"]) for d in s["expenses_by_category"]] == [
        ("food", 3734), ("other", 1600), ("transport", 667)]
    assert s["expenses"]["amount_minor"] == 6001 and s["expenses"]["display"] == "USD 60,01"
    assert s["free"]["amount_minor"] == free_before - 6001
    assert ("Pagaste USD 60,01 con belo (Comida USD 37,34, Otros USD 16,00 y Transporte USD 6,67)." in s["text"])
    assert s["text"].endswith(f"{s['free_label']}: {s['free']['display']}.")
    listed = api.get("/expenses").json()
    assert [e["merchant"] for e in listed["expenses"]] == ["Inversiones Delta S.A.C.", "Supermercado", "Taxi"]
    assert [e["doubtful"] for e in listed["expenses"]] == [True, False, False]
    assert listed["total"]["display"] == "USD 60,01" and len(listed["categories"]) == 9
    assert api.get("/expenses?month=2026-10").json()["expenses"] == []
    assert api.get("/expenses?month=oct").status_code == 422


def test_sin_gastos_tu_mes_queda_como_antes(api):
    s = api.get("/summary").json()
    assert s["expenses"]["amount_minor"] == 0 and s["expenses_by_category"] == []
    assert "expenses" not in [l["key"] for l in s["lines"]] and "con belo" not in s["text"]


def test_la_tarjeta_sin_saldo_rechaza_la_compra(api):
    r = api.post("/demo/card-purchase")
    assert r.status_code == 409 and r.json()["error"]["code"] == "CARD_DECLINED"
    assert api.get("/expenses").json()["expenses"] == []


def test_corregir_la_categoria_y_el_detalle_en_la_web(api, app, clock):
    api.two_collections()
    demo_cut(api, app, clock)
    [e] = api.post("/demo/card-purchase").json()["expenses"]
    path = f"/expenses/{e['id']}/label"

    r = api.post(path, {"category": "leisure", "note": "  salida con amigas  "})
    assert r.status_code == 200, r.text
    assert (r.json()["category"], r.json()["categorized_by"], r.json()["note"]) == ("leisure", "user", "salida con amigas")
    assert api.post(path, {"category": "leisure", "note": "salida con amigas"}).status_code == 200   # sin cambios
    r = api.post(path, {"note": None})                                    # quitar el detalle, la categoría se queda
    assert (r.json()["category"], r.json()["note"]) == ("leisure", None)
    assert api.post(path, {"note": "x" * 200}).json()["note"] == "x" * 60

    s = api.get("/summary").json()
    assert [d["category"] for d in s["expenses_by_category"]] == ["leisure"] and s["expenses"]["amount_minor"] == 667
    ledger = app.state.container.ledger
    revisions = ledger.conn.execute("SELECT revision, channel, category FROM expense_labels WHERE movement_id=? "
                                    "ORDER BY revision", (e["id"],)).fetchall()
    assert [tuple(r) for r in revisions] == [(1, "system", "transport"), (2, "web", "leisure"), (3, "web", "leisure"),
                                             (4, "web", "leisure")]
    assert api.post(path, {"category": "inventada"}).status_code == 422
    assert api.post(path, {"extra": 1}).status_code == 422
    assert api.post(f"/expenses/{'0' * 32}/label", {"category": "food"}).status_code == 404


def test_otro_espacio_no_puede_tocar_mis_gastos_y_el_post_exige_csrf(api, app, clock):
    api.two_collections()
    demo_cut(api, app, clock)
    [e] = api.post("/demo/card-purchase").json()["expenses"]
    path = f"/expenses/{e['id']}/label"
    assert api.client.post(f"/api/v1{path}", json={"category": "food"}, headers={"Origin": ORIGIN}).status_code == 403
    with TestClient(app, base_url=ORIGIN) as other_client:
        other = Api(other_client)
        other.login()
        assert other.post(path, {"category": "food"}).status_code == 404
        assert other.get("/expenses").json()["expenses"] == []
    assert api.get("/expenses").json()["expenses"][0]["category"] == "transport"


def test_la_etiqueta_es_append_only(api, app, clock):
    api.two_collections()
    demo_cut(api, app, clock)
    api.post("/demo/card-purchase")
    conn = app.state.container.ledger.conn
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE expense_labels SET category='food'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM expense_labels")


# ------------------------------------------------------------------------------------------ el servicio
class SpyNotifier(NullNotifier):
    def __init__(self) -> None:
        self.batches: list[tuple[str, list[str]]] = []

    async def expenses_recorded(self, space_id, movement_ids):
        self.batches.append((space_id, list(movement_ids)))


async def test_ingerir_categoriza_una_vez_y_avisa_en_lote(settings, clock, prices):
    spy = SpyNotifier()
    c = make(settings, clock, prices, notifier=spy)
    space = await new_space(c)
    await fund(c, space)
    await pay(c, space, *UBER, rid="1")
    await pay(c, space, *PLAZA, rid="2")
    new = await c.expenses.ingest(space)
    assert len(new) == 2 and spy.batches == [(space, new)]
    assert await c.expenses.ingest(space) == [] and len(spy.batches) == 1       # nada se categoriza ni avisa dos veces
    assert c.ledger.expenses.unlabeled(space) == []


async def test_sin_cotizacion_el_gasto_espera_y_se_categoriza_cuando_vuelve(settings, clock):
    prices = FixedPriceFeed(replace(settings, sim_fx_rates={}), ars=Decimal("1750"))
    c = make(settings, clock, prices)
    space = await new_space(c)
    await fund(c, space)
    await pay(c, space, *UBER, rid="1", usd=700)
    assert await c.expenses.ingest(space) == [] and len(c.ledger.expenses.unlabeled(space)) == 1
    prices.settings = settings                                                  # vuelve la cotización
    assert len(await c.expenses.ingest(space)) == 1
    [row] = c.ledger.expenses.month(space, "2026-11", "America/Lima")
    assert (row["usd_minor"], row["category"]) == (667, "transport")


async def test_un_gasto_en_dolares_no_se_convierte(settings, clock, prices):
    c = make(settings, clock, prices)
    space = await new_space(c)
    await fund(c, space)
    await pay(c, space, "Netflix", 1_500, rid="1", currency="USD", usd=1_500)
    await c.expenses.ingest(space)
    [row] = c.ledger.expenses.month(space, "2026-11", "America/Lima")
    assert (row["usd_minor"], row["fx_rate"], row["fx_source"], row["category"]) == (1_500, None, None, "services")


async def test_la_tarjeta_no_pasa_sin_saldo_y_la_misma_compra_no_se_repite(settings, clock, prices):
    c = make(settings, clock, prices)
    space = await new_space(c)
    with pytest.raises(CardDeclined):
        await pay(c, space, *UBER, rid="1")
    await fund(c, space, 1_000)
    await pay(c, space, *UBER, rid="1")
    await pay(c, space, *UBER, rid="1")                                          # mismo identificador: una sola compra
    assert len(c.ledger.expenses.unlabeled(space)) == 1


@pytest.mark.parametrize("llm,expected", [
    (fk.FakeLLM(category="leisure"), ("leisure", "llm", False)),
    (fk.FakeLLM(category="other"), ("other", "rules", True)),
    (fk.FakeLLM(ok=False), ("other", "rules", True)),
])
async def test_el_modelo_solo_categoriza_lo_que_las_reglas_no_reconocen(settings, clock, prices, llm, expected):
    c = make(settings, clock, prices, llm=llm)
    space = await new_space(c)
    await fund(c, space)
    await pay(c, space, *UBER, rid="1")
    await pay(c, space, *DELTA, rid="2")
    await c.expenses.ingest(space)
    by_merchant = {r["counterparty"]: r for r in c.ledger.expenses.month(space, "2026-11", "America/Lima")}
    assert by_merchant["Taxi"]["categorized_by"] == "rules"                       # reconocido: no se llama al modelo
    row = by_merchant[DELTA[0]]
    assert (row["category"], row["categorized_by"], is_doubtful(row["category"], row["categorized_by"])) == expected
    assert [c_["purpose"] for c_ in llm.calls] == ["categorize_expense"]


# ------------------------------------------------------------------------------------------ Telegram
@pytest.fixture
async def world(settings, clock, prices):
    c, tg, verifier, llm = make_tg(settings, clock, prices)
    space = await new_space(c)
    await link_chat(c, space, LUCIA_CHAT)
    await fund(c, space)
    tg.sent.clear()
    return c, tg, llm, space


def _label(c, movement_id):
    return c.ledger.expenses.get(movement_id)


async def test_aviso_de_un_pago_con_boton_para_cambiar_la_categoria(world):
    c, tg, llm, space = world
    await pay(c, space, *UBER, rid="1")
    [mid] = await c.expenses.ingest(space)
    [notice] = tg.sent
    assert notice["text"] == ("Pagaste S/ 25,00 (USD 6,67) en Taxi: lo dejé en Transporte. "
                              "Si quieres, respóndeme este mensaje con un detalle.")
    assert notice["buttons"] == [("Cambiar categoría", f"ec:{mid}:menu")]
    assert llm.calls == []                                                       # reconocido por reglas: sin modelo
    kinds = c.ledger._all("SELECT kind, subject_id FROM notifications WHERE kind LIKE 'expense%'")
    assert [(k["kind"], k["subject_id"]) for k in kinds] == [("expense_notice", mid)]

    await press(c, LUCIA_CHAT, f"ec:{mid}:menu", message_id=notice["message_id"])
    [menu] = tg.edits
    assert menu["message_id"] == notice["message_id"] and len(menu["buttons"]) == 9
    assert menu["buttons"][0] == ("Comida", f"ec:{mid}:food")

    await press(c, LUCIA_CHAT, f"ec:{mid}:food", message_id=notice["message_id"], cb_id="cb2")
    assert tg.edits[-1]["text"].startswith("Listo: S/ 25,00 en Taxi quedó en Comida.")
    assert "buttons" not in tg.edits[-1]
    row = _label(c, mid)
    assert (row["category"], row["categorized_by"], row["revision"]) == ("food", "user", 2)
    assert tg.answers[-1]["text"] == "Listo."


async def test_un_pago_dudoso_pregunta_la_categoria(world):
    c, tg, llm, space = world
    await pay(c, space, *DELTA, rid="1")
    [mid] = await c.expenses.ingest(space)
    [question] = tg.sent
    assert question["text"] == ("Pagaste S/ 60,00 (USD 16,00) en Inversiones Delta S.A.C. y no sé en qué categoría "
                                "dejarlo. ¿En cuál va?")
    assert [b[0] for b in question["buttons"]][:3] == ["Comida", "Transporte", "Hogar"] and len(question["buttons"]) == 9
    await press(c, LUCIA_CHAT, f"ec:{mid}:leisure", message_id=question["message_id"])
    row = _label(c, mid)
    assert (row["category"], row["categorized_by"]) == ("leisure", "user") and not is_doubtful(
        row["category"], row["categorized_by"])


async def test_varias_compras_seguras_van_en_un_solo_aviso_y_solo_lo_dudoso_pregunta(world):
    c, tg, _, space = world
    for rid, (merchant, amount) in enumerate((UBER, PLAZA, DELTA), start=1):
        await pay(c, space, merchant, amount, rid=str(rid))
    await c.expenses.ingest(space)
    batch, question = tg.sent
    assert batch["text"] == ("Pagaste con belo:\n• S/ 25,00 en Taxi → Transporte\n• S/ 140,00 en Supermercado → Comida\n"
                             "Si alguna no va en esa categoría, cámbiala en tu panel.")
    assert batch["buttons"] is None and "Inversiones Delta" in question["text"] and question["buttons"]
    await send(c, LUCIA_CHAT, "era del trabajo", reply_to=batch["message_id"])
    assert tg.last_to(LUCIA_CHAT)["text"] == "Ese aviso junta varias compras: déjale el detalle desde tu panel."


async def test_responder_el_aviso_deja_el_detalle_sin_pasar_por_el_modelo(world):
    c, tg, llm, space = world
    await pay(c, space, *UBER, rid="1")
    [mid] = await c.expenses.ingest(space)
    await send(c, LUCIA_CHAT, "taxi al aeropuerto", reply_to=tg.sent[0]["message_id"])
    assert tg.last_to(LUCIA_CHAT)["text"] == ("Listo, dejé el detalle «taxi al aeropuerto» en tu pago de S/ 25,00 "
                                              "en Taxi.")
    assert _label(c, mid)["note"] == "taxi al aeropuerto" and _label(c, mid)["category"] == "transport"
    assert llm.calls == []


async def test_los_botones_de_otro_chat_no_cambian_nada(world):
    c, tg, _, space = world
    await pay(c, space, *UBER, rid="1")
    [mid] = await c.expenses.ingest(space)
    await press(c, STRANGER, f"ec:{mid}:food")
    assert tg.answers[-1]["text"] == "No puedo hacer eso desde este chat."
    await press(c, LUCIA_CHAT, f"ec:{mid}:food", user_id=STRANGER)             # el chat es el de ella, la persona no
    assert tg.answers[-1]["text"] == "No puedo hacer eso desde este chat."
    await press(c, LUCIA_CHAT, "ec:" + "0" * 32 + ":food")                     # un gasto que no existe
    assert tg.answers[-1]["text"] == "No puedo hacer eso desde este chat."
    assert _label(c, mid)["category"] == "transport" and _label(c, mid)["revision"] == 1


async def test_contar_un_gasto_a_mano_no_crea_nada(settings, clock, prices):
    llm = fk.FakeLLM(intent={"intent": "expense", "expense": {"amount": 25, "currency": "PEN", "category": "transport",
                                                              "note": "taxi"}})
    c, tg, _, llm = make_tg(settings, clock, prices, llm=llm)
    space = await new_space(c)
    await link_chat(c, space, LUCIA_CHAT)
    movements = c.ledger._one("SELECT COUNT(*) AS n FROM observed_movements")["n"]
    await send(c, LUCIA_CHAT, "gasté 25 soles en taxi")
    assert tg.last_to(LUCIA_CHAT)["text"] == ("Solo registro lo que pagas con belo: no anoto gastos a mano. Cuando "
                                              "pagues con tu tarjeta, te aviso aquí y lo categorizo solo.")
    assert c.ledger._one("SELECT COUNT(*) AS n FROM expense_labels")["n"] == 0
    assert c.ledger._one("SELECT COUNT(*) AS n FROM observed_movements")["n"] == movements
    assert llm.draft_calls == [] and c.ledger._all("SELECT * FROM mandate_drafts") == []


async def test_un_gasto_contado_se_asocia_al_pago_que_ya_esta_en_la_cuenta(settings, clock, prices):
    llm = fk.FakeLLM(intent={"intent": "expense", "expense": {"amount": 25, "currency": "PEN", "category": "transport",
                                                              "note": "al aeropuerto"}})
    c, tg, _, llm = make_tg(settings, clock, prices, llm=llm)
    space = await new_space(c)
    await link_chat(c, space, LUCIA_CHAT)
    await fund(c, space)
    await pay(c, space, *UBER, rid="1")
    [mid] = await c.expenses.ingest(space)
    await send(c, LUCIA_CHAT, "gasté 25 soles en un uber al aeropuerto")
    assert tg.last_to(LUCIA_CHAT)["text"] == ("Listo, dejé el detalle «al aeropuerto» en tu pago de S/ 25,00 en Taxi.")
    assert _label(c, mid)["note"] == "al aeropuerto"
    assert c.ledger._one("SELECT COUNT(*) AS n FROM expense_labels WHERE movement_id=?", mid)["n"] == 2


async def test_sin_modelo_el_gasto_contado_tambien_se_asocia_por_reglas(settings, clock, prices):
    c, tg, _, llm = make_tg(settings, clock, prices, llm=fk.FakeLLM(ok=False))
    space = await new_space(c)
    await link_chat(c, space, LUCIA_CHAT)
    await fund(c, space)
    await pay(c, space, *UBER, rid="1")
    await c.expenses.ingest(space)
    await send(c, LUCIA_CHAT, "gasté 25 soles")
    assert tg.last_to(LUCIA_CHAT)["text"] == ("Ese pago ya está registrado: S/ 25,00 en Taxi, en Transporte. "
                                              "Para dejarle un detalle, respóndeme su aviso.")
    await send(c, LUCIA_CHAT, "gasté 31 soles")
    assert tg.last_to(LUCIA_CHAT)["text"].startswith("Solo registro lo que pagas con belo")


async def test_el_plan_y_lo_demas_siguen_su_camino(settings, clock, prices):
    c, tg, _, llm = make_tg(settings, clock, prices, llm=fk.FakeLLM(intent={"intent": "other"}))
    space = await new_space(c)
    await link_chat(c, space, LUCIA_CHAT)
    await send(c, LUCIA_CHAT, "hola, ¿cómo estás?")
    assert tg.last_to(LUCIA_CHAT)["text"] == "No te entendí. Escribe /ayuda para ver lo que puedo hacer."
    assert llm.draft_calls == []
    llm.intent = {"intent": "plan"}
    await send(c, LUCIA_CHAT, "quiero pagar el alquiler de 1800 soles cada mes")
    assert len(llm.draft_calls) == 1 and c.ledger._all("SELECT * FROM mandate_drafts")


async def test_el_gasto_nunca_toca_el_dinero(world):
    """Registrar y categorizar un gasto no escribe intenciones, ejecuciones ni mueve el saldo del simulador."""
    c, tg, _, space = world
    await pay(c, space, *UBER, rid="1")
    balance = [(b.pocket, b.currency, b.amount_minor) for b in await c.reader.get_balances(space)]
    before = {t: c.ledger._one(f"SELECT COUNT(*) AS n FROM {t}")["n"]
              for t in ("intents", "execution_starts", "execution_results", "approval_requests")}
    [mid] = await c.expenses.ingest(space)
    await press(c, LUCIA_CHAT, f"ec:{mid}:food")
    await send(c, LUCIA_CHAT, "algo", reply_to=tg.sent[0]["message_id"])
    after = {t: c.ledger._one(f"SELECT COUNT(*) AS n FROM {t}")["n"] for t in before}
    assert after == before == {t: 0 for t in before}
    assert [(b.pocket, b.currency, b.amount_minor) for b in await c.reader.get_balances(space)] == balance
