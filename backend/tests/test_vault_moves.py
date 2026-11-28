"""Mover el ahorro a una alcancía real: invariantes I1-I14, I17 e I18 de spec/features/002-mover-a-alcancia/diseno.md §3.

Cada test recibe la entrada peligrosa real (doble envío, reintento tras timeout, tope excedido, monto distinto al
aprobado, saldo ilegible, interruptor) y falla si se quita la guarda. El escritor es `FakeVaultWriter`: cuenta llamadas y
falla en el punto elegido. Nada toca la red.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from apoyo.belo_write.fake import FakeVaultWriter
from apoyo.belo_write.port import InitiateResult, VaultInfo
from apoyo.vault_contract import VaultMoveError
from apoyo.vault_moves.policy import MoveFacts, PolicyState, evaluate_vault_move
from apoyo.vault_moves.ports import LinkBalances
from apoyo.vault_moves.store import Duplicate, MovesStore

from .vault_helpers import LIMITS, SPACE, YieldingWriter, approve, make_env, propose_pinned

CODE = "482913"


async def code_flow_to_awaiting(env, intent="sav-1"):
    view = await propose_pinned(env, intent)
    return await approve(env, view)


async def settle(env, view):
    """Variante A hasta `settling`: la persona escribe el código y belo empieza a procesar."""
    return await env.service.submit_code(SPACE, view.id, CODE)


def starts(env) -> int:
    return env.store.conn.execute("SELECT count(*) AS n FROM vault_move_starts").fetchone()["n"]


# ============================================================================================ recorrido completo
async def test_variante_a_de_punta_a_punta_llega_a_reconciliado(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await propose_pinned(env)
    assert (view.status, view.amount_minor, view.source_amount_minor, view.first_time) == ("proposed", 100, 6_000, True)

    view = await approve(env, view)
    assert view.status == "awaiting_code" and view.second_factor == "code_in_elo" and view.code_attempts_left == 3
    assert env.writer.initiate_calls[0]["idempotency_key"] == f"elo-{view.id}"
    assert str(env.writer.initiate_calls[0]["amount"]) == "1"

    view = await env.service.submit_code(SPACE, view.id, CODE)
    assert view.status == "settling"
    env.writer.status = "success"
    assert (await env.service.get(SPACE, view.id)).status == "reconciled"     # belo cerró y la alcancía subió 1,00
    assert env.store.is_paused(SPACE) is False


async def test_variante_b_se_aprueba_en_belo_y_se_sondea(tmp_path, clock):
    env = make_env(tmp_path, clock, variant="approve_in_belo")
    view = await approve(env, await propose_pinned(env))
    assert view.status == "awaiting_code" and view.second_factor == "approve_in_belo" and view.code_attempts_left == 0
    with pytest.raises(VaultMoveError) as exc:                       # en la variante B Elo no recibe códigos
        await env.service.submit_code(SPACE, view.id, CODE)
    assert exc.value.code == "NOT_AWAITING_CODE" and env.writer.confirm_calls == 0
    env.writer.status = "success"
    assert (await env.service.get(SPACE, view.id)).status == "reconciled"


async def test_second_factor_ausente_se_audita_y_el_movimiento_sigue(tmp_path, clock):
    env = make_env(tmp_path, clock, variant="none")
    view = await approve(env, await propose_pinned(env))
    assert view.status == "settling"
    init = [e for e in env.store.events(view.id) if e["kind"] == "initiate_result"][0]
    assert json.loads(init["detail_json"])["second_factor_absent"] is True


# ============================================================================================ I1
@pytest.mark.parametrize("exc", [TimeoutError, ConnectionError])
async def test_i1_lo_iniciado_sin_cierre_de_belo_cuenta_como_gastado(tmp_path, clock, exc):
    writer = YieldingWriter(fail_initiate_at="after_send", exc_after_send=exc)
    env = make_env(tmp_path, clock, writer=writer, limits=replace(LIMITS, daily_cap_minor=150))
    view = await approve(env, await propose_pinned(env, "sav-1"))
    assert view.status == "unknown"

    env.sources.add("sav-2")
    with pytest.raises(VaultMoveError) as blocked:                  # entraría en el tope diario SOLO si el primero no contara
        await env.service.propose(SPACE, "sav-2")
    assert {"OVER_DAILY_CAP", "MOVE_IN_FLIGHT"} <= set(blocked.value.codes)


async def test_i1_contraste_si_belo_afirma_el_rechazo_el_cupo_se_libera(tmp_path, clock):
    writer = YieldingWriter(initiate_outcome="rejected")
    env = make_env(tmp_path, clock, writer=writer, limits=replace(LIMITS, daily_cap_minor=150))
    assert (await approve(env, await propose_pinned(env, "sav-1"))).status == "failed"
    env.sources.add("sav-2")
    assert (await env.service.propose(SPACE, "sav-2")).status == "proposed"      # la guarda no bloquea de más


# ============================================================================================ I2
async def test_i2_una_escritura_jamas_se_reintenta_sola(tmp_path, clock):
    writer = YieldingWriter(fail_initiate_at="after_send")
    env = make_env(tmp_path, clock, writer=writer)
    view = await approve(env, await propose_pinned(env))
    assert view.status == "unknown" and len(writer.initiate_calls) == 1
    for _ in range(4):                                              # lecturas, sondeos y un segundo OK del usuario
        clock.advance(minutes=3)
        await env.service.get(SPACE, view.id)
    with pytest.raises(VaultMoveError) as again:
        await approve(env, view)
    assert again.value.code == "ALREADY_DECIDED"
    assert len(writer.initiate_calls) == 1 and writer.confirm_calls == 0


async def test_i2_un_confirm_ambiguo_tampoco_se_reintenta(tmp_path, clock):
    writer = YieldingWriter(fail_confirm_at="after_send")
    env = make_env(tmp_path, clock, writer=writer)
    view = await approve(env, await propose_pinned(env))
    view = await env.service.submit_code(SPACE, view.id, CODE)
    assert view.status == "unknown"
    with pytest.raises(VaultMoveError):
        await env.service.submit_code(SPACE, view.id, CODE)         # ya no espera código: nada de segundo envío
    assert writer.confirm_calls == 1


# ============================================================================================ I3
async def test_i3_dos_aprobaciones_concurrentes_dejan_un_solo_start(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await propose_pinned(env)
    results = await asyncio.gather(approve(env, view), approve(env, view), approve(env, view), return_exceptions=True)
    ok = [r for r in results if not isinstance(r, Exception)]
    bad = [r for r in results if isinstance(r, VaultMoveError)]
    assert len(ok) == 1 and len(bad) == 2 and {b.status for b in bad} == {409}
    assert starts(env) == 1 and len(env.writer.initiate_calls) == 1


async def test_i3_dos_procesos_sobre_el_mismo_archivo_tampoco_duplican(tmp_path, clock):
    env = make_env(tmp_path, clock)
    other = env.make_service(writer=YieldingWriter())
    view = await propose_pinned(env)
    results = await asyncio.gather(approve(env, view), approve(env, view, other), return_exceptions=True)
    assert sum(1 for r in results if isinstance(r, VaultMoveError)) == 1
    assert starts(env) == 1
    assert len(env.writer.initiate_calls) + len(other.writer.initiate_calls) == 1 if other.writer is not env.writer \
        else len(env.writer.initiate_calls) == 1


# ============================================================================================ I4
async def test_i4_aprobar_con_el_hash_de_otra_propuesta_se_rechaza(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await propose_pinned(env)
    with pytest.raises(VaultMoveError) as exc:
        await env.service.decide(SPACE, view.id, "approve", "0" * 64, "sess-1")
    assert (exc.value.status, exc.value.code) == (409, "PROPOSAL_CHANGED")
    assert env.writer.initiate_calls == [] and starts(env) == 0


async def test_i4_fijar_otra_alcancia_entre_proponer_y_aprobar_cambia_la_propuesta(tmp_path, clock):
    writer = YieldingWriter(vaults=[VaultInfo("vault-1", "Viaje", "USDT", 500), VaultInfo("vault-2", "Otra", "USDT", 0)])
    env = make_env(tmp_path, clock, writer=writer)
    view = await propose_pinned(env)
    await env.service.pin_vault(SPACE, "vault-2", "sess-2")
    with pytest.raises(VaultMoveError) as exc:
        await approve(env, view)
    assert exc.value.code == "PROPOSAL_CHANGED" and writer.initiate_calls == []
    assert env.service._view(env.store.move(view.id)).status == "blocked"        # quedó auditado, sin start


async def test_i4_una_propuesta_vencida_no_se_puede_aprobar(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await propose_pinned(env)
    clock.advance(minutes=16)
    with pytest.raises(VaultMoveError) as exc:
        await approve(env, view)
    assert exc.value.code == "PROPOSAL_EXPIRED" and env.writer.initiate_calls == []
    assert (await env.service.get(SPACE, view.id)).status == "expired"


async def test_i4_el_destino_y_el_monto_salen_del_registro_no_de_quien_aprueba(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await approve(env, await propose_pinned(env))
    call = env.writer.initiate_calls[0]
    assert call["vault_ref"] == "vault-1" and call["currency"] == "USDT" and str(call["amount"]) == "1"


# ============================================================================================ I5
async def test_i5_kill_switch_creado_durante_la_aprobacion_no_llama_a_belo(tmp_path, clock):
    class ArmsKill(YieldingWriter):
        armed = False

        async def list_vaults(self):                                # la lectura fresca ocurre antes de la transacción
            if self.armed:
                env.kill()
            return await super().list_vaults()

    writer = ArmsKill()
    env = make_env(tmp_path, clock, writer=writer)
    view = await propose_pinned(env)
    writer.armed = True
    with pytest.raises(VaultMoveError) as exc:
        await approve(env, view)
    assert exc.value.code == "GLOBAL_KILL_SWITCH" and writer.initiate_calls == [] and starts(env) == 0


async def test_i5_kill_switch_creado_entre_el_start_y_la_llamada_no_envia_nada(tmp_path, clock, monkeypatch):
    env = make_env(tmp_path, clock)
    view = await propose_pinned(env)
    real_insert = env.store.insert_start

    def insert_then_kill(**kw):
        sid = real_insert(**kw)
        env.kill()                                                  # justo después de escribir el start
        return sid

    monkeypatch.setattr(env.store, "insert_start", insert_then_kill)
    out = await approve(env, view)
    assert env.writer.initiate_calls == []
    assert out.status == "failed" and out.reason_code == "GLOBAL_KILL_SWITCH"   # certeza local: nunca salió


async def test_i5_kill_switch_creado_antes_del_codigo_no_llama_a_confirm(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await approve(env, await propose_pinned(env))
    assert view.status == "awaiting_code"
    env.kill()
    with pytest.raises(VaultMoveError) as exc:
        await env.service.submit_code(SPACE, view.id, CODE)
    assert exc.value.code == "GLOBAL_KILL_SWITCH" and env.writer.confirm_calls == 0


# ============================================================================================ I7 (lado del servicio)
@pytest.mark.parametrize("status", ["processing", "PENDING ", None])
async def test_i7_un_sondeo_ilegible_no_cierra_ni_cambia_el_estado(tmp_path, clock, status):
    """El adaptador entrega `unknown` ante un estado que no reconoce; el servicio no lo toma por `success` ni `failed`."""
    env = make_env(tmp_path, clock, variant="none")
    view = await approve(env, await propose_pinned(env))

    async def odd(operation_ref):
        from apoyo.belo_write.port import StatusResult
        return StatusResult("unknown", "UNRECOGNIZED_STATUS", {"status": status})

    env.writer.get_status = lambda operation_ref: odd(operation_ref)
    clock.advance(seconds=30)
    after = await env.service.get(SPACE, view.id)
    assert after.status == "settling"                               # sigue como estaba: ni exitoso ni fallido
    assert env.service._view(env.store.move(view.id)).status not in ("succeeded", "reconciled", "failed")


# ============================================================================================ I8 (lado del servicio)
async def test_i8_una_respuesta_hostil_del_adaptador_queda_unknown(tmp_path, clock):
    class Hostile(YieldingWriter):
        async def initiate_deposit(self, **kw):
            self.initiate_calls.append(kw)
            return InitiateResult("unknown", None, "unknown", "unknown", None, "UNPARSEABLE", {})

    env = make_env(tmp_path, clock, writer=Hostile())
    view = await approve(env, await propose_pinned(env))
    assert view.status == "unknown" and view.reason_code == "UNPARSEABLE"


# ============================================================================================ I9
async def test_i9_el_codigo_del_correo_no_se_guarda_en_ningun_sitio(tmp_path, clock, caplog):
    caplog.set_level(logging.DEBUG)
    env = make_env(tmp_path, clock)
    view = await approve(env, await propose_pinned(env))
    await env.service.submit_code(SPACE, view.id, CODE)
    assert env.writer.confirm_codes == [CODE]                       # llegó UNA vez a belo
    env.store.conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
    blobs = b"".join(p.read_bytes() for p in tmp_path.glob("belo_moves.sqlite*"))
    assert blobs and CODE.encode() not in blobs
    assert CODE not in caplog.text
    assert CODE not in json.dumps([dict(e) for e in env.store.events(view.id)])


async def test_i9_un_error_al_confirmar_no_arrastra_el_codigo(tmp_path, clock):
    class Leaky(YieldingWriter):
        async def confirm(self, *, operation_ref, code):
            raise ConnectionError(f"fallo con {code}")

    env = make_env(tmp_path, clock, writer=Leaky())
    view = await approve(env, await propose_pinned(env))
    await env.service.submit_code(SPACE, view.id, CODE)
    dump = json.dumps([dict(e) for e in env.store.events(view.id)])
    assert CODE not in dump and "ConnectionError" in dump


@pytest.mark.parametrize("bad", ["12; DROP", "1" * 64, "123", "12 34", "", "٤٨٢٩١٣"])
async def test_i9_un_codigo_con_forma_invalida_no_llega_a_belo(tmp_path, clock, bad):
    env = make_env(tmp_path, clock)
    view = await approve(env, await propose_pinned(env))
    with pytest.raises(VaultMoveError) as exc:
        await env.service.submit_code(SPACE, view.id, bad)
    assert exc.value.status == 422 and env.writer.confirm_calls == 0


async def test_i9_tres_codigos_rechazados_dejan_el_movimiento_unknown(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await approve(env, await propose_pinned(env))
    for left in (2, 1):
        view = await env.service.submit_code(SPACE, view.id, "111111")
        assert view.status == "awaiting_code" and view.code_attempts_left == left
    view = await env.service.submit_code(SPACE, view.id, "111111")
    assert view.status == "unknown" and view.reason_code == "CODE_ATTEMPTS_EXHAUSTED"
    with pytest.raises(VaultMoveError):
        await env.service.submit_code(SPACE, view.id, CODE)
    assert env.writer.confirm_calls == 3


# ============================================================================================ I10
async def test_i10_sin_codigo_no_es_no_salio(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await approve(env, await propose_pinned(env))
    assert view.status == "awaiting_code"
    clock.advance(minutes=11)                                       # la ventana del código se cerró
    env.writer.status = "pending"                                   # belo no dice que haya fallado
    view = await env.service.get(SPACE, view.id)
    assert view.status == "unknown"
    assert any(e["kind"] == "code_window_closed" for e in env.store.events(view.id))
    env.sources.add("sav-2")
    with pytest.raises(VaultMoveError) as exc:
        await env.service.propose(SPACE, "sav-2")
    assert "MOVE_IN_FLIGHT" in exc.value.codes
    with pytest.raises(VaultMoveError) as late:                     # y el código tardío ya no se acepta
        await env.service.submit_code(SPACE, view.id, CODE)
    assert late.value.code == "CODE_WINDOW_CLOSED" and env.writer.confirm_calls == 0


async def test_i10_si_belo_afirma_que_fallo_el_cupo_se_libera(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await approve(env, await propose_pinned(env))
    clock.advance(minutes=11)
    env.writer.status = "failed"
    assert (await env.service.get(SPACE, view.id)).status == "failed"
    env.sources.add("sav-2")
    assert (await env.service.propose(SPACE, "sav-2")).status == "proposed"


async def test_i10_sin_aprobar_en_belo_la_variante_b_tambien_queda_unknown(tmp_path, clock):
    env = make_env(tmp_path, clock, variant="approve_in_belo")
    view = await approve(env, await propose_pinned(env))
    clock.advance(minutes=11)
    assert (await env.service.get(SPACE, view.id)).status == "unknown"


# ============================================================================================ I11
async def test_i11_los_topes_salen_del_registro_no_de_la_memoria(tmp_path, clock):
    limits = replace(LIMITS, daily_cap_minor=150)
    env = make_env(tmp_path, clock, limits=limits)
    other = env.make_service(writer=YieldingWriter(), limits=limits)
    a = await propose_pinned(env, "sav-1")                          # cada una cabe sola en el tope diario
    env.sources.add("sav-2")
    b = await other.propose(SPACE, "sav-2")
    assert a.amount_minor == b.amount_minor == 100

    await settle(env, await approve(env, a))
    env.writer.status = "success"
    assert (await env.service.get(SPACE, a.id)).status == "reconciled"         # ya no está en vuelo: solo cuenta el tope
    with pytest.raises(VaultMoveError) as exc:
        await approve(env, b, other)                                # la otra instancia suma lo que la primera escribió
    assert exc.value.code == "OVER_DAILY_CAP" and other.writer.initiate_calls == []


async def test_i11_el_tope_del_mes_usa_la_zona_del_espacio(tmp_path, clock):
    limits = replace(LIMITS, monthly_cap_minor=150, daily_cap_minor=10_000)
    env = make_env(tmp_path, clock, limits=limits)
    a = await settle(env, await approve(env, await propose_pinned(env, "sav-1")))
    env.writer.status = "success"
    await env.service.get(SPACE, a.id)
    env.sources.add("sav-2")
    with pytest.raises(VaultMoveError) as exc:
        await env.service.propose(SPACE, "sav-2")
    assert "OVER_MONTHLY_CAP" in exc.value.codes


# ============================================================================================ I12
async def test_i12_primera_vez_con_monto_minimo(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await propose_pinned(env, "sav-1", amount_minor=6_000)    # ahorro de 60,00
    assert view.amount_minor == 100 and view.first_time is True       # sale por el tope de la primera vez (1,00)


async def test_i12_una_propuesta_forjada_de_5_00_excede_el_tope_de_primera_vez(tmp_path, clock):
    env = make_env(tmp_path, clock)
    facts = MoveFacts(SPACE, "sav-1", 6_000, 500, "USDT", "pin-1", "h")
    state = PolicyState(
        enabled=True, enabled_space_id=SPACE, kill_switch=False, space_paused=False, moves_paused=False,
        link_present=True, link_scope="vaults:read vaults:write", link_expired=False,
        genesis_at=clock() - timedelta(hours=1), source=env.sources.source(SPACE, env.sources.add("sav-1", 6_000)),
        source_moved_by_other=False, pinned_vault_id="pin-1", pinned_currency="USDT", vault_found_now=True,
        vault_currency_now="USDT", approved_sha256="h", in_flight_other=False, balance_minor=10_000,
        reconciled_count=0, spent_24h_minor=0, spent_month_minor=0)
    verdict = evaluate_vault_move(facts, state, LIMITS, clock(), "pre_initiate")
    assert verdict.outcome == "blocked" and "OVER_FIRST_TIME_CAP" in verdict.codes
    ok = evaluate_vault_move(replace(facts, amount_minor=100), state, LIMITS, clock(), "pre_initiate")
    assert ok.outcome == "allowed"


async def test_i12_un_movimiento_forjado_en_el_registro_no_llega_a_belo(tmp_path, clock):
    env = make_env(tmp_path, clock)
    await env.service.pin_vault(SPACE, "vault-1", "sess-1")
    env.sources.add("sav-1", 6_000)
    pin = env.store.latest_pin(SPACE)
    mid = env.store.insert_move(space_id=SPACE, source_intent_id="sav-1", pinned_vault_id=pin["id"],
                                source_amount_minor=6_000, amount_minor=500, currency="USDT", first_time=True,
                                proposal_sha256="f" * 64, policy_version="test.1", now=clock(),
                                expires_at=clock() + timedelta(minutes=15))
    with pytest.raises(VaultMoveError) as exc:
        await env.service.decide(SPACE, mid, "approve", "f" * 64, "sess-1")
    assert "OVER_FIRST_TIME_CAP" in exc.value.codes and env.writer.initiate_calls == []


async def test_i12_tras_un_exito_reconciliado_rige_el_tope_por_operacion(tmp_path, clock):
    env = make_env(tmp_path, clock)
    a = await settle(env, await approve(env, await propose_pinned(env, "sav-1")))
    env.writer.status = "success"
    assert (await env.service.get(SPACE, a.id)).status == "reconciled"
    env.sources.add("sav-2", 6_000)
    second = await env.service.propose(SPACE, "sav-2")
    assert second.first_time is False and second.amount_minor == 500  # mín(ahorro 60,00; tope por operación 5,00)


# ============================================================================================ I13
async def test_i13_un_ahorro_anterior_al_vinculo_de_escritura_no_es_fuente(tmp_path, clock):
    env = make_env(tmp_path, clock)
    env.sources.add("viejo", created_at=clock() - timedelta(days=3))
    await env.service.pin_vault(SPACE, "vault-1", "sess-1")
    with pytest.raises(VaultMoveError) as exc:
        await env.service.propose(SPACE, "viejo")
    assert exc.value.code == "SOURCE_BEFORE_WRITE_LINK"


async def test_i13_reconectar_mueve_la_fecha_hacia_adelante_nunca_hacia_atras(tmp_path, clock):
    env = make_env(tmp_path, clock)
    env.sources.add("sav-1", created_at=clock() + timedelta(minutes=1))
    await env.service.pin_vault(SPACE, "vault-1", "sess-1")
    clock.advance(hours=2)
    env.relink()                                                    # reconectar
    with pytest.raises(VaultMoveError) as exc:
        await env.service.propose(SPACE, "sav-1")
    assert exc.value.code == "SOURCE_BEFORE_WRITE_LINK"
    overview = await env.service.overview(SPACE)
    assert overview.sources == ()


# ============================================================================================ I14
async def test_i14_una_fuente_un_movimiento(tmp_path, clock):
    env = make_env(tmp_path, clock)
    await propose_pinned(env, "sav-1")
    with pytest.raises(VaultMoveError) as exc:
        await env.service.propose(SPACE, "sav-1")
    assert (exc.value.status, exc.value.code) == (409, "SOURCE_ALREADY_MOVED")


async def test_i14_la_restriccion_unique_del_registro_lo_impide_aunque_falle_la_politica(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await propose_pinned(env, "sav-1")
    move = env.store.move(view.id)
    with pytest.raises(Duplicate):
        env.store.insert_move(space_id=SPACE, source_intent_id="sav-1", pinned_vault_id=move["pinned_vault_id"],
                              source_amount_minor=6_000, amount_minor=100, currency="USDT", first_time=True,
                              proposal_sha256="a" * 64, policy_version="x", now=clock(), expires_at=clock())


async def test_la_fuente_debe_ser_un_ahorro_vigente_del_propio_espacio(tmp_path, clock):
    env = make_env(tmp_path, clock)
    await env.service.pin_vault(SPACE, "vault-1", "sess-1")
    env.sources.add("pago", kind="own_payment")
    env.sources.add("vencida", status="expired")
    env.sources.add("ajena", space_id="otro-espacio")
    env.sources.add("fallida", status="failed")
    for src in ("pago", "vencida", "ajena", "fallida", "no-existe"):
        with pytest.raises(VaultMoveError) as exc:
            await env.service.propose(SPACE, src)
        assert exc.value.code == "SOURCE_NOT_EXECUTED_SAVINGS", src
    env.sources.add("propuesta-real", status="proposed")           # el ahorro de un corte sobre datos reales de belo sí sirve
    assert (await env.service.propose(SPACE, "propuesta-real")).status == "proposed"


# ============================================================================================ I17
@pytest.mark.parametrize("how", ["none", "raises"])
async def test_i17_sin_saldo_real_no_hay_escritura(tmp_path, clock, how):
    env = make_env(tmp_path, clock)
    env.balances.minor = None if how == "none" else 10_000
    env.balances.raises = how == "raises"
    await env.service.pin_vault(SPACE, "vault-1", "sess-1")
    env.sources.add("sav-1")
    if how == "raises":
        with pytest.raises(ConnectionError):                       # el adaptador real devuelve None; el falso lanza
            await env.service.propose(SPACE, "sav-1")
        return
    with pytest.raises(VaultMoveError) as exc:
        await env.service.propose(SPACE, "sav-1")
    assert exc.value.code == "BALANCE_UNKNOWN" and env.writer.initiate_calls == []


async def test_i17_el_saldo_se_vuelve_ilegible_entre_proponer_y_aprobar(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await propose_pinned(env)
    env.balances.minor = None
    with pytest.raises(VaultMoveError) as exc:
        await approve(env, view)
    assert exc.value.code == "BALANCE_UNKNOWN" and env.writer.initiate_calls == [] and starts(env) == 0


async def test_i17_saldo_insuficiente_en_la_moneda_de_la_alcancia(tmp_path, clock):
    env = make_env(tmp_path, clock, balance=50)                     # 0,50 USDT < 1,00
    await env.service.pin_vault(SPACE, "vault-1", "sess-1")
    env.sources.add("sav-1")
    with pytest.raises(VaultMoveError) as exc:
        await env.service.propose(SPACE, "sav-1")
    assert exc.value.code == "INSUFFICIENT_BALANCE"


@pytest.mark.parametrize("rows", [None, [], "texto", [{"currency": "USDT", "available": "no-es-numero"}],
                                  [{"currency": "USDT", "available": "-3"}], [{"currency": "ARS", "available": "9"}]])
async def test_i17_un_saldo_de_forma_desconocida_es_none(rows):
    class Link:
        async def balances(self, space_id):
            return rows

    assert await LinkBalances(Link()).balance_minor(SPACE, "USDT") is None


async def test_i17_el_saldo_se_lee_exacto_en_centavos():
    class Link:
        async def balances(self, space_id):
            return [{"currency": "USDT", "available": "3.456"}]

    assert await LinkBalances(Link()).balance_minor(SPACE, "USDT") == 345


# ============================================================================================ moneda de la alcancía
async def test_alcancia_en_otra_moneda_no_se_acepta(tmp_path, clock):
    writer = YieldingWriter(vaults=[VaultInfo("v-ars", "Pesos", "ARS", 0), VaultInfo("vault-1", "Viaje", "USDT", 500)])
    env = make_env(tmp_path, clock, writer=writer)
    with pytest.raises(VaultMoveError) as exc:
        await env.service.pin_vault(SPACE, "v-ars", "sess-1")
    assert exc.value.code == "VAULT_CURRENCY_NOT_SUPPORTED" and env.store.latest_pin(SPACE) is None
    assert [v.vault_ref for v in await env.service.list_vaults(SPACE)] == ["vault-1"]   # ni se ofrece


async def test_la_alcancia_cambia_de_moneda_en_belo_antes_de_aprobar(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await propose_pinned(env)
    env.writer.vaults = [VaultInfo("vault-1", "Viaje", "ARS", 500)]
    with pytest.raises(VaultMoveError) as exc:
        await approve(env, view)
    assert "VAULT_CURRENCY_NOT_SUPPORTED" in exc.value.codes and env.writer.initiate_calls == []


async def test_la_alcancia_desaparece_en_belo_antes_de_aprobar(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await propose_pinned(env)
    env.writer.vaults = []
    with pytest.raises(VaultMoveError) as exc:
        await approve(env, view)
    assert "VAULT_NOT_FOUND_NOW" in exc.value.codes and env.writer.initiate_calls == []


async def test_sin_alcancia_fijada_no_hay_propuesta(tmp_path, clock):
    env = make_env(tmp_path, clock)
    env.sources.add("sav-1")
    with pytest.raises(VaultMoveError) as exc:
        await env.service.propose(SPACE, "sav-1")
    assert exc.value.code == "VAULT_NOT_PINNED"


# ============================================================================================ I18
async def test_i18_si_belo_dice_exito_pero_la_alcancia_no_subio_se_pausa(tmp_path, clock):
    writer = YieldingWriter(vault_balance_after_success=False)
    env = make_env(tmp_path, clock, writer=writer)
    view = await settle(env, await approve(env, await propose_pinned(env)))
    writer.status = "success"
    assert (await env.service.get(SPACE, view.id)).status == "mismatch"
    assert env.store.is_paused(SPACE) is True
    env.sources.add("sav-2")
    with pytest.raises(VaultMoveError) as exc:
        await env.service.propose(SPACE, "sav-2")
    assert "VAULT_MOVES_PAUSED" in exc.value.codes


async def test_una_alcancia_ilegible_tras_el_exito_deja_succeeded_sin_pausar(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await settle(env, await approve(env, await propose_pinned(env)))
    env.writer.status = "success"
    env.writer.fail_list = True
    assert (await env.service.get(SPACE, view.id)).status == "succeeded"
    assert env.store.is_paused(SPACE) is False
    env.writer.fail_list = False
    clock.advance(seconds=30)
    assert (await env.service.get(SPACE, view.id)).status == "reconciled"       # se verifica en el siguiente intento


# ============================================================================================ resto de la política
async def test_pausa_del_espacio_y_flag_apagado_bloquean(tmp_path, clock):
    env = make_env(tmp_path, clock)
    await env.service.pin_vault(SPACE, "vault-1", "sess-1")
    env.sources.add("sav-1")
    env.sources.paused = True
    with pytest.raises(VaultMoveError) as exc:
        await env.service.propose(SPACE, "sav-1")
    assert "PAUSED" in exc.value.codes
    env.sources.paused = False
    off = replace(env.service.cfg, enabled=False)
    env.service.cfg = off
    with pytest.raises(VaultMoveError) as gone:
        await env.service.propose(SPACE, "sav-1")
    assert gone.value.status == 404


async def test_sin_vinculo_de_escritura_no_hay_propuesta(tmp_path, clock):
    env = make_env(tmp_path, clock, link=False)
    await env.service.pin_vault(SPACE, "vault-1", "sess-1")
    env.sources.add("sav-1")
    with pytest.raises(VaultMoveError) as exc:
        await env.service.propose(SPACE, "sav-1")
    assert "WRITE_LINK_MISSING" in exc.value.codes


async def test_el_vinculo_vencido_cuenta_como_ausente(tmp_path, clock):
    env = make_env(tmp_path, clock)
    await env.service.pin_vault(SPACE, "vault-1", "sess-1")
    env.sources.add("sav-1", created_at=clock() + timedelta(minutes=30))
    clock.advance(hours=2)                                          # el token dura una hora y no se renueva
    with pytest.raises(VaultMoveError) as exc:
        await env.service.propose(SPACE, "sav-1")
    assert "WRITE_LINK_MISSING" in exc.value.codes


async def test_rechazar_deja_la_propuesta_rechazada_y_sin_llamadas(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await propose_pinned(env)
    out = await env.service.decide(SPACE, view.id, "reject", view.proposal_sha256, "sess-1")
    assert out.status == "rejected" and env.writer.initiate_calls == []
    with pytest.raises(VaultMoveError):
        await approve(env, view)


async def test_un_movimiento_ajeno_no_se_ve(tmp_path, clock):
    env = make_env(tmp_path, clock)
    view = await propose_pinned(env)
    with pytest.raises(VaultMoveError) as exc:
        await env.service.get(SPACE, "x" * 70)
    assert exc.value.status == 404
    env.sources.kind = "demo"
    with pytest.raises(VaultMoveError) as gone:
        await env.service.get(SPACE, view.id)
    assert gone.value.status == 404


async def test_el_sondeo_no_golpea_a_belo_mas_de_una_vez_cada_10_s(tmp_path, clock):
    env = make_env(tmp_path, clock, variant="none")
    view = await approve(env, await propose_pinned(env))
    for _ in range(5):
        await env.service.get(SPACE, view.id)
    assert env.writer.status_calls == 1
    clock.advance(seconds=11)
    await env.service.get(SPACE, view.id)
    assert env.writer.status_calls == 2


async def test_la_resolucion_del_operador_cierra_un_unknown_y_queda_auditada(tmp_path, clock):
    from apoyo.vault_moves.operator import Paths, run
    import io

    writer = YieldingWriter(fail_initiate_at="after_send")
    env = make_env(tmp_path, clock, writer=writer)
    view = await approve(env, await propose_pinned(env))
    assert view.status == "unknown"
    out = io.StringIO()
    paths = Paths(db_path="", moves_db_path=env.db_path, write_key="")
    assert run(["resolve", "--move-id", view.id, "--outcome", "failed", "--note", "vi la app de belo"],
               paths, io.StringIO(), out, now=clock()) == 0
    assert out.getvalue().strip() == "resuelto"
    assert (await env.service.get(SPACE, view.id)).status == "failed"
    assert any(e["kind"] == "operator_resolution" for e in env.store.events(view.id))
    again = io.StringIO()
    assert run(["resolve", "--move-id", view.id, "--outcome", "succeeded", "--note", "x"], paths, io.StringIO(), again,
               now=clock()) == 1                                    # solo se resuelve un unknown


# ============================================================================================ registro append-only
def test_el_registro_es_append_only_y_estricto(tmp_path):
    from apoyo.vault_moves.schema import APPEND_ONLY_TABLES, tables_missing_append_only

    store = MovesStore(str(tmp_path / "m.sqlite"))
    raw = sqlite3.connect(str(tmp_path / "m.sqlite"))
    assert tables_missing_append_only(raw) == []
    store.add_pin("s", "v", "USDT", "L", "sess", datetime(2026, 11, 28, tzinfo=__import__("datetime").UTC))
    for sql in ("UPDATE pinned_vaults SET label='x'", "DELETE FROM pinned_vaults"):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            raw.execute(sql)
    assert "write_link" not in APPEND_ONLY_TABLES                   # el único mutable: se borra al desconectar
    with pytest.raises(sqlite3.IntegrityError):                     # STRICT + CHECK de moneda
        raw.execute("INSERT INTO pinned_vaults VALUES('i','s','v','BTC','L','x','2026')")


# ============================================================================================ sondeo sin que nadie mire la web
async def test_el_sondeo_corre_solo_sin_que_nadie_consulte_la_web(tmp_path, clock):
    env = make_env(tmp_path, clock, variant="none")
    view = await approve(env, await propose_pinned(env))
    assert view.status == "settling" and env.writer.status_calls == 0
    env.writer.status = "success"
    assert await env.service.poll_open() == 1                         # el scheduler lo llama; nadie abrió GET /vault-moves/{id}
    assert env.writer.status_calls == 1
    assert (await env.service.get(SPACE, view.id)).status == "reconciled"     # y cerró y concilió con lo que belo informó


async def test_el_sondeo_de_fondo_respeta_la_espera_y_el_tope_de_24_h(tmp_path, clock):
    env = make_env(tmp_path, clock, variant="none")
    await approve(env, await propose_pinned(env))
    for _ in range(5):
        await env.service.poll_open()
    assert env.writer.status_calls == 1                                # varias vueltas del scheduler: una sola llamada a belo
    clock.advance(seconds=11)
    await env.service.poll_open()
    assert env.writer.status_calls == 2
    clock.advance(hours=25)                                            # pasadas 24 h solo lo resuelve el operador
    await env.service.poll_open()
    assert env.writer.status_calls == 2


async def test_el_sondeo_de_fondo_no_hace_nada_apagado_o_sin_movimientos(tmp_path, clock):
    env = make_env(tmp_path, clock, variant="none")
    assert await env.service.poll_open() == 0 and env.writer.status_calls == 0
    await approve(env, await propose_pinned(env))
    env.service.cfg = replace(env.service.cfg, enabled=False)
    assert await env.service.poll_open() == 0 and env.writer.status_calls == 0


async def test_un_fallo_al_sondear_no_se_propaga_ni_cambia_el_estado(tmp_path, clock):
    env = make_env(tmp_path, clock, variant="none")
    view = await approve(env, await propose_pinned(env))

    async def boom(operation_ref):
        raise ConnectionError("belo caído")

    env.writer.get_status = boom
    assert await env.service.poll_open() == 1
    assert (await env.service.get(SPACE, view.id)).status == "settling"
