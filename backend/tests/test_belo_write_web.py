"""«Permitir que Elo opere»: el permiso de escritura de belo concedido desde la web (modo pegar), aparte del de lectura.

OAuth y MCP van simulados. Se vigila: la compuerta (modo pegar, lista de emails no vacía, vínculo de lectura, función encendida
para ese espacio), el scope mínimo (el subconjunto encendido), que se rechace todo permiso de más o sin el que habilita la
función, que el `state` sea de escritura, de esta sesión, de 5 minutos y de un solo uso, que el token vaya cifrado al vínculo de
escritura sin tocar el de lectura, la revocación y que nada secreto llegue a un log ni a una respuesta.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import replace
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from apoyo.app import create_app
from apoyo.belo_write.cipher import WriteTokenCipher
from apoyo.domain import WalletCapabilities as W
from apoyo.vault_moves.store import MovesStore

from .conftest import ORIGIN, Api
from .test_belo_link import ACCESS, KEY, REFRESH, FakeOAuthServer, FakeReader
from .test_f17_auth import FakeIdentity, as_api, login, tok
from .vault_helpers import WRITE_KEY

BACK = "http://127.0.0.1:8765/callback"
EMAIL = "lu@example.com"
FIVE = "account:read transactions:read transfers:read transfers:initiate swaps:execute"
WRITE_ACCESS = "write-access-SECRETO-77"
WRITE_REFRESH = "write-refresh-SECRETO-78"


def write_body(scope: str | None = FIVE, **extra) -> dict:
    body = {"access_token": WRITE_ACCESS, "refresh_token": WRITE_REFRESH, "expires_in": 3600, **extra}
    if scope is not None:
        body["scope"] = scope
    return body


def make(settings, clock, prices, tmp_path, *, transfers=True, swaps=True, emails=(EMAIL,), paste=True, oauth=None,
         write_emails=None, space="x", reader=None, **extra):
    oauth = oauth or FakeOAuthServer()
    s = replace(settings, belo_token_key=KEY, belo_link_db_path=str(tmp_path / "l.sqlite"), loopback_paste_enabled=paste,
                loopback_paste_allowed_emails=emails, belo_write_allowed_emails=write_emails,
                belo_write_token_key=WRITE_KEY,
                belo_moves_db_path=str(tmp_path / "moves.sqlite"), orders_transfer_db_path=str(tmp_path / "t.sqlite"),
                orders_transfer_enabled=transfers, orders_transfer_space_id=space if transfers else "",
                orders_swap_enabled=swaps, orders_swap_space_id=space if swaps else "", **extra)
    app = create_app(s, clock=clock, prices=prices, id_verifier=FakeIdentity(), belo_mcp_reader=reader or FakeReader(),
                     belo_http_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(oauth)),
                     transfer_clock=clock)
    return TestClient(app, base_url=ORIGIN), app.state.container, oauth


def bind(c, transfers=True, swaps=True) -> str:
    """El id del espacio nace al iniciar sesión: se ata a lo encendido (lo que en producción fija el entorno)."""
    sid = c.ledger.space_of_owner("uid-lucia")["id"]
    if c.write_access is not None:
        c.write_access._settings = replace(c.write_access._settings, orders_transfer_space_id=sid if transfers else "",
                                           orders_swap_space_id=sid if swaps else "")
    if c.transfers is not None:
        c.transfers._transfer_space, c.transfers._swap_space = (sid if transfers else ""), (sid if swaps else "")
    return sid


def login_as(client, email=EMAIL, verified=True, uid="uid-lucia") -> Api:
    return as_api(client, login(client, tok(uid=uid, email=email, verified=verified)).json())


def back_url(state: str, code: str = "code-W", base: str = BACK, **extra) -> str:
    return f"{base}?{urlencode({'code': code, 'state': state, **extra})}"


def read_connect(api: Api, oauth: FakeOAuthServer) -> None:
    q = {k: v[0] for k, v in parse_qs(urlparse(api.get("/belo/connect").json()["url"]).query).items()}
    assert api.post("/belo/paste", {"url": back_url(q["state"], "code-R")}).status_code == 200


def query(url: str) -> dict:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


@pytest.fixture
def world(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path)
    with client:
        api = login_as(client)
        sid = bind(c)
        read_connect(api, oauth)
        yield api, c, oauth, sid, tmp_path


def begin(api: Api) -> dict:
    r = api.get("/belo/write/connect")
    assert r.status_code == 200, r.text
    return query(r.json()["url"])


def stored(tmp_path, sid) -> sqlite3.Row | None:
    conn = sqlite3.connect(tmp_path / "moves.sqlite")
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM write_link WHERE space_id=?", (sid,)).fetchone()
    finally:
        conn.close()


# ------------------------------------------------------------------ camino feliz y scope mínimo
def test_conectar_pide_el_scope_minimo_en_modo_pegar_con_un_state_de_escritura(world):
    api, c, oauth, sid, _ = world
    r = api.get("/belo/write/connect")
    q = query(r.json()["url"])
    assert r.status_code == 200 and r.json()["mode"] == "paste" and "set-cookie" not in r.headers
    assert q["scope"] == FIVE and q["redirect_uri"] == BACK and q["code_challenge_method"] == "S256"
    assert q["state"].startswith("w.") and "offline_access" not in q["scope"] and "pix" not in q["scope"]
    assert r.json()["scope"] == FIVE.split()
    reg = [b for m, u, b in oauth.calls if u.endswith("/oauth/register")][-1]
    assert reg["scope"] == FIVE and reg["redirect_uris"] == [BACK]
    assert c.belo_link.store.client_id(BACK) is not None                          # el de lectura sigue siendo otro registro


@pytest.mark.parametrize("transfers,swaps,expected", [
    (True, False, "account:read transactions:read transfers:read transfers:initiate"),
    (False, True, "account:read transactions:read swaps:execute"),
    (True, True, FIVE)])
def test_el_scope_es_el_subconjunto_que_esta_encendido(settings, clock, prices, tmp_path, transfers, swaps, expected):
    client, c, oauth = make(settings, clock, prices, tmp_path, transfers=transfers, swaps=swaps)
    with client:
        api = login_as(client)
        bind(c, transfers, swaps)
        read_connect(api, oauth)
        assert begin(api)["scope"] == expected
        st = api.get("/belo/write/status").json()
        assert st["wanted"] == expected.split() and st["enabled"] == {"transfers": transfers, "swaps": swaps}


def test_pegar_la_vuelta_guarda_el_token_cifrado_en_el_vinculo_de_escritura_y_declara_las_capacidades(world, caplog):
    api, c, oauth, sid, tmp_path = world
    caplog.set_level(logging.DEBUG)
    q = begin(api)
    oauth.token_body = write_body()
    assert W.TRANSFER not in c.capabilities(sid)
    r = api.post("/belo/write/paste", {"url": back_url(q["state"])})
    assert r.status_code == 200 and r.json()["linked"] is True and sorted(r.json()["scope"]) == sorted(FIVE.split())
    row = stored(tmp_path, sid)
    assert row is not None and sorted(row["scope"].split()) == sorted(FIVE.split())
    cipher = WriteTokenCipher(WRITE_KEY)
    blob = cipher.decrypt(row["tokens_enc"])
    assert blob["access_token"] == WRITE_ACCESS and set(blob) == {"access_token", "expires_at"}      # sin refresh token
    token_call = [b for m, u, b in oauth.calls if u.endswith("/oauth/token")][-1]
    assert token_call["code"] == ["code-W"] and token_call["redirect_uri"] == [BACK]
    assert W.TRANSFER in c.capabilities(sid) and W.SWAP in c.capabilities(sid)
    for path in (tmp_path / "moves.sqlite", tmp_path / "l.sqlite"):
        raw = b"".join(p.read_bytes() for p in path.parent.glob(path.name + "*"))
        assert WRITE_ACCESS.encode() not in raw and WRITE_REFRESH.encode() not in raw
    for needle in (WRITE_ACCESS, WRITE_REFRESH, "code-W", q["state"], "127.0.0.1:8765"):
        assert needle not in caplog.text and needle not in r.text, needle
    assert "belo_write_linked" in caplog.text


def test_nunca_se_mezcla_con_el_vinculo_de_lectura(world):
    api, c, oauth, sid, tmp_path = world
    before = c.belo_link.store.tokens(sid)
    q = begin(api)
    oauth.token_body = write_body()
    assert api.post("/belo/write/paste", {"url": back_url(q["state"])}).status_code == 200
    assert c.belo_link.store.tokens(sid) == before and before["access_token"] == ACCESS
    assert WRITE_ACCESS not in str(c.belo_link.store.tokens(sid))
    assert api.get("/belo/summary").json()["connected"] is True
    keys = {r[0] for r in sqlite3.connect(tmp_path / "l.sqlite").execute("SELECT redirect_uri FROM belo_oauth_client")}
    assert BACK in keys and any(k.startswith("write:") for k in keys)                      # clientes OAuth distintos


# ------------------------------------------------------------------ la compuerta
def test_sin_lista_de_emails_nadie_ve_el_permiso_de_escritura_aunque_la_lectura_este_abierta(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, emails=())
    with client:
        api = login_as(client)
        bind(c)
        read_connect(api, oauth)                                                       # la lectura sí está abierta a todos
        assert api.get("/belo/write/status").json()["available"] is False
        assert api.get("/belo/write/connect").status_code == 404
        assert api.post("/belo/write/paste", {"url": back_url("w.x")}).status_code == 404


def test_con_la_lectura_abierta_a_todos_la_escritura_es_solo_para_el_email_de_su_propia_lista(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, emails=(), write_emails=(EMAIL,))
    with client:
        api = login_as(client)
        bind(c)
        read_connect(api, oauth)
        assert api.get("/belo/write/status").json()["available"] is True
        assert api.get("/belo/write/connect").status_code == 200


def test_con_la_lectura_abierta_a_todos_un_email_fuera_de_la_lista_de_escritura_conecta_la_lectura_pero_no_ve_la_escritura(
        settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, emails=(), write_emails=(EMAIL,))
    with client:
        api = login_as(client, email="jurado@example.com")
        bind(c)
        read_connect(api, oauth)                                                       # el jurado conecta la lectura...
        assert api.get("/belo/write/status").json()["available"] is False             # ...pero no ve la escritura
        assert api.get("/belo/write/connect").status_code == 404


def test_una_lista_de_escritura_definida_y_vacia_es_nadie_aunque_la_de_lectura_tenga_al_dueno(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, emails=(EMAIL,), write_emails=())
    with client:
        api = login_as(client)
        bind(c)
        read_connect(api, oauth)
        assert api.get("/belo/write/status").json()["available"] is False
        assert api.get("/belo/write/connect").status_code == 404


def test_la_lista_de_lectura_ya_no_da_permiso_de_escritura_si_la_de_escritura_nombra_a_otro(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, emails=(EMAIL,), write_emails=("otra@example.com",))
    with client:
        api = login_as(client)
        bind(c)
        read_connect(api, oauth)
        assert api.get("/belo/write/connect").status_code == 404


def test_sin_la_variable_nueva_la_escritura_toma_la_lista_de_lectura(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, emails=(EMAIL,), write_emails=None)
    with client:
        api = login_as(client)
        bind(c)
        read_connect(api, oauth)
        assert api.get("/belo/write/status").json()["available"] is True
        assert api.get("/belo/write/connect").status_code == 200


@pytest.mark.parametrize("email,verified", [("otra@example.com", True), (EMAIL, False)])
def test_un_email_fuera_de_la_lista_o_sin_verificar_no_pasa(settings, clock, prices, tmp_path, email, verified):
    client, c, oauth = make(settings, clock, prices, tmp_path, emails=(EMAIL, "otra-lista@example.com"))
    with client:
        api = login_as(client, email=email, verified=verified)
        sid = bind(c)
        assert api.get("/belo/write/status").json()["available"] is False
        assert api.get("/belo/write/connect").status_code == 404
        assert stored(tmp_path, sid) is None


def test_sin_vinculo_de_lectura_no_se_ofrece(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path)
    with client:
        api = login_as(client)
        bind(c)
        assert api.get("/belo/write/status").json()["available"] is False
        assert api.get("/belo/write/connect").status_code == 404


def test_sin_transferencias_ni_cambios_encendidos_no_hay_nada_que_permitir(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, transfers=False, swaps=False)
    with client:
        api = login_as(client)
        read_connect(api, oauth)
        assert c.write_access is None
        for call in (api.get("/belo/write/status"), api.get("/belo/write/connect"),
                     api.post("/belo/write/paste", {"url": back_url("w.x")}), api.post("/belo/write/revoke", {})):
            assert call.status_code == 404


def test_el_espacio_debe_ser_el_habilitado(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path)                           # los espacios habilitados son «x»
    with client:
        api = login_as(client)
        read_connect(api, oauth)
        assert api.get("/belo/write/status").json()["available"] is False and api.get("/belo/write/connect").status_code == 404


def test_sin_modo_pegar_no_existe(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, paste=False)
    with client:
        api = login_as(client)
        bind(c)
        assert api.get("/belo/write/status").json()["available"] is False
        assert api.get("/belo/write/connect").status_code == 404


def test_la_demo_no_tiene_estas_rutas(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path)
    with client:
        assert client.post("/api/v1/session", headers={"Origin": ORIGIN}).status_code == 200
        assert client.get("/api/v1/belo/write/status").status_code == 404
        assert client.get("/api/v1/belo/write/connect").status_code == 404


def test_sin_sesion_y_sin_csrf_no_se_puede(world, settings):
    api, c, oauth, sid, _ = world
    q = begin(api)
    bare = TestClient(api.client.app, base_url=ORIGIN)
    with bare:
        assert bare.get("/api/v1/belo/write/connect").status_code == 401
        assert bare.post("/api/v1/belo/write/paste", json={"url": back_url(q["state"])},
                         headers={"Origin": ORIGIN}).status_code == 401
    no_csrf = api.client.post("/api/v1/belo/write/paste", json={"url": back_url(q["state"])}, headers={"Origin": ORIGIN})
    assert no_csrf.status_code in (401, 403)
    assert api.client.post("/api/v1/belo/write/revoke", json={}, headers={"Origin": ORIGIN}).status_code in (401, 403)


def test_el_limite_de_frecuencia_corta_el_abuso(world):
    api, *_ = world
    codes = [api.get("/belo/write/connect").status_code for _ in range(12)]
    assert codes[:10] == [200] * 10 and 429 in codes[10:]


# ------------------------------------------------------------------ scope de más o de menos
@pytest.mark.parametrize("granted", [
    FIVE + " pix:write", FIVE + " offline_access", FIVE + " vaults:write", FIVE + " contacts:read",
    "account:read transactions:read transfers:read transfers:initiate",         # falta el de cambiar
    "account:read transactions:read swaps:execute",                              # falta el de transferir
    "account:read", "pix:write swaps:execute transfers:initiate", None])
def test_un_permiso_de_mas_o_de_menos_se_rechaza_y_no_se_guarda_nada(world, caplog, granted):
    api, c, oauth, sid, tmp_path = world
    caplog.set_level(logging.DEBUG)
    q = begin(api)
    oauth.token_body = write_body(granted)
    r = api.post("/belo/write/paste", {"url": back_url(q["state"])})
    assert r.status_code == 400 and r.json()["error"]["code"] == "BELO_WRITE_SCOPE_REJECTED"
    assert stored(tmp_path, sid) is None and W.TRANSFER not in c.capabilities(sid)
    assert WRITE_ACCESS not in caplog.text and WRITE_ACCESS not in r.text and "pix:write" not in r.text
    events = MovesStore(str(tmp_path / "moves.sqlite")).link_events(sid)
    assert [e["kind"] for e in events] in (["scope_rejected"], [])                # sin scope: se rechaza sin evento


def test_con_solo_transferencias_encendidas_swaps_execute_es_un_permiso_de_mas(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, swaps=False)
    with client:
        api = login_as(client)
        sid = bind(c, True, False)
        read_connect(api, oauth)
        q = begin(api)
        oauth.token_body = write_body(FIVE)
        assert api.post("/belo/write/paste", {"url": back_url(q["state"])}).status_code == 400
        assert stored(tmp_path, sid) is None


# ------------------------------------------------------------------ el state
def test_un_state_de_otra_sesion_no_sirve_y_no_se_gasta(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, emails=(EMAIL, "otra@example.com"))
    with client:
        a = login_as(client)
        sid = bind(c)
        read_connect(a, oauth)
        qa = begin(a)
        oauth.token_body = write_body()
        b = login_as(client, email="otra@example.com", uid="uid-otra")
        sid_b = c.ledger.space_of_owner("uid-otra")["id"]
        c.write_access._wanted = lambda space: (True, True)                         # dos espacios habilitados, solo en esta prueba
        read_connect(b, oauth)
        r = b.post("/belo/write/paste", {"url": back_url(qa["state"])})
        assert r.status_code == 400 and r.json()["error"]["code"] == "BELO_WRITE_STATE_INVALID"
        assert stored(tmp_path, sid_b) is None and stored(tmp_path, sid) is None
        again = login_as(client)                                                    # A vuelve y su state sigue vivo
        assert again.post("/belo/write/paste", {"url": back_url(qa["state"])}).status_code == 200
        assert stored(tmp_path, sid) is not None


def test_el_state_es_de_un_solo_uso(world):
    api, c, oauth, sid, _ = world
    q = begin(api)
    oauth.token_body = write_body()
    assert api.post("/belo/write/paste", {"url": back_url(q["state"])}).status_code == 200
    again = api.post("/belo/write/paste", {"url": back_url(q["state"])})
    assert again.status_code == 400 and again.json()["error"]["code"] == "BELO_WRITE_STATE_INVALID"


def test_el_state_vive_5_minutos(world, clock):
    api, c, oauth, sid, tmp_path = world
    q = begin(api)
    oauth.token_body = write_body()
    clock.advance(minutes=5, seconds=10)
    r = api.post("/belo/write/paste", {"url": back_url(q["state"])})
    assert r.status_code == 400 and r.json()["error"]["code"] == "BELO_WRITE_STATE_INVALID" and stored(tmp_path, sid) is None


def test_un_state_de_lectura_no_sirve_para_escribir_ni_al_reves(world):
    api, c, oauth, sid, tmp_path = world
    qr = {k: v[0] for k, v in parse_qs(urlparse(api.get("/belo/connect").json()["url"]).query).items()}
    assert not qr["state"].startswith("w.")
    oauth.token_body = write_body()
    r = api.post("/belo/write/paste", {"url": back_url(qr["state"])})
    assert r.status_code == 400 and r.json()["error"]["code"] == "BELO_WRITE_STATE_INVALID" and stored(tmp_path, sid) is None
    qw = begin(api)
    before = c.belo_link.store.tokens(sid)
    r = api.post("/belo/paste", {"url": back_url(qw["state"])})                    # la ruta de lectura con un state de escritura
    assert r.status_code == 400 and r.json()["error"]["code"] == "BELO_PASTE_STATE_INVALID"
    assert c.belo_link.store.tokens(sid) == before and stored(tmp_path, sid) is None


def test_el_callback_directo_tampoco_acepta_un_state_de_escritura(world):
    api, c, oauth, sid, _ = world
    q = begin(api)
    before = c.belo_link.store.tokens(sid)
    r = api.client.get("/api/v1/belo/callback", params={"code": "code-W", "state": q["state"]}, follow_redirects=False)
    assert r.status_code == 303 and "belo=write_error" in r.headers["location"] and c.belo_link.store.tokens(sid) == before


@pytest.mark.parametrize("pasted", ["https://evil.example/cb?code=c&state=w.x", "http://127.0.0.1:9999/callback?code=c&state=w.x",
                                    "http://127.0.0.1:8765/callback?state=w.x", "http://127.0.0.1:8765/callback?error=access_denied",
                                    "nada", ""])
def test_una_direccion_que_no_es_la_vuelta_de_belo_se_rechaza_con_codigo_estable(world, pasted):
    api, c, oauth, sid, tmp_path = world
    begin(api)
    r = api.post("/belo/write/paste", {"url": pasted})
    assert r.status_code == 400 and r.json()["error"]["code"].startswith("BELO_PASTE_") and stored(tmp_path, sid) is None
    assert not any(u.endswith("/oauth/token") and b.get("code") == ["c"] for m, u, b in oauth.calls)


def test_si_belo_no_acepta_el_code_responde_502_sin_secretos_y_el_state_se_gasta(world, caplog):
    api, c, oauth, sid, tmp_path = world
    caplog.set_level(logging.DEBUG)
    q = begin(api)
    oauth.token_status, oauth.token_body = 500, {"error": "server_error", "detail": WRITE_ACCESS}
    r = api.post("/belo/write/paste", {"url": back_url(q["state"], code="code-SECRETO-9")})
    assert r.status_code == 502 and r.json()["error"]["code"] == "BELO_WRITE_EXCHANGE_FAILED"
    for needle in ("code-SECRETO-9", q["state"], WRITE_ACCESS, "127.0.0.1:8765"):
        assert needle not in caplog.text and needle not in r.text, needle
    assert stored(tmp_path, sid) is None
    oauth.token_status, oauth.token_body = 200, write_body()
    assert api.post("/belo/write/paste", {"url": back_url(q["state"])}).status_code == 400


# ------------------------------------------------------------------ revocar
def test_revocar_borra_el_token_local_y_dice_como_quitarlo_en_belo(world, caplog):
    api, c, oauth, sid, tmp_path = world
    caplog.set_level(logging.DEBUG)
    q = begin(api)
    oauth.token_body = write_body()
    api.post("/belo/write/paste", {"url": back_url(q["state"])})
    assert stored(tmp_path, sid) is not None and W.TRANSFER in c.capabilities(sid)
    r = api.post("/belo/write/revoke", {})
    assert r.status_code == 200 and r.json()["linked"] is False and r.json()["had_token"] is True
    assert "revoca el acceso de «Elo»" in r.json()["also_in_belo"] and "aplicaciones conectadas" in r.json()["also_in_belo"]
    assert stored(tmp_path, sid) is None and W.TRANSFER not in c.capabilities(sid) and W.SWAP not in c.capabilities(sid)
    assert c.belo_link.is_connected(sid) and api.get("/belo/write/status").json()["linked"] is False   # la lectura sigue
    assert [e["kind"] for e in MovesStore(str(tmp_path / "moves.sqlite")).link_events(sid)] == ["linked", "unlinked"]
    again = api.post("/belo/write/revoke", {})
    assert again.status_code == 200 and again.json()["had_token"] is False
    assert WRITE_ACCESS not in caplog.text and WRITE_ACCESS not in r.text


def test_revocar_sigue_disponible_aunque_la_compuerta_de_conectar_ya_no_pase(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, emails=(EMAIL, "x@example.com"))
    with client:
        api = login_as(client)
        sid = bind(c)
        read_connect(api, oauth)
        q = begin(api)
        oauth.token_body = write_body()
        api.post("/belo/write/paste", {"url": back_url(q["state"])})
        api2 = login_as(client, email="cambiado@example.com")                         # ya no está en la lista
        assert api2.get("/belo/write/connect").status_code == 404
        assert api2.post("/belo/write/revoke", {}).json()["had_token"] is True and stored(tmp_path, sid) is None


def test_el_estado_nunca_trae_tokens(world):
    api, c, oauth, sid, _ = world
    q = begin(api)
    oauth.token_body = write_body()
    api.post("/belo/write/paste", {"url": back_url(q["state"])})
    st = api.get("/belo/write/status")
    assert st.json()["linked"] is True and st.json()["available"] is True and sorted(st.json()["scope"]) == sorted(FIVE.split())
    assert WRITE_ACCESS not in st.text and WRITE_REFRESH not in st.text and "access_token" not in st.text


# ------------------------------------------------------------------ KRATOS B1 y M2
def test_desconectar_la_lectura_tambien_revoca_el_permiso_de_escritura(world, caplog):
    api, c, oauth, sid, tmp_path = world
    caplog.set_level(logging.DEBUG)
    q = begin(api)
    oauth.token_body = write_body()
    api.post("/belo/write/paste", {"url": back_url(q["state"])})
    assert stored(tmp_path, sid) is not None and W.TRANSFER in c.capabilities(sid)
    r = api.post("/belo/disconnect", {})
    assert r.status_code == 200 and r.json() == {"connected": False, "write_revoked": True}
    assert stored(tmp_path, sid) is None and not c.belo_link.is_connected(sid)
    assert not c.transfers.can_transfer(sid) and not c.transfers.can_swap(sid)
    assert [e["kind"] for e in MovesStore(str(tmp_path / "moves.sqlite")).link_events(sid)] == ["linked", "unlinked"]
    assert WRITE_ACCESS not in caplog.text and WRITE_ACCESS not in r.text


def test_desconectar_sin_permiso_de_escritura_dice_que_no_habia_nada_que_revocar(world):
    api, c, oauth, sid, tmp_path = world
    assert api.post("/belo/disconnect", {}).json() == {"connected": False}


def test_con_el_permiso_de_escritura_pero_sin_lectura_el_servicio_no_opera(world):
    api, c, oauth, sid, tmp_path = world
    q = begin(api)
    oauth.token_body = write_body()
    api.post("/belo/write/paste", {"url": back_url(q["state"])})
    c.belo_link.disconnect(sid)                                  # la lectura se pierde por otra vía (p. ej. el refresh falló)
    assert stored(tmp_path, sid) is not None                      # el token sigue ahí, pero no sirve
    assert not c.transfers.can_transfer(sid) and not c.transfers.can_swap(sid)
    st = api.get("/belo/write/status").json()
    assert st["linked"] is True and st["available"] is False       # la tarjeta puede ofrecer quitarlo
    assert api.post("/belo/write/revoke", {}).json()["had_token"] is True


def test_revocar_dice_que_se_rechace_en_belo_lo_que_espere_aprobacion(world):
    api, c, oauth, sid, tmp_path = world
    r = api.post("/belo/write/revoke", {})
    assert "Si tienes algo esperando tu aprobación en belo, recházalo allí." in r.json()["also_in_belo"]
