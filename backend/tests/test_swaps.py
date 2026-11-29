"""Órdenes de cambio de moneda por belo (USDT ↔ soles), de punta a punta contra un belo falso con el esquema real.

Mismo camino que las transferencias: la orden pasa por el guardián, belo cotiza, la persona da su OK en Elo, Elo confirma UNA vez y
el titular aprueba en su app. Se vigila lo propio del cambio: un solo par (USDT/PERt) en sus dos direcciones, el precio
contra el bid/ask público de belo, el tope compartido con las transferencias (1 USDT por operación y por día), que lo
desconocido cuente como gastado y que el corte, la bolsa y los movimientos a alcancías nunca lleguen a un swap.
"""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

import pytest

from apoyo.api.presenter import Presenter
from apoyo.domain import WalletCapabilities as W
from apoyo.domain import can_execute_bag, can_offer_vault_move
from apoyo.domain.orders import SwapRequest, looks_like_order, parse_swap_order

from .test_transferencias import SCOPE, World, real_world

SWAP_SCOPE = "account:read transactions:read swaps:execute"
BOTH_SCOPE = SWAP_SCOPE + " transfers:read transfers:initiate"
BAND = (Decimal("3.40"), Decimal("3.50"))


@pytest.fixture
async def w(settings, clock, prices, tmp_path) -> World:
    prices.bands["USDT/PERt"] = BAND
    return await real_world(settings, clock, prices, tmp_path, enabled=False, swap=True, scope=SWAP_SCOPE)


@pytest.fixture
async def both(settings, clock, prices, tmp_path) -> World:
    prices.bands["USDT/PERt"] = BAND
    return await real_world(settings, clock, prices, tmp_path, enabled=True, swap=True, scope=BOTH_SCOPE)


async def swap(w: World, text: str = "Pasa 1 USDT a soles"):
    return await w.c.orders.handle(w.sid, text)


# ------------------------------------------------------------------ la frase: se lee con código, sin modelo
@pytest.mark.parametrize("text,expected", [
    ("Pasa 1 USDT a soles", SwapRequest(Decimal("1"), "USDT")),
    ("cambia 2.5 dólares a soles", SwapRequest(Decimal("2.5"), "USDT")),
    ("Convierte 10 soles a USDT", SwapRequest(Decimal("10"), "PERt")),
    ("pásame 1,50 usdt a pen", SwapRequest(Decimal("1.50"), "USDT")),
    ("Elo, cambia un dólar a soles por favor", SwapRequest(Decimal("1"), "USDT")),
    ("convierte 3 dólares digitales a soles", SwapRequest(Decimal("3"), "USDT")),
    ("cámbiame 4 soles a dólares", SwapRequest(Decimal("4"), "PERt"))])
def test_se_lee_el_cambio_en_las_dos_direcciones(text, expected):
    assert parse_swap_order(text) == expected and looks_like_order(text)


@pytest.mark.parametrize("text", [
    "Pasa 1 USDT a euros", "Pasa 1 USDT a pesos", "Pasa 1 BTC a soles", "Pasa 1 USDT a USDT", "Pasa 1 sol a soles",
    "pasa 0.001 usdt a soles", "pasa 0,001 usdt a soles", "pasa 0 usdt a soles", "pasa usdt a soles", "Paga 50 dólares a Graciela",
    "pasa 1 USDT a soles y 5 a Graciela", "pasa 1 USDT a soles; paga 50 a Graciela",
    "pasa -1 usdt a soles", "cambia mil usdt a soles", "pasa 1e3 usdt a soles"])
def test_lo_que_no_es_un_cambio_usdt_soles_no_se_lee_como_cambio(text):
    assert parse_swap_order(text) is None


# ------------------------------------------------------------------ capacidad: apagado por defecto y por permiso
async def test_con_su_bandera_el_vinculo_y_swaps_execute_belo_real_declara_swap_y_no_transfer(w):
    caps = w.c.capabilities(w.sid)
    assert W.SWAP in caps and W.TRANSFER not in caps
    assert w.c.transfers.can_swap(w.sid) and not w.c.transfers.can_transfer(w.sid)
    assert not can_execute_bag(caps) and not can_offer_vault_move(caps)         # ni la bolsa ni las alcancías ven un swap


async def test_apagado_por_defecto_no_hay_capacidad_ni_llamadas(settings, clock, prices, tmp_path):
    w2 = await real_world(settings, clock, prices, tmp_path, enabled=False, swap=False)
    assert W.SWAP not in w2.c.capabilities(w2.sid) and w2.c.transfers is None
    out = await swap(w2)
    assert out.kind == "asked" and "Todavía no cambio monedas por ti" in out.text and w2.belo.calls == []


@pytest.mark.parametrize("scope", ["account:read transfers:read transfers:initiate", "account:read", None])
async def test_sin_swaps_execute_no_se_declara_swap(settings, clock, prices, tmp_path, scope):
    prices.bands["USDT/PERt"] = BAND
    w2 = await real_world(settings, clock, prices, tmp_path, enabled=False, swap=True, scope=scope)
    assert W.SWAP not in w2.c.capabilities(w2.sid)
    out = await swap(w2)
    assert out.kind == "asked" and w2.belo.calls == []


async def test_un_vinculo_vencido_apaga_el_cambio(w, clock):
    clock.now += timedelta(hours=2)
    assert W.SWAP not in w.c.capabilities(w.sid)


async def test_la_demo_no_cambia_monedas(w):
    from .helpers import new_space

    demo = await new_space(w.c)
    out = await w.c.orders.handle(demo, "Pasa 1 USDT a soles")
    assert out.kind == "asked" and w.belo.calls == []


# ------------------------------------------------------------------ el camino feliz: USDT -> soles
async def test_cotiza_se_aprueba_en_elo_confirma_una_vez_y_belo_cierra(w):
    out = await swap(w)
    assert out.kind == "approval", out.text
    assert "belo cotiza: cambias 1.00 USDT por 3.45 PERt" in out.text and "entre 3.4000 y 3.5000" in out.text
    assert "Armé el cambio de 1.00 USDT por 3.45 PERt que pediste" in out.text and "no en Elo" in out.text
    assert w.belo.args_of("belo_preview_swap") == [
        {"pairCode": "USDT/PERt", "type": "SELL", "quoteCurrency": "USDT", "quoteAmount": "1.00"}]
    assert w.belo.count("belo_confirm_swap") == 0 and w.rows("execution_starts") == []

    intent = w.c.ledger.intent(out.intent_id)
    assert intent["kind"] == "own_payment" and intent["amount_minor"] == 100       # no es un ahorro del corte
    assert w.c.ledger.destination(intent["destination_id"])["kind"] == "own_goal"
    assert w.c.ledger.is_order_intent(intent)

    await w.approve(out)
    tx = next(iter(w.belo.txs))
    assert w.belo.args_of("belo_confirm_swap") == [{"transactionId": tx}]            # sin waitForApproval
    assert w.belo.count("belo_confirm_transfer") == 0 and w.intent(out) == "unknown"
    assert w.rows("execution_starts")[0]["provider"] == "mcp"
    text = (await Presenter(w.c).intents_json([out.intent_id], w.sid))[0]["explanation"]["text"]
    assert "Aprueba en tu app de belo" in text and "lo cuento como gastado" in text

    w.belo.approve(tx)
    w.belo.settle(tx)
    await w.c.transfers.poll_open()
    assert w.intent(out) == "executed"
    last = w.rows("execution_results")[-1]
    assert (last["outcome"], last["received_minor"], last["received_currency"]) == ("succeeded", 345, "PERt")
    text = (await Presenter(w.c).intents_json([out.intent_id], w.sid))[0]["explanation"]["text"]
    assert "Cambié 1.00 USDT por 3.45 PERt, como pediste y aprobaste tú." in text
    assert w.belo.count("belo_confirm_swap") == 1


async def test_la_vuelta_soles_a_usdt(w):
    out = await swap(w, "Convierte 3.45 soles a USDT")
    assert out.kind == "approval", out.text
    assert w.belo.args_of("belo_preview_swap") == [
        {"pairCode": "USDT/PERt", "type": "BUY", "quoteCurrency": "PERt", "quoteAmount": "3.45"}]
    assert "cambias 3.45 PERt por 1.00 USDT" in out.text
    assert w.c.ledger.intent(out.intent_id)["amount_minor"] == 100               # cuenta en USDT contra el tope
    await w.approve(out)
    tx = next(iter(w.belo.txs))
    w.belo.approve(tx)
    w.belo.settle(tx)
    await w.c.transfers.poll_open()
    last = w.rows("execution_results")[-1]
    assert (last["outcome"], last["received_minor"], last["received_currency"]) == ("succeeded", 100, "USDT")


@pytest.mark.parametrize("shape", ["from_to", "legs", "flat"])
async def test_las_tres_formas_de_mostrar_las_patas_se_leen(settings, clock, prices, tmp_path, shape):
    prices.bands["USDT/PERt"] = BAND
    w2 = await real_world(settings, clock, prices, tmp_path, enabled=False, swap=True, scope=SWAP_SCOPE)
    w2.belo.swap_shape = shape
    assert (await swap(w2)).kind == "approval"


# ------------------------------------------------------------------ el precio contra el bid/ask público
@pytest.mark.parametrize("rate,ok", [("3.45", True), ("3.40", True), ("3.50", True), ("3.34", True),   # dentro del 2 % de la banda
                                     ("3.57", True), ("3.58", False), ("3.33", False), ("4.20", False), ("2.00", False)])
async def test_el_precio_debe_caer_en_la_banda_publica_con_su_holgura(w, rate, ok):
    w.belo.swap_rate = Decimal(rate)
    out = await swap(w)
    assert (out.kind == "approval") is ok, out.text
    if not ok:
        assert out.kind == "unavailable" and w.rows("approval_requests") == [] and w.events() == []


async def test_sin_banda_publica_no_hay_con_que_comparar_y_no_se_ofrece(w, prices):
    prices.bands.clear()
    out = await swap(w)
    assert out.kind == "unavailable" and "precio público" in out.text and w.belo.calls == []


async def test_un_par_publico_con_otro_nombre_tambien_sirve(w, prices):
    prices.bands.clear()
    prices.bands["USDT/PEN"] = BAND
    assert (await swap(w)).kind == "approval"


# ------------------------------------------------------------------ respuestas con forma inesperada: fallan cerrado
@pytest.mark.parametrize("setup", [
    lambda b: setattr(b, "swap_shape", "none"),                                       # sin las patas
    lambda b: setattr(b, "swap_price_override", "9.99"),                              # un precio que no es el de las patas
    lambda b: setattr(b, "swap_price_override", "mucho"),
    lambda b: setattr(b, "swap_legs_override", {"usdt": Decimal("1.01"), "pen": Decimal("3.4845")}),   # otro monto
    lambda b: b.fail.__setitem__("belo_preview_swap", "garbage"),
    lambda b: b.fail.__setitem__("belo_preview_swap", "error"),
    lambda b: b.fail.__setitem__("belo_preview_swap", "raise"),
])
async def test_una_cotizacion_rara_no_se_ofrece_ni_crea_nada(w, setup):
    setup(w.belo)
    out = await swap(w)
    assert out.kind == "unavailable" and "No moví nada" in out.text
    assert w.rows("approval_requests") == [] and w.events() == [] and w.belo.count("belo_confirm_swap") == 0


async def test_si_el_esquema_del_swap_cambio_no_se_cotiza(w):
    w.belo.schemas["belo_preview_swap"] = {"type": "object", "properties": {}}
    out = await swap(w)
    assert out.kind == "unavailable" and w.belo.calls == []


async def test_una_cotizacion_que_vence_antes_de_poder_aprobarse_no_se_ofrece(settings, clock, prices, tmp_path):
    prices.bands["USDT/PERt"] = BAND
    w2 = await real_world(settings, clock, prices, tmp_path, enabled=False, swap=True, scope=SWAP_SCOPE,
                          ttl=timedelta(seconds=20))
    assert (await swap(w2)).kind == "unavailable"


# ------------------------------------------------------------------ tope duro, compartido con las transferencias
async def test_mas_de_1_usdt_por_operacion_se_frena_sin_cotizar(w):
    out = await swap(w, "Pasa 2 USDT a soles")
    assert out.kind == "blocked" and "máximo 1.00 USDT por operación" in out.text and w.belo.calls == []


async def test_un_monto_en_soles_que_vale_mas_de_1_usdt_se_frena_tras_cotizar_y_no_crea_nada(w):
    out = await swap(w, "Pasa 10 soles a USDT")                                      # 10 / 3.45 = 2.90 USDT
    assert out.kind == "blocked" and "máximo 1.00 USDT por operación" in out.text
    assert w.rows("approval_requests") == [] and w.belo.count("belo_confirm_swap") == 0 and w.events() == []


async def test_el_tope_del_dia_suma_los_cambios_confirmados(w):
    first = await swap(w, "Pasa 0.60 USDT a soles")
    assert first.kind == "approval", first.text
    await w.approve(first)
    second = await swap(w, "Pasa 0.60 USDT a soles")
    assert second.kind == "blocked" and "al día" in second.text


async def test_una_transferencia_no_bloquea_el_cambio_a_soles(both):
    t = await both.order("Paga 0.60 dólares a Arjun", amount="0.6")
    assert t.kind == "approval", t.text
    await both.approve(t)                                                           # 0.60 USDT ya salieron por transferencia
    s = await swap(both, "Pasa 0.60 USDT a soles")
    assert s.kind == "approval", s.text
    assert both.belo.count("belo_preview_swap") == 1


async def test_el_cambio_sigue_con_su_tope_aunque_la_transferencia_no_tenga(settings, clock, prices, tmp_path):
    prices.bands["USDT/PERt"] = BAND
    w2 = await real_world(settings, clock, prices, tmp_path, enabled=True, swap=True, scope=BOTH_SCOPE, cap=None)
    t = await w2.order("Paga 5 dólares a Arjun", amount=5)                         # sin tope: pasa
    assert t.kind == "approval", t.text
    s = await swap(w2, "Pasa 2 USDT a soles")                                       # el cambio conserva su tope de 1 USDT
    assert s.kind == "blocked" and "máximo 1.00 USDT" in s.text


async def test_un_cambio_no_gasta_el_tope_de_las_transferencias(both):
    s = await swap(both, "Pasa 0.60 USDT a soles")
    assert s.kind == "approval", s.text
    await both.approve(s)
    t = await both.order("Paga 0.60 dólares a Arjun", amount="0.6")
    assert t.kind == "approval", t.text


async def test_el_tope_del_dia_de_los_cambios_cuenta_solo_cambios(both):
    a = await swap(both, "Pasa 0.60 USDT a soles")
    b = await swap(both, "Pasa 0.70 USDT a soles")
    assert a.kind == b.kind == "approval"
    await both.approve(a)
    await both.approve(b)
    assert both.intent(b) == "failed" and both.rows("execution_results")[-1]["error_code"] == "DAILY_CAP"
    assert both.belo.count("belo_confirm_swap") == 1


# ------------------------------------------------------------------ nunca reenviar; lo desconocido cuenta como gastado
async def test_un_confirm_de_swap_se_envia_una_sola_vez(w):
    out = await swap(w)
    await w.approve(out)
    key = w.c.ledger.intent(out.intent_id)["idempotency_key"]
    for _ in range(3):
        receipt = await w.c.transfers.execute(w.sid, key)
        assert (receipt.outcome, receipt.error_code) == ("unknown", "CONFIRM_ALREADY_STARTED")
    assert w.belo.count("belo_confirm_swap") == 1


async def test_si_el_confirm_se_cae_el_cambio_queda_desconocido_y_cuenta_como_gastado(w):
    out = await swap(w)
    w.belo.fail["belo_confirm_swap"] = "raise"
    await w.approve(out)
    assert w.intent(out) == "unknown" and w.c.transfers._store.spent_minor(w.sid, w.clock()) == 100
    again = await swap(w)
    assert again.kind == "blocked" and "al día" in again.text
    w.belo.fail.clear()
    await w.c.transfers.poll_open()
    assert w.belo.count("belo_confirm_swap") == 1 and w.intent(out) == "unknown"


async def test_si_el_titular_rechaza_en_belo_no_se_hizo_y_el_tope_se_libera(w):
    out = await swap(w)
    await w.approve(out)
    w.belo.reject(next(iter(w.belo.txs)))
    await w.c.transfers.poll_open()
    assert w.intent(out) == "failed" and w.rows("execution_results")[-1]["error_code"] == "APPROVAL_REJECTED"
    text = (await Presenter(w.c).intents_json([out.intent_id], w.sid))[0]["explanation"]["text"]
    assert "No se hizo el cambio de 1.00 USDT por 3.45 PERt" in text and "rechazaste la aprobación en belo" in text
    assert (await swap(w)).kind == "approval"


async def test_una_cotizacion_vencida_no_se_confirma(w, clock):
    out = await swap(w)
    clock.now += timedelta(minutes=3)
    await w.approve(out)
    assert w.belo.count("belo_confirm_swap") == 0 and w.rows("execution_results")[-1]["error_code"] == "PREVIEW_EXPIRED"
    assert (await swap(w)).kind == "approval" and w.belo.count("belo_preview_swap") == 2


async def test_fuera_de_la_cuenta_propia_el_enlace_solo_vale_si_es_de_belo(settings, clock, prices, tmp_path):
    prices.bands["USDT/PERt"] = BAND
    w2 = await real_world(settings, clock, prices, tmp_path, enabled=False, swap=True, scope=SWAP_SCOPE, own_account=False)
    out = await swap(w2)
    await w2.approve(out)
    text = (await Presenter(w2.c).intents_json([out.intent_id], w2.sid))[0]["explanation"]["text"]
    assert "https://app.belo.app/review/abc123" in text
    w2.belo.review_url = "https://evil.com" + chr(92) + ".belo.app/x"
    out = await swap(w2, "Pasa 0.50 USDT a soles")
    assert out.kind == "blocked"                                                      # el tope del día ya está gastado


async def test_un_enlace_malicioso_nunca_llega_a_la_persona(settings, clock, prices, tmp_path):
    prices.bands["USDT/PERt"] = BAND
    w2 = await real_world(settings, clock, prices, tmp_path, enabled=False, swap=True, scope=SWAP_SCOPE, own_account=False)
    w2.belo.review_url = "https://evil.com;.belo.app/x"
    out = await swap(w2)
    await w2.approve(out)
    text = (await Presenter(w2.c).intents_json([out.intent_id], w2.sid))[0]["explanation"]["text"]
    assert "evil" not in text and w2.rows("execution_results")[-1]["error_code"] == "UNRECOGNIZED_STATUS"


# ------------------------------------------------------------------ frenos
async def test_con_el_kill_switch_no_se_cotiza_y_se_vuelve_a_mirar_antes_de_confirmar(w, settings):
    out = await swap(w)
    open(settings.kill_switch_file, "w").write("1")
    key = w.c.ledger.intent(out.intent_id)["idempotency_key"]
    receipt = await w.c.transfers.execute(w.sid, key)
    assert (receipt.outcome, receipt.error_code) == ("failed", "KILL_SWITCH") and w.belo.count("belo_confirm_swap") == 0
    blocked = await swap(w, "Pasa 0.50 USDT a soles")
    assert blocked.kind == "blocked" and "detenido" in blocked.text and w.belo.count("belo_preview_swap") == 1


async def test_rechazar_la_orden_no_confirma_nada(w):
    from apoyo.domain.ports import WebActor

    from .telegram_helpers import session_for

    out = await swap(w)
    await w.c.guardian.decide_approval(w.sid, WebActor(session_for(w.c, w.sid)), out.approval_id, "reject")
    assert w.belo.count("belo_confirm_swap") == 0 and w.intent(out) == "rejected"
    text = (await Presenter(w.c).intents_json([out.intent_id], w.sid))[0]["explanation"]["text"]
    assert "No hice el cambio de 1.00 USDT por 3.45 PERt: elegiste «No enviar»" in text


async def test_la_orden_duplicada_no_se_arma_dos_veces(w):
    a = await swap(w)
    b = await swap(w)
    assert b.kind == "asked" and b.approval_id == a.approval_id and "ese cambio" in b.text


# ------------------------------------------------------------------ el corte, la bolsa y las alcancías nunca llegan a un swap
async def test_el_corte_automatico_no_hace_swaps_aunque_exista_la_capacidad(w, clock):
    assert W.SWAP in w.c.capabilities(w.sid)
    await w.c.pipeline.run_cut(w.sid, clock.now, "schedule")
    assert w.rows("execution_starts") == [] and w.belo.calls == []


async def test_un_ahorro_del_corte_no_pasa_por_un_swap_en_un_espacio_real(w):
    from apoyo.belo import Payment

    op = w.c.guardian.executor.operator
    r = await op.convert_to_goal(w.sid, payment=Payment(100, "USD", 100, "USD", None, 50), to_asset="USDT",
                                 idempotency_key="k")
    assert (r.outcome, r.error_code) == ("failed", "NO_RAIL") and w.belo.calls == []


async def test_un_cambio_hecho_no_es_una_fuente_de_ahorro_para_las_alcancias(w):
    from apoyo.vault_moves.ports import LedgerSources

    out = await swap(w)
    await w.approve(out)
    w.belo.approve(next(iter(w.belo.txs)))
    w.belo.settle(next(iter(w.belo.txs)))
    await w.c.transfers.poll_open()
    assert LedgerSources(w.c.ledger, w.clock).eligible(w.sid) == []


# ------------------------------------------------------------------ el registro y el token
async def test_el_token_no_aparece_ni_en_los_archivos_ni_en_los_logs_del_cambio(w, tmp_path, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    w.belo.fail["belo_preview_swap"] = "raise"
    await swap(w)
    w.belo.fail.clear()
    out = await swap(w)
    await w.approve(out)
    await w.c.transfers.poll_open()
    assert set(w.belo.tokens) == {"tok-escritura-SECRETO"}
    secret = b"tok-escritura-SECRETO"
    files = [p for p in tmp_path.rglob("*") if p.is_file() and ".sqlite" in p.name]
    assert {p.name.split(".sqlite")[0] for p in files} >= {"apoyo", "transfers", "moves", "l"}
    assert all(secret not in p.read_bytes() for p in files)
    assert any(r.name.startswith("apoyo.transfers") for r in caplog.records)
    assert not any(secret.decode() in r.getMessage() for r in caplog.records)


async def test_la_orden_de_transferencia_de_siempre_no_cambia(both):
    out = await both.order("Paga 1 dólar a Arjun")
    assert out.kind == "approval" and "belo cotiza 1.00 USDT a «arjun.designs»" in out.text
    await both.approve(out)
    assert both.belo.count("belo_confirm_transfer") == 1 and both.belo.count("belo_confirm_swap") == 0


# ------------------------------------------------------------------ configuración
def test_la_configuracion_del_swap_exige_espacio_llave_propia_reloj_real_y_el_mismo_espacio():
    from dataclasses import replace

    from apoyo.config import ConfigError, Settings

    base = Settings(app_env="dev", orders_swap_enabled=True)
    with pytest.raises(ConfigError, match="BELO_WRITE_TOKEN_KEY"):
        replace(base).validate_for_startup()
    with pytest.raises(ConfigError, match="BELO_WRITE_TOKEN_KEY"):
        replace(base, orders_swap_space_id="s").validate_for_startup()
    with pytest.raises(ConfigError, match="distinta"):
        replace(base, orders_swap_space_id="s", belo_write_token_key="k", belo_token_key="k").validate_for_startup()
    ok = replace(base, orders_swap_space_id="s", belo_write_token_key="a", belo_token_key="b")
    ok.validate_for_startup()
    with pytest.raises(ConfigError, match="DEMO_CLOCK_START"):
        replace(ok, demo_clock_start="2026-11-28T15:00:00Z").validate_for_startup()
    with pytest.raises(ConfigError, match="mismo espacio"):
        replace(ok, orders_transfer_enabled=True, orders_transfer_space_id="otro").validate_for_startup()
    replace(ok, orders_transfer_enabled=True, orders_transfer_space_id="s").validate_for_startup()
    abierto = replace(ok, orders_swap_space_id="")                       # vacío = cualquier espacio con permiso guardado
    abierto.validate_for_startup()
    replace(abierto, orders_transfer_enabled=True, orders_transfer_space_id="*").validate_for_startup()    # vacío y `*` son lo mismo
    with pytest.raises(ConfigError, match="mismo espacio"):
        replace(abierto, orders_transfer_enabled=True, orders_transfer_space_id="uno").validate_for_startup()
    Settings(app_env="dev").validate_for_startup()                                   # apagado: no pide nada


def test_el_alcance_de_la_ficha_usa_los_hashes_del_catalogo():
    from apoyo.belo_write.transfer import TRANSFER_TOOLS

    from .transfer_fakes import catalog

    tools = {t["name"]: t for t in catalog()["tools"]}
    for role in ("preview_swap", "confirm_swap"):
        name, sha = TRANSFER_TOOLS[role]
        assert tools[name]["schema_sha256"] == sha and tools[name]["kind"] == "write"
    assert SCOPE and json.dumps(SWAP_SCOPE)


# ------------------------------------------------------------------ el bid/ask público de belo
async def test_la_banda_publica_sale_de_la_lista_de_precios_de_belo():
    from datetime import UTC, datetime

    from apoyo.config import Settings
    from apoyo.prices import BeloPublicPriceFeed

    calls = []

    async def get(url, timeout):
        calls.append(url)
        return [{"pairCode": "USDT/ARS", "bid": "1750", "ask": "1760"}, {"pairCode": "USDT/PERt", "bid": "3.40", "ask": "3.50"}]

    feed = BeloPublicPriceFeed(Settings(app_env="dev"), http_get=get)
    now = datetime(2026, 11, 28, 15, 0, tzinfo=UTC)
    assert await feed.pair_band(("USDT/PERt", "USDT/PEN"), now) == (Decimal("3.40"), Decimal("3.50"))
    assert await feed.pair_band(("USDT/PEN",), now) is None
    assert len(calls) == 1                                                            # caché corta: una sola lectura


@pytest.mark.parametrize("data", ["no es lista", [], [{"pairCode": "USDT/PERt", "bid": "x", "ask": "3"}],
                                  [{"pairCode": "USDT/PERt", "bid": "3.6", "ask": "3.4"}],
                                  [{"pairCode": "USDT/PERt", "bid": "0", "ask": "3.4"}],
                                  [{"pairCode": "USDT/PERt", "bid": "3.4"}]])
async def test_una_banda_ilegible_o_absurda_es_none(data):
    from datetime import UTC, datetime

    from apoyo.config import Settings
    from apoyo.prices import BeloPublicPriceFeed

    async def get(url, timeout):
        return data

    feed = BeloPublicPriceFeed(Settings(app_env="dev"), http_get=get)
    assert await feed.pair_band(("USDT/PERt",), datetime(2026, 11, 28, 15, 0, tzinfo=UTC)) is None


async def test_si_belo_no_responde_la_banda_es_none():
    from datetime import UTC, datetime

    from apoyo.config import Settings
    from apoyo.prices import BeloPublicPriceFeed

    async def get(url, timeout):
        raise ConnectionError("caído")

    feed = BeloPublicPriceFeed(Settings(app_env="dev"), http_get=get)
    assert await feed.pair_band(("USDT/PERt",), datetime(2026, 11, 28, 15, 0, tzinfo=UTC)) is None


# ------------------------------------------------------------------ KRATOS B1: sin lectura vinculada no hay escritura que opere
async def test_probe_A_un_cambio_aprobado_tras_desconectar_la_lectura_no_se_confirma(w):
    out = await swap(w)
    assert out.kind == "approval", out.text
    w.c.belo_link.disconnect(w.sid)                                                 # la persona desconecta su belo
    await w.approve(out)
    assert w.belo.count("belo_confirm_swap") == 0 and w.intent(out) == "failed"
    assert w.rows("execution_results")[-1]["error_code"] == "SWAP_OFF"
    assert "confirm_started" not in w.events() and w.c.transfers._store.spent_minor(w.sid, w.clock()) == 0
    assert W.SWAP not in w.c.capabilities(w.sid)


async def test_probe_E_una_orden_con_la_lectura_desconectada_no_revienta_y_no_cotiza(w):
    w.c.belo_link.disconnect(w.sid)
    out = await swap(w)                                                              # antes: 500 por ReauthRequired
    assert out.kind == "asked" and "Todavía no cambio monedas" in out.text
    assert w.belo.calls == [] and w.rows("approval_requests") == [] and w.events() == []


async def test_sin_lectura_vinculada_las_transferencias_tampoco_operan(both):
    both.c.belo_link.disconnect(both.sid)
    assert not both.c.transfers.can_transfer(both.sid) and not both.c.transfers.can_swap(both.sid)
    await both.order("Paga 1 dólar a Arjun")                       # no revienta y no toca belo
    assert both.belo.calls == [] and both.rows("approval_requests") == [] and both.rows("execution_starts") == []


async def test_si_belo_no_deja_leer_para_describir_la_orden_queda_armada_con_un_aviso_sin_tumbarla(w):
    from apoyo.belo.mcp_link import ReauthRequired

    async def boom(space_id, intent_id):
        raise ReauthRequired("sin vínculo")

    w.c.orders._explain = boom
    out = await swap(w)
    assert out.kind == "approval" and "no pude leer tu belo ahora para describirla" in out.text
    assert out.text.count("belo cotiza") == 1 and out.approval_id is not None


# ------------------------------------------------------------------ KRATOS M1: la dirección del cambio se verifica
async def test_si_belo_etiqueta_las_patas_al_reves_la_cotizacion_no_se_ofrece(w):
    w.belo.swap_reverse_labels = True
    out = await swap(w)
    assert out.kind == "unavailable" and w.rows("approval_requests") == [] and w.events() == []


@pytest.mark.parametrize("shape", ["from_to", "legs"])
@pytest.mark.parametrize("text", ["Pasa 1 USDT a soles", "Convierte 3.45 soles a USDT"])
async def test_con_los_roles_en_el_sentido_pedido_la_cotizacion_sirve_en_las_dos_direcciones(w, shape, text):
    w.belo.swap_shape = shape
    assert (await swap(w, text)).kind == "approval"


@pytest.mark.parametrize("shape", ["from_to", "legs"])
async def test_la_vuelta_con_las_patas_al_reves_tampoco(w, shape):
    w.belo.swap_shape, w.belo.swap_reverse_labels = shape, True
    assert (await swap(w, "Convierte 3.45 soles a USDT")).kind == "unavailable"


# ------------------------------------------------------------------ KRATOS M3 y residuales: textos y lectura de la frase
async def test_el_tope_del_dia_del_cambio_se_explica(both):
    first = await swap(both, "Pasa 0.60 USDT a soles")
    await both.approve(first)
    second = await swap(both, "Pasa 0.60 USDT a soles")
    assert second.kind == "blocked" and "El tope es de 1.00 USDT al día" in second.text
