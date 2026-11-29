"""F-34: «Permitir que Elo opere» abierto a todas las cuentas. Lo que se vigila, con dinero real de por medio:

- cada espacio opera SOLO con su propio token de escritura (nunca el de otro) y sin permiso guardado no opera;
- el tope duro (1 USDT por operación y por día) se cuenta POR ESPACIO: lo gastado en uno no consume el de otro;
- si la variable del espacio está definida manda; vacía o `*` = cualquier espacio con permiso guardado;
- quitar a la cuenta de `BELO_WRITE_ALLOWED_EMAILS` (o vaciar la lista) apaga sus órdenes aunque conserve un permiso guardado;
- la aprobación en la app de belo y el preview→confirm no cambian.
"""

from __future__ import annotations

from decimal import Decimal
from datetime import timedelta

import pytest

from apoyo.belo_write.cipher import WriteTokenCipher
from apoyo.domain import WalletCapabilities as W
from apoyo.vault_moves.link import import_write_link

from .helpers import new_space
from .test_swaps import BAND
from .test_transferencias import SCOPE, World, real_world
from .vault_helpers import WRITE_KEY

TOKEN_A = "tok-escritura-SECRETO"            # el que `real_world` guarda para el primer espacio
TOKEN_B = "tok-escritura-DE-B"
SWAP_SCOPE = "account:read transactions:read swaps:execute"


async def add_space(w: World, token: str = TOKEN_B, scope: str | None = SCOPE, email: str | None = "bea@ejemplo.com") -> World:
    """Otra cuenta owner con su lectura vinculada, su email verificado y (si `scope`) su PROPIO permiso de escritura."""
    from .test_belo_real import link

    sid = await new_space(w.c, kind="owner")
    link(w.c, sid)
    if email:
        w.c.belo_link.note_login(sid, email, True)
    if scope is not None:
        import_write_link(w.c.transfers._link._store, WriteTokenCipher(WRITE_KEY), sid,
                          {"access_token": token, "expires_in": 3600, "scope": scope}, w.clock(), discovery=True)
    await w.c.pipeline.observer.sync(sid, fresh=True)
    return World(w.c, w.belo, w.llm, sid, w.clock)


@pytest.fixture
async def abierto(settings, clock, prices, tmp_path):
    prices.bands["USDT/PERt"] = BAND
    return await real_world(settings, clock, prices, tmp_path, enabled=True, swap=True, space="", scope=SCOPE + " swaps:execute")


# ------------------------------------------------------------------ abierto: quién puede operar
async def test_con_la_variable_de_espacio_vacia_cualquier_espacio_con_su_permiso_opera_y_sin_permiso_no(abierto):
    a = abierto
    b = await add_space(a)
    sin_permiso = await add_space(a, scope=None)
    assert a.c.transfers.can_transfer(a.sid) and a.c.transfers.can_transfer(b.sid)
    assert not a.c.transfers.can_transfer(sin_permiso.sid) and W.TRANSFER not in a.c.capabilities(sin_permiso.sid)
    assert not a.c.transfers.can_transfer("") and not a.c.transfers.can_transfer("espacio-inventado")


async def test_el_asterisco_y_el_vacio_son_lo_mismo(settings, clock, prices, tmp_path):
    w = await real_world(settings, clock, prices, tmp_path, enabled=True, space="*")
    assert w.c.transfers.can_transfer(w.sid) and (await add_space(w)).sid != w.sid


async def test_si_la_variable_fija_un_espacio_manda_y_los_demas_no_operan_aunque_tengan_permiso(settings, clock, prices, tmp_path):
    w = await real_world(settings, clock, prices, tmp_path, enabled=True)             # fijado al primer espacio
    otro = await add_space(w)
    assert w.c.transfers.can_transfer(w.sid) and not w.c.transfers.can_transfer(otro.sid)
    assert W.TRANSFER not in w.c.capabilities(otro.sid)
    out = await otro.order("Paga 1 dólar a Arjun")
    assert out.kind == "proposed" and w.belo.calls == []


async def test_con_la_bandera_apagada_un_espacio_abierto_no_enciende_nada(settings, clock, prices, tmp_path):
    w = await real_world(settings, clock, prices, tmp_path, enabled=False, space="")   # nada encendido: aunque el espacio esté abierto
    assert w.c.transfers is None and not w.c.capabilities(w.sid) & {W.TRANSFER, W.SWAP}


# ------------------------------------------------------------------ cada espacio, su token
async def test_el_espacio_b_cotiza_y_confirma_con_su_token_y_nunca_con_el_de_a(abierto):
    a = abierto
    b = await add_space(a)
    oa = await a.order("Paga 1 dólar a Arjun")
    ob = await b.order("Paga 1 dólar a Arjun")
    assert oa.kind == ob.kind == "approval"
    assert a.belo.tokens == [TOKEN_A, TOKEN_B]                       # cada cotización con el token de quien la pide
    await a.approve(oa)
    await b.approve(ob)
    assert a.belo.tokens == [TOKEN_A, TOKEN_B, TOKEN_A, TOKEN_B]     # y cada confirmación, también
    assert a.belo.count("belo_confirm_transfer") == 2


async def test_el_espacio_b_sin_permiso_guardado_no_puede_operar_con_el_token_de_a(abierto):
    a = abierto
    b = await add_space(a, scope=None)
    out = await b.order("Paga 1 dólar a Arjun")
    assert out.kind == "proposed" and a.belo.calls == [] and a.belo.tokens == []
    out_a = await a.order("Paga 1 dólar a Arjun")
    assert out_a.kind == "approval" and a.belo.tokens == [TOKEN_A] and TOKEN_B not in a.belo.tokens


async def test_el_cliente_pide_el_token_del_espacio_de_la_orden_y_si_ese_espacio_no_tiene_no_hay_llamada(abierto):
    a = abierto
    b = await add_space(a, scope=None)
    quote = await a.c.transfers._client.preview(space_id=a.sid, address="arjun.designs", address_type="BELOTAG",
                                                amount=Decimal(1))
    assert quote is not None and a.belo.tokens == [TOKEN_A]
    from apoyo.belo_write.port import WriteNotSent

    with pytest.raises(WriteNotSent) as err:
        await a.c.transfers._client.preview(space_id=b.sid, address="arjun.designs", address_type="BELOTAG", amount=Decimal(1))
    assert err.value.code == "TRANSFER_LINK_MISSING" and a.belo.tokens == [TOKEN_A]


async def test_una_clave_de_idempotencia_de_otro_espacio_no_confirma_nada(abierto):
    a = abierto
    b = await add_space(a)
    oa = await a.order("Paga 1 dólar a Arjun")
    key = a.c.transfers._store.order_for_intent(oa.intent_id).idempotency_key
    receipt = await a.c.transfers.execute(b.sid, key)
    assert receipt.outcome == "failed" and receipt.error_code == "NO_QUOTE"
    assert a.belo.count("belo_confirm_transfer") == 0


async def test_un_token_vencido_de_un_espacio_apaga_solo_a_ese(abierto, clock):
    a = abierto
    b = await add_space(a)
    import_write_link(a.c.transfers._link._store, WriteTokenCipher(WRITE_KEY), b.sid,
                      {"access_token": TOKEN_B, "expires_in": 7200, "scope": SCOPE}, clock(), discovery=True)
    clock.now += timedelta(minutes=90)
    assert not a.c.transfers.can_transfer(a.sid) and a.c.transfers.can_transfer(b.sid)       # A vence a la hora, B a las 2 h


# ------------------------------------------------------------------ topes por espacio
async def test_el_tope_del_dia_es_de_cada_espacio_y_lo_gastado_en_uno_no_consume_el_de_otro(abierto):
    a = abierto
    b = await add_space(a)
    oa = await a.order("Paga 1 dólar a Arjun")
    await a.approve(oa)                                              # A gasta su dólar del día
    assert a.c.transfers._store.spent_minor(a.sid, a.clock()) == 100 and a.c.transfers._store.spent_minor(b.sid, a.clock()) == 0
    otra_a = await a.order("Paga 0.01 dólares a Arjun", amount="0.01")
    assert otra_a.kind == "blocked" and "al día" in otra_a.text      # A ya no puede ni un centavo...
    ob = await b.order("Paga 1 dólar a Arjun")
    assert ob.kind == "approval", ob.text                            # ...y B conserva el suyo entero
    await b.approve(ob)
    assert a.belo.count("belo_confirm_transfer") == 2
    otra_b = await b.order("Paga 0.01 dólares a Arjun", amount="0.01")
    assert otra_b.kind == "blocked"                                  # el de B también es 1 USDT: lo mismo que hoy


async def test_el_tope_por_operacion_sigue_siendo_1_usdt_en_cualquier_espacio(abierto):
    b = await add_space(abierto)
    out = await b.order("Paga 1.01 dólares a Arjun", amount="1.01")
    assert out.kind == "blocked" and "máximo 1.00 USDT por operación" in out.text and abierto.belo.calls == []


async def test_el_tope_del_cambio_es_de_cada_espacio_y_no_lo_consume_una_transferencia(abierto):
    a = abierto
    b = await add_space(a)
    swap = await a.c.orders.handle(a.sid, "Pasa 1 USDT a soles")
    assert swap.kind == "approval", swap.text
    await a.approve(swap)
    again = await a.c.orders.handle(a.sid, "Pasa 0.01 USDT a soles")
    assert again.kind == "blocked"                                    # el cambio de A gastó el tope de cambios de A
    assert (await a.order("Paga 0.01 dólares a Arjun", amount="0.01")).kind == "approval"     # una transferencia no cuenta ahí
    ok = await b.order("Paga 1 dólar a Arjun")
    assert ok.kind == "approval"                                      # el de B, intacto


async def test_el_cupo_se_libera_solo_para_quien_lo_gasto(abierto, clock):
    a = abierto
    b = await add_space(a)
    for w in (a, b):
        await w.approve(await w.order("Paga 1 dólar a Arjun"))
    clock.now += timedelta(minutes=30)
    assert (await a.order("Paga 1 dólar a Arjun")).kind == "blocked"
    tx_a = next(iter(a.belo.txs))
    a.belo.reject(tx_a)                                              # el titular de A rechaza en belo: A recupera su cupo
    await a.c.transfers.poll_open()
    assert (await a.order("Paga 1 dólar a Arjun")).kind == "approval"
    assert (await b.order("Paga 1 dólar a Arjun")).kind == "blocked"     # B sigue gastado


# ------------------------------------------------------------------ la lista de emails sigue mandando
async def test_quitar_a_una_cuenta_de_la_lista_apaga_sus_ordenes_aunque_conserve_su_permiso(abierto):
    a = abierto
    b = await add_space(a)
    a.c.belo_link.note_login(b.sid, "bea@ejemplo.com", False)         # su último ingreso no trae el email verificado
    assert not a.c.transfers.can_transfer(b.sid) and a.c.transfers.can_transfer(a.sid)
    assert (await b.order("Paga 1 dólar a Arjun")).kind == "proposed"


async def test_vaciar_la_lista_apaga_a_todos_de_inmediato(abierto):
    a = abierto
    b = await add_space(a)
    a.c.belo_link._write_open_to_all = False                          # BELO_WRITE_ALLOWED_EMAILS dejó de ser `*`
    assert not a.c.transfers.can_transfer(a.sid) and not a.c.transfers.can_transfer(b.sid)
    assert a.c.capabilities(a.sid) & {W.TRANSFER, W.SWAP} == set()
    assert (await a.order("Paga 1 dólar a Arjun")).kind == "proposed" and a.belo.calls == []


async def test_una_lista_de_emails_deja_operar_solo_a_los_de_la_lista(abierto):
    from apoyo.belo.mcp_link import email_hash

    a = abierto
    b = await add_space(a)
    salt = a.c.settings.session_salt
    a.c.belo_link._write_open_to_all = False
    a.c.belo_link._write_allowed = frozenset({email_hash("bea@ejemplo.com", salt)})
    assert a.c.transfers.can_transfer(b.sid) and not a.c.transfers.can_transfer(a.sid)


# ------------------------------------------------------------------ aprobación y sondeo
async def test_cada_orden_sigue_esperando_la_aprobacion_en_la_app_de_belo_y_el_sondeo_cierra_todos_los_espacios(abierto):
    a = abierto
    b = await add_space(a)
    oa, ob = await a.order("Paga 0.50 dólares a Arjun", amount="0.5"), await b.order("Paga 0.50 dólares a Arjun", amount="0.5")
    await a.approve(oa)
    await b.approve(ob)
    assert a.intent(oa) == a.intent(ob) == "unknown"                  # confirmado en Elo, pero belo espera al titular
    assert a.c.transfers._store.open_space_ids() == sorted([a.sid, b.sid])
    for tx in list(a.belo.txs):
        a.belo.approve(tx)
        a.belo.settle(tx)
    assert await a.c.transfers.poll_open() == 2
    assert a.intent(oa) == a.intent(ob) == "executed" and a.c.transfers._store.open_space_ids() == []


async def test_un_confirm_lento_de_un_espacio_no_frena_a_los_demas(abierto):
    a = abierto
    b = await add_space(a)
    assert a.c.transfers._space_lock(a.sid) is not a.c.transfers._space_lock(b.sid)
    assert a.c.transfers._space_lock(a.sid) is a.c.transfers._space_lock(a.sid)
    ob = await b.order("Paga 1 dólar a Arjun")
    lock = a.c.transfers._space_lock(a.sid)
    await lock.acquire()                                              # A tiene un confirm en el aire
    try:
        await b.approve(ob)
    finally:
        lock.release()
    assert a.belo.count("belo_confirm_transfer") == 1 and b.intent(ob) == "unknown"
