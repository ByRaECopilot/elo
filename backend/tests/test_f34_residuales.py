"""F-34, residuales de la verificación:

- M4: el permiso de escritura solo se guarda si la cuenta de belo que lo aprobó es la del vínculo de lectura (fail-closed).
  belo no expone una identidad: se compara una huella de saldos y movimientos recientes.
- M1: con cliente fijo, un token de LECTURA cuyo permiso excede el de lectura no se guarda ni se renueva.
- M2: el cliente fijo solo manda en el redirect directo; en modo pegar se registra solo (DCR).
- M6: con espacios abiertos, la lista de escritura no se hereda de la de lectura.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from apoyo.belo.mcp_link import SCOPE, BeloOAuth, LinkStore, TokenCipher, ToolFailure, _no_movements, _same_account
from apoyo.config import Settings
from apoyo.domain import WalletCapabilities as W

from .test_belo_link import BALANCES, KEY, TXS, FakeOAuthServer, FakeReader
from .test_belo_write_web import (EMAIL, WRITE_ACCESS, back_url, begin, login_as, make, query, read_connect, stored,
                                  write_body)
from .test_f34_modos import CALLBACK, begin_redirect, callback, read_connect_any

OTHER_BALANCES = [{"currency": "USDT", "available": "7.5"}, {"currency": "ARS", "available": "10"}]
OTHER_TXS = {"transactions": [{"id": f"x{i}", "createdAt": "2026-11-20T10:00:00Z", "type": "deposit", "amount": "1",
                               "currency": "USD", "description": "otro"} for i in range(12)]}
BAL = "belo_get_balances"
TX = "belo_list_transactions"
MISMATCH = "BELO_WRITE_ACCOUNT_MISMATCH"


def other_account(reader: FakeReader, token: str = WRITE_ACCESS, **over) -> None:
    reader.by_token[token] = {**reader.payloads, BAL: OTHER_BALANCES, TX: OTHER_TXS, **over}


def paste_world(settings, clock, prices, tmp_path, reader, **kw):
    client, c, oauth = make(settings, clock, prices, tmp_path, paste=True, emails=(), write_emails=("*",), space="",
                            reader=reader, **kw)
    return client, c, oauth


# ------------------------------------------------------------------ M4: la misma cuenta de belo, en modo pegar
def test_la_misma_cuenta_de_belo_guarda_el_permiso_y_el_token_de_escritura_solo_lee_saldos_y_movimientos(
        settings, clock, prices, tmp_path):
    reader = FakeReader()
    client, c, oauth = paste_world(settings, clock, prices, tmp_path, reader)
    with client:
        api = login_as(client)
        sid = c.ledger.space_of_owner("uid-lucia")["id"]
        read_connect(api, oauth)
        oauth.token_body = write_body()
        reader.calls.clear()
        r = api.post("/belo/write/paste", {"url": back_url(begin(api)["state"])})
        assert r.status_code == 200 and stored(tmp_path, sid) is not None
        assert WRITE_ACCESS in reader.tokens and {n for n, _ in reader.calls} == {BAL, TX}      # solo esas dos lecturas


@pytest.mark.parametrize("cambia", [
    {BAL: OTHER_BALANCES},                                    # mismos movimientos, otros saldos
    {TX: OTHER_TXS},                                          # mismos saldos, otros movimientos
    {BAL: OTHER_BALANCES, TX: OTHER_TXS},                     # otra cuenta
    {TX: {"transactions": []}},                               # sin movimientos: no hay con qué comparar
    {BAL: ToolFailure()}, {TX: ToolFailure(denied=True)},     # belo no deja leer con ese token
], ids=["saldos", "movimientos", "otra-cuenta", "sin-movimientos", "balances-falla", "movimientos-denegados"])
def test_si_la_cuenta_difiere_o_no_se_puede_comprobar_no_se_guarda_nada(settings, clock, prices, tmp_path, cambia, caplog):
    caplog.set_level(logging.DEBUG)
    reader = FakeReader()
    client, c, oauth = paste_world(settings, clock, prices, tmp_path, reader)
    with client:
        api = login_as(client)
        sid = c.ledger.space_of_owner("uid-lucia")["id"]
        read_connect(api, oauth)
        reader.by_token[WRITE_ACCESS] = {**reader.payloads, **cambia}
        oauth.token_body = write_body()
        q = begin(api)
        r = api.post("/belo/write/paste", {"url": back_url(q["state"])})
        assert r.status_code == 400 and r.json()["error"]["code"] == MISMATCH
        assert "misma cuenta" in r.json()["error"]["message"] and stored(tmp_path, sid) is None
        assert W.TRANSFER not in c.capabilities(sid) and W.SWAP not in c.capabilities(sid)
        for secreto in (WRITE_ACCESS, "code-W", q["state"]):
            assert secreto not in caplog.text and secreto not in r.text
        again = api.post("/belo/write/paste", {"url": back_url(q["state"])})            # el state ya se gastó
        assert again.json()["error"]["code"] == "BELO_WRITE_STATE_INVALID"


def test_si_el_token_de_escritura_no_se_puede_usar_para_leer_no_se_guarda_nada(settings, clock, prices, tmp_path):
    reader = FakeReader()
    client, c, oauth = paste_world(settings, clock, prices, tmp_path, reader)
    with client:
        api = login_as(client)
        sid = c.ledger.space_of_owner("uid-lucia")["id"]
        read_connect(api, oauth)
        oauth.token_body = write_body()
        q = begin(api)
        reader.fail_open, reader.fail_open_times = RuntimeError("belo caído"), 0
        r = api.post("/belo/write/paste", {"url": back_url(q["state"])})
        assert r.status_code == 400 and r.json()["error"]["code"] == MISMATCH and stored(tmp_path, sid) is None


def test_un_movimiento_nuevo_entre_las_dos_lecturas_no_rompe_la_comprobacion(settings, clock, prices, tmp_path):
    reader = FakeReader()
    client, c, oauth = paste_world(settings, clock, prices, tmp_path, reader)
    with client:
        api = login_as(client)
        sid = c.ledger.space_of_owner("uid-lucia")["id"]
        read_connect(api, oauth)
        nuevo = {"id": "t-nuevo", "createdAt": "2026-11-29T10:00:00Z", "type": "deposit", "amount": "1", "currency": "USD"}
        reader.by_token[WRITE_ACCESS] = {**reader.payloads, TX: {"transactions": [nuevo, *TXS["transactions"]]}}
        oauth.token_body = write_body()
        assert api.post("/belo/write/paste", {"url": back_url(begin(api)["state"])}).status_code == 200
        assert stored(tmp_path, sid) is not None


# ------------------------------------------------------------------ M4: el mismo control en modo redirect
def test_en_redirect_otra_cuenta_de_belo_no_guarda_el_permiso(settings, clock, prices, tmp_path):
    reader = FakeReader()
    client, c, oauth = make(settings, clock, prices, tmp_path, paste=False, emails=(), write_emails=("*",), space="",
                            reader=reader)
    with client:
        api = login_as(client)
        sid = c.ledger.space_of_owner("uid-lucia")["id"]
        read_connect_any(api, client, oauth, False)
        other_account(reader)
        oauth.token_body = write_body()
        _, q, nonce = begin_redirect(api)
        r = callback(client, q["state"], nonce)
        assert "write_error" in r.headers["location"] and stored(tmp_path, sid) is None
        assert W.TRANSFER not in c.capabilities(sid)


def test_en_redirect_la_misma_cuenta_si_se_guarda(settings, clock, prices, tmp_path):
    reader = FakeReader()
    client, c, oauth = make(settings, clock, prices, tmp_path, paste=False, emails=(), write_emails=("*",), space="",
                            reader=reader)
    with client:
        api = login_as(client)
        sid = c.ledger.space_of_owner("uid-lucia")["id"]
        read_connect_any(api, client, oauth, False)
        oauth.token_body = write_body()
        _, q, nonce = begin_redirect(api)
        assert "write_ok" in callback(client, q["state"], nonce).headers["location"] and stored(tmp_path, sid) is not None


# ------------------------------------------------------------------ M4: la huella, en sus fronteras
def _pair(bal, ids):
    return [bal, {"transactions": [{"id": i, "type": "deposit", "amount": "1", "currency": "USD"} for i in ids]}]


def test_la_huella_tolera_a_lo_sumo_un_movimiento_que_entra_y_otro_que_sale():
    base = [f"m{i}" for i in range(10)]
    assert _same_account(_pair(BALANCES, base), _pair(BALANCES, base))
    assert _same_account(_pair(BALANCES, base), _pair(BALANCES, ["nuevo", *base[:-1]]))        # diferencia simétrica = 2
    assert not _same_account(_pair(BALANCES, base), _pair(BALANCES, ["n1", "n2", *base[:-2]]))  # = 4
    assert not _same_account(_pair(BALANCES, base), _pair(BALANCES, [f"z{i}" for i in range(10)]))
    assert not _same_account(_pair(BALANCES, []), _pair(BALANCES, []))                          # sin movimientos: no se prueba nada
    assert not _same_account(_pair(BALANCES, ["a"]), _pair(OTHER_BALANCES, ["a"]))              # saldos distintos
    assert _same_account(_pair(BALANCES, ["a"]), _pair(BALANCES, ["a"]))
    assert not _same_account(_pair(BALANCES, ["a"]), _pair(BALANCES, ["b"]))
    assert not _same_account([BALANCES], [BALANCES])                                            # forma inesperada
    assert not _same_account(_pair("basura", ["a"]), _pair("basura", ["a"]))


# ------------------------------------------------------------------ M1: cliente fijo y permiso de lectura
def fixed_world(settings, clock, prices, tmp_path, **kw):
    return make(settings, clock, prices, tmp_path, paste=False, emails=(), write_emails=("*",), space="",
                belo_client_id="cliente-de-belo", **kw)


EXCESO = SCOPE + " transfers:initiate"


def test_con_cliente_fijo_un_token_de_lectura_con_permisos_de_mas_no_se_guarda(settings, clock, prices, tmp_path):
    client, c, oauth = fixed_world(settings, clock, prices, tmp_path)
    with client:
        api = login_as(client)
        sid = c.ledger.space_of_owner("uid-lucia")["id"]
        oauth.token_body = {"access_token": "a", "refresh_token": "r", "expires_in": 3600, "scope": EXCESO}
        r = api.get("/belo/connect")
        done = callback(client, query(r.json()["url"])["state"], r.cookies.get("elo_belo"), "code-R")
        assert "belo=error" in done.headers["location"] and c.belo_link.store.tokens(sid) is None


def test_con_cliente_fijo_un_token_de_lectura_dentro_del_permiso_si_se_guarda(settings, clock, prices, tmp_path):
    client, c, oauth = fixed_world(settings, clock, prices, tmp_path)
    with client:
        api = login_as(client)
        sid = c.ledger.space_of_owner("uid-lucia")["id"]
        oauth.token_body = {"access_token": "a", "refresh_token": "r", "expires_in": 3600,
                            "scope": "account:read transactions:read"}
        r = api.get("/belo/connect")
        done = callback(client, query(r.json()["url"])["state"], r.cookies.get("elo_belo"), "code-R")
        assert "belo=ok" in done.headers["location"] and c.belo_link.store.tokens(sid)["client_id"] == "cliente-de-belo"


def test_con_cliente_fijo_una_renovacion_con_permisos_de_mas_borra_el_vinculo(settings, clock, prices, tmp_path):
    client, c, oauth = fixed_world(settings, clock, prices, tmp_path, oauth=None)
    with client:
        api = login_as(client)
        sid = c.ledger.space_of_owner("uid-lucia")["id"]
        oauth.token_body = {"access_token": "a", "refresh_token": "r", "expires_in": 3600, "scope": SCOPE}
        r = api.get("/belo/connect")
        assert "belo=ok" in callback(client, query(r.json()["url"])["state"], r.cookies.get("elo_belo"), "code-R").headers["location"]
        oauth.token_body = {"access_token": "b", "refresh_token": "r2", "expires_in": 3600, "scope": EXCESO}
        clock.advance(hours=2)                                              # vence el token: la próxima lectura renueva
        body = api.get("/belo/summary").json()
        assert body == {"connected": False, "reauth": True} and c.belo_link.store.tokens(sid) is None


def test_sin_cliente_fijo_el_permiso_de_lectura_no_se_filtra_como_hoy(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, paste=False, emails=(), write_emails=("*",), space="")
    with client:
        api = login_as(client)
        sid = c.ledger.space_of_owner("uid-lucia")["id"]
        oauth.token_body = {"access_token": "a", "refresh_token": "r", "expires_in": 3600, "scope": EXCESO}
        r = api.get("/belo/connect")
        done = callback(client, query(r.json()["url"])["state"], r.cookies.get("elo_belo"), "code-R")
        assert "belo=ok" in done.headers["location"] and c.belo_link.store.tokens(sid) is not None


# ------------------------------------------------------------------ M2: el cliente fijo solo manda en el redirect directo
def test_en_modo_pegar_el_cliente_fijo_se_ignora_y_se_registra_solo(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, paste=True, emails=(), write_emails=("*",), space="",
                            belo_client_id="cliente-de-belo", belo_client_secret="secreto-de-belo")
    with client:
        api = login_as(client)
        sid = c.ledger.space_of_owner("uid-lucia")["id"]
        read_connect(api, oauth)
        assert oauth.count("/oauth/register") == 1
        assert "cliente-de-belo" not in str(c.belo_link.store.tokens(sid)) and c.belo_link.store.tokens(sid)["client_id"] == "cid-1"
        oauth.token_body = write_body()
        assert query(api.get("/belo/write/connect").json()["url"])["client_id"] == "cid-1"
        assert all("client_secret" not in form for _, u, form in oauth.calls if u.endswith("/oauth/token"))


def test_en_redirect_el_cliente_fijo_manda_y_no_hay_registro(settings, clock, prices, tmp_path):
    client, c, oauth = fixed_world(settings, clock, prices, tmp_path, belo_client_secret="secreto-de-belo")
    with client:
        api = login_as(client)
        sid = c.ledger.space_of_owner("uid-lucia")["id"]
        read_connect_any(api, client, oauth, False)
        assert oauth.count("/oauth/register") == 0 and c.belo_link.store.tokens(sid)["client_id"] == "cliente-de-belo"
        assert [f for _, u, f in oauth.calls if u.endswith("/oauth/token")][-1]["client_secret"] == ["secreto-de-belo"]


async def test_al_volver_a_modo_pegar_un_vinculo_hecho_con_el_cliente_fijo_se_sigue_renovando_con_su_secreto(tmp_path):
    server = FakeOAuthServer()
    store = LinkStore(str(tmp_path / "u.sqlite"), TokenCipher.build(KEY))
    oauth = BeloOAuth(store, lambda: datetime(2026, 11, 29, tzinfo=UTC),
                      lambda: httpx.AsyncClient(transport=httpx.MockTransport(server)),
                      fixed_client_id="cliente-de-belo", client_secret="secreto-de-belo", use_fixed_client=False)
    assert await oauth.client_id("http://127.0.0.1:8765/callback") == "cid-1" and server.count("/oauth/register") == 1
    await oauth.refresh("cliente-de-belo", "r1")
    assert [f for _, u, f in server.calls if u.endswith("/oauth/token")][-1]["client_secret"] == ["secreto-de-belo"]
    await oauth.refresh("cid-1", "r2")                                          # el cliente registrado solo no lleva secreto
    assert "client_secret" not in [f for _, u, f in server.calls if u.endswith("/oauth/token")][-1]


# ------------------------------------------------------------------ M6: sin herencia con espacios abiertos
@pytest.mark.parametrize("transfers,swaps,space,abierto", [
    (True, True, "", True), (True, False, "*", True), (False, True, "  ", True),
    (True, True, "un-id", False), (False, False, "", False)])
def test_cuando_hay_espacios_abiertos(transfers, swaps, space, abierto):
    s = Settings(app_env="dev", orders_transfer_enabled=transfers, orders_transfer_space_id=space,
                 orders_swap_enabled=swaps, orders_swap_space_id=space if swaps else "")
    assert s.orders_open_to_any_space is abierto


def test_con_espacios_abiertos_sin_variable_propia_la_lista_de_lectura_no_da_permiso_de_escritura(
        settings, clock, prices, tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    client, c, oauth = make(settings, clock, prices, tmp_path, paste=True, emails=(EMAIL,), write_emails=None, space="")
    with client:
        api = login_as(client)
        read_connect(api, oauth)                                       # la lectura sí está permitida a ese email
        assert api.get("/belo/write/status").json()["available"] is False
        assert api.get("/belo/write/connect").status_code == 404
        assert not c.belo_link.write_permitted(c.ledger.space_of_owner("uid-lucia")["id"])
    assert "BELO_WRITE_ALLOWED_EMAILS sin definir" in caplog.text


def test_con_un_espacio_fijo_la_herencia_sigue_como_hoy(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, paste=True, emails=(EMAIL,), write_emails=None, space="x")
    with client:
        api = login_as(client)
        read_connect(api, oauth)
        assert c.belo_link.write_permitted(c.ledger.space_of_owner("uid-lucia")["id"])


def test_con_espacios_abiertos_y_una_lista_definida_manda_la_definida(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, paste=True, emails=(), write_emails=(EMAIL,), space="")
    with client:
        api = login_as(client)
        read_connect(api, oauth)
        assert c.belo_link.write_permitted(c.ledger.space_of_owner("uid-lucia")["id"])


def test_una_cuenta_sin_movimientos_se_distingue_de_una_cuenta_distinta():
    assert _no_movements(_pair(BALANCES, []))                       # leída bien y vacía: el arreglo es un primer movimiento
    assert not _no_movements(_pair(BALANCES, ["a"]))
    assert not _no_movements([BALANCES, ToolFailure("x")])          # sin lectura no se afirma que esté vacía
