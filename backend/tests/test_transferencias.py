"""Órdenes con transferencia real por belo, de punta a punta contra un belo falso con el esquema real.

El camino: la orden pasa por el guardián, belo cotiza, la persona da su OK en Elo, Elo confirma UNA vez en belo, el titular
aprueba en su app (Elo no maneja códigos) y Elo lee el cierre. Se vigila lo que no puede fallar: tope duro de 1 USDT por
operación y por día, solo belo→belo a un destino registrado y verificado, nunca reenviar un confirm, lo desconocido cuenta
como gastado, kill switch, apagado por defecto y que el corte automático siga solo proponiendo.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta

import pytest

from apoyo.api.presenter import Presenter
from apoyo.belo_write.cipher import WriteTokenCipher
from apoyo.domain import WalletCapabilities as W
from apoyo.domain.ports import WebActor
from apoyo.transfers import SWAP_CAP_MINOR, TransferService
from apoyo.vault_moves.link import import_write_link

from .helpers import make, new_space
from .test_belo_real import KEY, FakeMcp, link
from .telegram_helpers import session_for
from .test_ordenes import OrderLLM
from .transfer_fakes import FakeBelo
from .vault_helpers import WRITE_KEY

SCOPE = "account:read transactions:read transfers:initiate transfers:read"


class World:
    def __init__(self, c, belo: FakeBelo, llm: OrderLLM, sid: str, clock) -> None:
        self.c, self.belo, self.llm, self.sid, self.clock = c, belo, llm, sid, clock

    async def order(self, text: str, *, destination: str = "Arjun", amount=1):
        self.llm.order = {"is_order": True, "destination": destination, "amount": amount}
        return await self.c.orders.handle(self.sid, text)

    async def approve(self, out):
        return await self.c.guardian.decide_approval(self.sid, WebActor(session_for(self.c, self.sid)), out.approval_id, "approve")

    def intent(self, out) -> str:
        return self.c.ledger.status_of(out.intent_id, self.c.clock())

    def rows(self, table: str) -> list:
        return self.c.ledger.conn.execute(f"SELECT * FROM {table}").fetchall()

    def events(self, kind: str | None = None) -> list[str]:
        store = self.c.transfers._store
        rows = store.conn.execute("SELECT kind FROM transfer_events ORDER BY seq").fetchall()
        return [r["kind"] for r in rows if kind is None or r["kind"] == kind]


def build(settings, clock, prices, tmp_path, *, enabled=True, swap=False, scope=SCOPE, own_account=True, space="aun-no",
          cap: int | None = 100, tg=None, **belo_kw):
    belo = FakeBelo(clock, own_account=own_account, **belo_kw)
    llm = OrderLLM()
    s = replace(settings, belo_token_key=KEY, belo_link_db_path=str(tmp_path / "l.sqlite"),
                belo_write_token_key=WRITE_KEY, belo_moves_db_path=str(tmp_path / "moves.sqlite"),
                belo_write_allowed_emails=("*",),
                orders_transfer_enabled=enabled, orders_transfer_space_id=space, orders_transfer_cap_minor=cap,
                orders_swap_enabled=swap, orders_swap_space_id=space if swap else "",
                orders_transfer_db_path=str(tmp_path / "transfers.sqlite"))
    extra = {}
    if tg is not None:
        s = replace(s, telegram_mode="polling", telegram_bot_token="123456:FAKE-TOKEN-VALUE", telegram_bot_username="belo_bot",
                    public_base_url="https://apoyo.example")
        extra["telegram_api"] = tg
    c = make(s, clock, prices, belo_mcp_reader=FakeMcp(), llm=llm, transfer_sessions=belo,
             transfer_clock=clock, **extra)
    return c, belo, llm, s


async def real_world(settings, clock, prices, tmp_path, *, scope=SCOPE, enabled=True, swap=False, space="aun-no",
                     cap: int | None = 100, tg=None, **kw) -> World:
    """`space="aun-no"`: el id del espacio nace en la prueba y se ata aquí; `""`/`*`: abierto a todo espacio con permiso."""
    c, belo, llm, _ = build(settings, clock, prices, tmp_path, enabled=enabled, swap=swap, space=space, cap=cap, tg=tg, **kw)
    sid = await new_space(c, kind="owner")
    link(c, sid)
    if c.transfers is not None:
        if space == "aun-no":
            c.transfers._transfer_space = sid if enabled else ""
            c.transfers._swap_space = sid if swap else ""
        c.belo_link.note_login(sid, "ana@ejemplo.com", True)           # la cuenta con email verificado que BELO_WRITE_ALLOWED_EMAILS=* admite
        if scope is not None:
            import_write_link(c.transfers._link._store, WriteTokenCipher(WRITE_KEY), sid,
                              {"access_token": "tok-escritura-SECRETO", "expires_in": 3600, "scope": scope}, clock(),
                              discovery=True)
    await c.pipeline.observer.sync(sid, fresh=True)
    return World(c, belo, llm, sid, clock)


@pytest.fixture
async def w(settings, clock, prices, tmp_path):
    return await real_world(settings, clock, prices, tmp_path)


# ------------------------------------------------------------------ capacidad: apagado por defecto y por permiso
async def test_con_el_vinculo_y_el_permiso_belo_real_declara_transfer(w):
    assert W.TRANSFER in w.c.capabilities(w.sid)
    assert w.c.transfers.can_transfer(w.sid) and not w.c.transfers.can_transfer("otro-espacio")


async def test_apagado_por_defecto_no_hay_servicio_ni_capacidad_ni_archivo(settings, clock, prices, tmp_path):
    w2 = await real_world(settings, clock, prices, tmp_path, enabled=False)
    assert w2.c.transfers is None and W.TRANSFER not in w2.c.capabilities(w2.sid)
    assert not (tmp_path / "transfers.sqlite").exists()
    out = await w2.order("Paga 1 dólar a Arjun")
    assert out.kind == "proposed" and w2.belo.calls == []


@pytest.mark.parametrize("scope", ["account:read transfers:read", "account:read transactions:read", None])
async def test_sin_transfers_initiate_la_capacidad_no_se_declara(settings, clock, prices, tmp_path, scope):
    w2 = await real_world(settings, clock, prices, tmp_path, scope=scope)
    assert W.TRANSFER not in w2.c.capabilities(w2.sid)
    out = await w2.order("Paga 1 dólar a Arjun")
    assert out.kind == "proposed" and w2.belo.calls == []


async def test_un_vinculo_vencido_apaga_la_capacidad(w, clock):
    clock.now += timedelta(hours=2)
    assert W.TRANSFER not in w.c.capabilities(w.sid)


async def test_el_corte_automatico_sigue_solo_proponiendo_aunque_haya_transfer(w, clock):
    assert W.TRANSFER in w.c.capabilities(w.sid)
    assert (await w.c.pipeline.run_cut(w.sid, clock.now, "schedule")).outcome in ("planned", "no_income")
    assert w.rows("execution_starts") == [] and w.belo.calls == []
    assert Presenter(w.c).proposal_mode(w.sid) is True


# ------------------------------------------------------------------ el camino feliz, paso a paso
async def test_orden_cotizacion_ok_confirm_aprobacion_en_belo_y_cierre(w, clock):
    out = await w.order("Paga 1 dólar a Arjun")
    assert out.kind == "approval", out.text
    assert "belo cotiza 1.00 USDT a «arjun.designs»: comisión 0 USDT" in out.text
    assert "vence a las" in out.text and "no en Elo" in out.text
    assert w.belo.count("belo_preview_transfer") == 1 and w.belo.count("belo_confirm_transfer") == 0
    assert w.rows("execution_starts") == []                       # armada, no enviada

    await w.approve(out)                                         # el OK final en Elo
    assert w.belo.count("belo_confirm_transfer") == 1
    assert w.belo.args_of("belo_confirm_transfer") == [{"transactionId": w.belo.txs and next(iter(w.belo.txs))}]
    assert w.intent(out) == "unknown"                            # belo todavía no ejecutó: espera la app
    [start] = w.rows("execution_starts")
    assert start["provider"] == "mcp"
    [res] = w.rows("execution_results")
    assert (res["outcome"], res["error_code"]) == ("unknown", "AWAITING_APPROVAL")
    text = (await Presenter(w.c).intents_json([out.intent_id], w.sid))[0]["explanation"]["text"]
    assert "Aprueba en tu app de belo" in text and "la cuento como gastada" in text

    tx = next(iter(w.belo.txs))
    w.belo.approve(tx)
    assert await w.c.transfers.poll_open() == 1
    assert w.intent(out) == "unknown"                            # aprobada pero aún liquidando
    w.belo.settle(tx)
    await w.c.transfers.poll_open()
    assert w.intent(out) == "executed"
    last = w.c.ledger.last_result_for_start(start["id"])
    assert (last["outcome"], last["provider_ref"], last["received_minor"], last["received_currency"]) == (
        "succeeded", tx, 100, "USDT")
    assert json.loads(last["rail_json"]) == {"network": "belo", "quote": None, "simulated": False, "token": "USDT"}
    assert w.belo.count("belo_confirm_transfer") == 1            # jamás se reenvía
    assert w.events() == ["previewed", "linked", "confirm_started", "confirm_result", "closed"]
    assert await w.c.transfers.poll_open() == 0                  # ya cerrada: no se vuelve a leer


async def test_si_el_titular_rechaza_en_belo_no_salio_nada_y_el_tope_del_dia_se_libera(w):
    out = await w.order("Paga 1 dólar a Arjun")
    await w.approve(out)
    tx = next(iter(w.belo.txs))
    w.belo.reject(tx)
    await w.c.transfers.poll_open()
    assert w.intent(out) == "failed"
    last = w.rows("execution_results")[-1]
    assert (last["outcome"], last["error_code"]) == ("failed", "APPROVAL_REJECTED")
    text = (await Presenter(w.c).intents_json([out.intent_id], w.sid))[0]["explanation"]["text"]
    assert "rechazaste la aprobación en belo" in text and "No se descontó nada" in text
    again = await w.order("Paga 1 dólar a Arjun")               # el rechazo afirmado no cuenta como gastado
    assert again.kind == "approval"


async def test_si_la_aprobacion_vence_en_belo_tampoco_salio_nada(w):
    out = await w.order("Paga 1 dólar a Arjun")
    await w.approve(out)
    w.belo.expire(next(iter(w.belo.txs)))
    await w.c.transfers.poll_open()
    assert w.intent(out) == "failed" and w.rows("execution_results")[-1]["error_code"] == "APPROVAL_EXPIRED"


async def test_fuera_de_la_cuenta_propia_belo_da_un_enlace_y_se_le_muestra_a_la_persona(settings, clock, prices, tmp_path):
    w2 = await real_world(settings, clock, prices, tmp_path, own_account=False)
    out = await w2.order("Paga 1 dólar a Arjun")
    await w2.approve(out)
    text = (await Presenter(w2.c).intents_json([out.intent_id], w2.sid))[0]["explanation"]["text"]
    assert "https://app.belo.app/review/abc123" in text and w2.intent(out) == "unknown"
    assert w2.rows("execution_results")[-1]["error_code"] == "REVIEW_LINK"


# ------------------------------------------------------------------ la cotización vence: no se confirma
async def test_una_cotizacion_vencida_no_se_confirma_y_se_pide_otra(w, clock):
    out = await w.order("Paga 1 dólar a Arjun")
    clock.now += timedelta(minutes=3)                             # la cotización duraba 2 minutos
    await w.approve(out)
    assert w.belo.count("belo_confirm_transfer") == 0
    assert w.intent(out) == "failed" and w.rows("execution_results")[-1]["error_code"] == "PREVIEW_EXPIRED"
    text = (await Presenter(w.c).intents_json([out.intent_id], w.sid))[0]["explanation"]["text"]
    assert "La cotización venció antes de confirmarla" in text
    again = await w.order("Paga 1 dólar a Arjun")                # una orden nueva pide un preview nuevo
    assert again.kind == "approval" and w.belo.count("belo_preview_transfer") == 2


async def test_una_cotizacion_que_vence_antes_de_poder_aprobarse_no_se_ofrece(settings, clock, prices, tmp_path):
    w2 = await real_world(settings, clock, prices, tmp_path, ttl=timedelta(seconds=20))
    out = await w2.order("Paga 1 dólar a Arjun")
    assert out.kind == "unavailable" and "No moví nada" in out.text and w2.rows("approval_requests") == []


# ------------------------------------------------------------------ nunca reenviar; lo desconocido cuenta como gastado
async def test_un_confirm_se_envia_una_sola_vez_aunque_se_pida_de_nuevo(w):
    out = await w.order("Paga 1 dólar a Arjun")
    await w.approve(out)
    key = w.c.ledger.intent(out.intent_id)["idempotency_key"]
    for _ in range(3):
        receipt = await w.c.transfers.execute(w.sid, key)
        assert receipt.outcome == "unknown" and receipt.error_code == "CONFIRM_ALREADY_STARTED"
    assert w.belo.count("belo_confirm_transfer") == 1


async def test_si_el_confirm_se_cae_queda_desconocido_cuenta_como_gastado_y_no_se_reintenta(w):
    out = await w.order("Paga 1 dólar a Arjun")
    w.belo.fail["belo_confirm_transfer"] = "raise"
    await w.approve(out)
    assert w.intent(out) == "unknown" and w.belo.count("belo_confirm_transfer") == 1
    assert w.rows("execution_results")[-1]["outcome"] == "unknown"
    assert w.c.transfers._store.spent_minor(w.sid, w.clock()) == 100
    again = await w.order("Paga 1 dólar a Arjun")
    assert again.kind == "blocked" and "al día" in again.text   # el desconocido cuenta: no hay segundo envío
    w.belo.fail.clear()
    await w.c.transfers.poll_open()                             # leer no confirma nada
    assert w.belo.count("belo_confirm_transfer") == 1 and w.intent(out) == "unknown"


async def test_lo_desconocido_se_cierra_solo_cuando_belo_lo_afirma(w):
    out = await w.order("Paga 1 dólar a Arjun")
    w.belo.fail["belo_confirm_transfer"] = "timeout"
    await w.approve(out)
    tx = next(iter(w.belo.txs))
    w.belo.txs[tx].update(status="awaiting_approval", approval="awaiting")     # belo sí lo recibió
    w.belo.fail.clear()
    w.belo.fail["belo_get_transaction"] = "garbage"
    await w.c.transfers.poll_open()
    assert w.intent(out) == "unknown"                           # una lectura ilegible no cierra nada
    w.belo.fail.clear()
    w.belo.approve(tx)
    w.belo.settle(tx)
    await w.c.transfers.poll_open()
    assert w.intent(out) == "executed"


async def test_un_not_sent_afirmado_libera_el_tope(settings, clock, prices, tmp_path):
    w2 = await real_world(settings, clock, prices, tmp_path)
    out = await w2.order("Paga 1 dólar a Arjun")
    w2.belo.schemas["belo_confirm_transfer"] = {"type": "object"}              # el esquema cambió entre la cotización y el OK
    await w2.approve(out)
    assert w2.intent(out) == "failed" and w2.rows("execution_results")[-1]["error_code"] == "TRANSFER_SCHEMA_DRIFT"
    assert w2.belo.count("belo_confirm_transfer") == 0
    assert w2.c.transfers._store.spent_minor(w2.sid, w2.clock()) == 0


# ------------------------------------------------------------------ topes duros
async def test_mas_de_1_usdt_por_operacion_se_frena_sin_cotizar_ni_crear_nada(w):
    out = await w.order("Paga 2 dólares a Arjun", amount=2)
    assert out.kind == "blocked" and "máximo 1.00 USDT por operación" in out.text
    assert w.belo.calls == [] and w.rows("approval_requests") == [] and SWAP_CAP_MINOR == 100


async def test_el_tope_del_dia_suma_lo_confirmado_en_24_horas_moviles(w, clock):
    first = await w.order("Paga 0.60 dólares a Arjun", amount="0.6")
    assert first.kind == "approval", first.text
    await w.approve(first)
    second = await w.order("Paga 0.60 dólares a Arjun", amount="0.6")
    assert second.kind == "blocked" and "al día" in second.text
    clock.now += timedelta(hours=25)
    assert w.c.transfers._store.spent_minor(w.sid, clock()) == 0


async def test_dos_ordenes_cotizadas_juntas_no_pasan_el_tope_del_dia_al_confirmar(w):
    a = await w.order("Paga 0.60 dólares a Arjun", amount="0.6")
    b = await w.order("Paga 0.70 dólares a Arjun", amount="0.7")      # cada una cabe sola: las dos juntas no
    assert a.kind == b.kind == "approval"
    await w.approve(a)
    await w.approve(b)
    assert w.intent(b) == "failed" and w.rows("execution_results")[-1]["error_code"] == "DAILY_CAP"
    assert w.belo.count("belo_confirm_transfer") == 1


async def test_la_orden_duplicada_no_cotiza_dos_veces_al_confirmar(w):
    a = await w.order("Paga 1 dólar a Arjun")
    b = await w.order("Paga 1 dólar a Arjun")
    assert b.kind == "asked" and b.approval_id == a.approval_id and "ya tienes ese pago" in b.text.lower()
    assert w.belo.count("belo_confirm_transfer") == 0


# ------------------------------------------------------------------ solo destinos registrados, verificados, belo→belo
async def test_una_cuenta_bancaria_no_tiene_riel_en_belo_y_queda_como_propuesta(w, clock):
    await w.c.pipeline.run_cut(w.sid, clock.now, "schedule")          # con un cobro ya repartido, el tope de apoyo es positivo
    out = await w.order("Paga 1 dólar a Graciela", destination="Graciela")
    assert out.kind == "proposed" and "belo no tiene un riel hacia cuentas bancarias de Perú" in out.text
    assert w.belo.calls == [] and w.rows("execution_starts") == [] and w.rows("approval_requests") == []


async def test_un_destino_sin_palabra_secreta_confirmada_no_se_usa(w):
    ben = w.c.ledger.add_beneficiary(w.sid, "Carlos", "primo", w.clock())
    w.c.ledger.add_destination(space_id=w.sid, kind="belo_tag", address="carlos.tag", label="Carlos · belo",
                               provenance="user_registered", beneficiary_id=ben, now=w.clock())
    out = await w.order("Paga 1 dólar a Carlos", destination="Carlos")
    assert out.kind == "asked" and "todavía no confirmó su palabra secreta" in out.text and w.belo.calls == []


async def test_una_cuenta_nueva_por_chat_jamas_se_usa(w):
    out = await w.c.orders.handle(w.sid, "Paga 1 dólar a pedro.random")
    assert out.kind == "new_account" and w.belo.calls == []


async def test_en_otra_moneda_no_hay_swap_y_queda_como_propuesta(w):
    out = await w.order("Paga 100 soles a Arjun", amount=100)
    assert out.kind == "proposed" and "dólares (USDT)" in out.text and w.belo.calls == []


# ------------------------------------------------------------------ cotización fuera de lo pedido
@pytest.mark.parametrize("kw", [{"fee": "0.01"}, {"fee": "1"}])
async def test_una_comision_distinta_de_cero_no_se_ofrece(settings, clock, prices, tmp_path, kw):
    w2 = await real_world(settings, clock, prices, tmp_path, **kw)
    out = await w2.order("Paga 1 dólar a Arjun")
    assert out.kind == "unavailable" and w2.belo.count("belo_confirm_transfer") == 0 and w2.rows("approval_requests") == []


async def test_un_monto_cotizado_distinto_del_pedido_no_se_ofrece(w):
    w.belo.amount_override = "1.50"
    out = await w.order("Paga 1 dólar a Arjun")
    assert out.kind == "unavailable" and w.rows("approval_requests") == []


@pytest.mark.parametrize("mode", ["error", "garbage", "raise"])
async def test_si_belo_no_cotiza_no_se_crea_nada(w, mode):
    w.belo.fail["belo_preview_transfer"] = mode
    out = await w.order("Paga 1 dólar a Arjun")
    assert out.kind == "unavailable" and "No moví nada" in out.text
    assert w.rows("approval_requests") == [] and w.events() == []


async def test_si_el_esquema_de_belo_cambio_no_se_cotiza(w):
    w.belo.schemas["belo_preview_transfer"] = {"type": "object", "properties": {}}
    out = await w.order("Paga 1 dólar a Arjun")
    assert out.kind == "unavailable" and w.belo.calls == []


# ------------------------------------------------------------------ frenos
async def test_con_el_kill_switch_no_se_cotiza(w, settings):
    open(settings.kill_switch_file, "w").write("1")
    out = await w.order("Paga 1 dólar a Arjun")
    assert out.kind == "blocked" and "detenido" in out.text and w.belo.calls == []


async def test_si_el_kill_switch_se_prende_antes_del_ok_no_se_confirma(w, settings):
    out = await w.order("Paga 1 dólar a Arjun")
    open(settings.kill_switch_file, "w").write("1")
    with pytest.raises(Exception):
        await w.approve(out)                                    # el guardián ya no deja decidir con el freno puesto
    assert w.belo.count("belo_confirm_transfer") == 0 and w.rows("execution_starts") == []


async def test_el_kill_switch_se_vuelve_a_mirar_justo_antes_de_confirmar(w, settings):
    out = await w.order("Paga 1 dólar a Arjun")
    open(settings.kill_switch_file, "w").write("1")
    key = w.c.ledger.intent(out.intent_id)["idempotency_key"]
    receipt = await w.c.transfers.execute(w.sid, key)
    assert (receipt.outcome, receipt.error_code) == ("failed", "KILL_SWITCH") and w.belo.count("belo_confirm_transfer") == 0


async def test_rechazar_la_orden_no_confirma_nada(w):
    out = await w.order("Paga 1 dólar a Arjun")
    await w.c.guardian.decide_approval(w.sid, WebActor(session_for(w.c, w.sid)), out.approval_id, "reject")
    assert w.belo.count("belo_confirm_transfer") == 0 and w.intent(out) == "rejected"


async def test_el_poll_sigue_leyendo_con_el_kill_switch_porque_solo_lee(w, settings):
    out = await w.order("Paga 1 dólar a Arjun")
    await w.approve(out)
    open(settings.kill_switch_file, "w").write("1")
    w.belo.reject(next(iter(w.belo.txs)))
    await w.c.transfers.poll_open()
    assert w.intent(out) == "failed"


# ------------------------------------------------------------------ registro y demo
async def test_el_registro_de_eventos_es_append_only(w):
    await w.order("Paga 1 dólar a Arjun")
    store = w.c.transfers._store
    for sql in ("UPDATE transfer_events SET kind='closed'", "DELETE FROM transfer_events"):
        with pytest.raises(Exception, match="append-only"):
            store.conn.execute(sql)


async def test_el_token_de_escritura_solo_va_a_belo_y_no_aparece_ni_en_los_archivos_ni_en_los_logs(w, tmp_path, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    w.belo.fail["belo_preview_transfer"] = "raise"                     # los caminos que registran: cotización caída
    await w.order("Paga 1 dólar a Arjun")
    w.belo.fail["belo_preview_transfer"] = "garbage"
    await w.order("Paga 1 dólar a Arjun")
    w.belo.fail.clear()
    out = await w.order("Paga 1 dólar a Arjun")
    await w.approve(out)
    w.belo.approve(next(iter(w.belo.txs)))
    await w.c.transfers.poll_open()
    assert set(w.belo.tokens) == {"tok-escritura-SECRETO"}            # el token SÍ llegó a belo, y solo a belo
    secret = b"tok-escritura-SECRETO"
    files = [p for p in tmp_path.rglob("*") if p.is_file() and ".sqlite" in p.name]
    names = {p.name.split(".sqlite")[0] for p in files}
    assert {"apoyo", "transfers", "moves", "l"} <= names, names        # se revisan los archivos que importan, WAL incluido
    for p in files:
        assert secret not in p.read_bytes(), f"el token aparece en {p.name}"
    assert any(r.name.startswith("apoyo.transfers") for r in caplog.records)      # hay logs, y se revisan
    assert not any(secret.decode() in r.getMessage() or secret.decode() in str(r.args) for r in caplog.records)
    assert secret.decode() not in json.dumps(await Presenter(w.c).intents_json([out.intent_id], w.sid))


async def test_la_demo_sigue_ejecutando_simulada_con_el_operador_enrutado(w):
    demo = await new_space(w.c)
    await w.c.controls.inject_income(demo, 200_000, "USD", "r1")
    await w.c.pipeline.run_cut(demo, w.clock.now, "schedule")
    w.llm.order = {"is_order": True, "destination": "Graciela", "amount": 50}
    out = await w.c.orders.handle(demo, "Paga 50 dólares a Graciela")
    assert out.kind == "approval"
    await w.c.guardian.decide_approval(demo, WebActor(session_for(w.c, demo)), out.approval_id, "approve")
    assert w.c.ledger.status_of(out.intent_id, w.c.clock()) == "executed"
    assert w.c.ledger.start_for_intent(out.intent_id)["provider"] == "simulated"
    assert w.belo.calls == []


async def test_un_espacio_real_no_paga_facturas_ni_convierte_por_belo(w):
    op = w.c.guardian.executor.operator
    from apoyo.belo import DestinationRef, Payment
    pay = Payment(100, "USD", 100, "USD", None, 50)
    for call in (op.pay_bill(w.sid, destination=DestinationRef("biller", "x", "x"), payment=pay, reference="r",
                             idempotency_key="k"),
                 op.convert_to_goal(w.sid, payment=pay, to_asset="USDT", idempotency_key="k")):
        r = await call
        assert (r.outcome, r.error_code) == ("failed", "NO_RAIL")
    assert w.belo.calls == []


def test_la_configuracion_exige_espacio_y_llave_propia():
    from apoyo.config import ConfigError, Settings
    base = Settings(app_env="dev", orders_transfer_enabled=True)
    with pytest.raises(ConfigError, match="BELO_WRITE_TOKEN_KEY"):
        replace(base, orders_transfer_space_id="s").validate_for_startup()
    with pytest.raises(ConfigError, match="BELO_WRITE_TOKEN_KEY"):
        replace(base).validate_for_startup()                              # abierto a todo espacio: la llave sigue siendo obligatoria
    for abierto in ("", "*", "  "):                                      # vacío o `*` = cualquier espacio con permiso guardado
        replace(base, orders_transfer_space_id=abierto, belo_write_token_key="a", belo_token_key="b").validate_for_startup()
    with pytest.raises(ConfigError, match="distinta"):
        replace(base, orders_transfer_space_id="s", belo_write_token_key="k", belo_token_key="k").validate_for_startup()
    replace(base, orders_transfer_space_id="s", belo_write_token_key="a", belo_token_key="b").validate_for_startup()
    Settings(app_env="dev").validate_for_startup()                      # apagado: no pide nada


def test_el_servicio_es_un_transfer_service():
    assert TransferService.__name__ == "TransferService"


# ------------------------------------------------------------------ débitos coherentes con el monto
@pytest.mark.parametrize("debits", [
    [{"currency": "USDT", "amount": "0.50"}],                                  # paga menos de lo cotizado
    [{"currency": "USDT", "amount": "1.50"}],                                  # paga más
    [{"currency": "ARS", "amount": "1.00"}],                                   # otra moneda: no se puede comprobar
    [{"currency": "USDT", "amount": "1.00"}, {"currency": "USDT", "amount": "0.10"}],
    [{"currency": "USDT", "amount": "-1.00"}, {"currency": "USDT", "amount": "2.00"}],
    [{"currency": "USDT"}],                                                    # sin monto
    [{"currency": "USDT", "amount": "mucho"}],
    [],                                                                        # sin débitos
])
async def test_unos_debitos_que_no_suman_el_monto_dejan_la_cotizacion_como_no_disponible(w, debits):
    w.belo.debits_override = debits
    out = await w.order("Paga 1 dólar a Arjun")
    assert out.kind == "unavailable" and w.rows("approval_requests") == [] and w.events() == []


async def test_los_debitos_repartidos_en_varios_saldos_que_suman_el_monto_si_valen(w):
    w.belo.debits_override = [{"currency": "USDT", "amount": "0.40"}, {"currency": "USDT", "amount": "0.60"}]
    assert (await w.order("Paga 1 dólar a Arjun")).kind == "approval"


# ------------------------------------------------------------------ el candado: esperar no deja una orden «unknown» sin inicio
async def test_si_el_candado_no_se_libera_a_tiempo_la_orden_falla_como_no_enviada(w, monkeypatch):
    import apoyo.transfers.service as svc

    monkeypatch.setattr(svc, "LOCK_WAIT_S", 0.05)
    out = await w.order("Paga 1 dólar a Arjun")
    lock = w.c.transfers._space_lock(w.sid)
    await lock.acquire()                                               # otra confirmación DE ESTE ESPACIO tiene el candado
    try:
        await w.approve(out)
    finally:
        lock.release()
    assert w.intent(out) == "failed" and w.rows("execution_results")[-1]["error_code"] == "BUSY"
    assert w.belo.count("belo_confirm_transfer") == 0 and "confirm_started" not in w.events()
    assert w.c.transfers._store.spent_minor(w.sid, w.clock()) == 0     # no salió ni se contó
    assert (await w.order("Paga 1 dólar a Arjun")).kind == "approval"  # y se puede pedir de nuevo


# ------------------------------------------------------------------ el sondeo no choca con un confirm en el aire
async def test_el_sondeo_salta_las_ordenes_con_confirm_en_vuelo(w):
    import asyncio

    out = await w.order("Paga 1 dólar a Arjun")
    w.belo.gate = asyncio.Event()
    task = asyncio.create_task(w.approve(out))
    for _ in range(200):
        if w.c.transfers._in_flight:
            break
        await asyncio.sleep(0.01)
    assert w.c.transfers._in_flight                                    # el confirm está en el aire
    assert await w.c.transfers.poll_open() == 0 and w.belo.count("belo_get_transaction") == 0
    w.belo.gate.set()
    await task
    assert not w.c.transfers._in_flight and w.belo.count("belo_confirm_transfer") == 1
    assert await w.c.transfers.poll_open() == 1 and w.belo.count("belo_get_transaction") == 1


# ------------------------------------------------------------------ dinero real: reloj del sistema
async def test_el_servicio_y_el_vinculo_usan_el_reloj_del_sistema_no_el_de_la_demo(settings, clock, prices, tmp_path):
    from datetime import UTC, datetime

    from apoyo.app import build_container

    clock.now = datetime(2020, 1, 1, tzinfo=UTC)                        # un reloj de demo muy lejos del real
    s = replace(settings, belo_token_key=KEY, belo_link_db_path=str(tmp_path / "l.sqlite"),
                belo_write_token_key=WRITE_KEY, belo_moves_db_path=str(tmp_path / "moves.sqlite"),
                orders_transfer_enabled=True, orders_transfer_space_id="x",
                orders_transfer_db_path=str(tmp_path / "t.sqlite"))
    c, _ = build_container(s, clock=clock, prices=prices, belo_mcp_reader=FakeMcp())
    for reloj in (c.transfers._clock, c.transfers._link._clock):
        assert abs((datetime.now(UTC) - reloj()).total_seconds()) < 5
    assert abs((datetime.now(UTC) - c.clock()).total_seconds()) > 3600


def test_las_transferencias_no_se_combinan_con_el_reloj_de_la_demo():
    from apoyo.config import ConfigError, Settings
    base = Settings(app_env="dev", orders_transfer_enabled=True, orders_transfer_space_id="s", belo_write_token_key="a",
                    belo_token_key="b")
    base.validate_for_startup()
    with pytest.raises(ConfigError, match="DEMO_CLOCK_START"):
        replace(base, demo_clock_start="2026-11-28T15:00:00Z").validate_for_startup()
