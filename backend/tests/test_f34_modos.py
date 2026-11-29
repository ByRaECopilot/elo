"""F-34: la escritura («Permitir que Elo opere») y la lectura funcionan igual en los dos modos de conexión, y la puerta de la
escritura depende de la lista de emails, no del modo.

- Pegar (`LOOPBACK_PASTE_ENABLED=1`): belo vuelve a una dirección loopback y la persona la pega.
- Redirect (`LOOPBACK_PASTE_ENABLED=0`): belo vuelve al dominio de Elo (`/api/v1/belo/callback`); un solo callback reparte por el
  prefijo del `state` (`w.` = escritura). La cookie de sesión es Strict y no viaja en esa vuelta: lo ata el `state` guardado y la cookie
  de este navegador, y la compuerta se vuelve a comprobar antes de canjear el code.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, UTC
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from apoyo.belo.mcp_link import BeloOAuth, LinkStore, TokenCipher
from apoyo.config import ConfigError, Settings
from apoyo.domain import WalletCapabilities as W

from .conftest import ORIGIN
from .test_belo_link import KEY, FakeOAuthServer
from .test_belo_write_web import (EMAIL, FIVE, WRITE_ACCESS, back_url, begin, login_as, make, query, read_connect, stored,
                                  write_body)

CALLBACK = f"{ORIGIN}/api/v1/belo/callback"
MODES = pytest.mark.parametrize("paste", [True, False], ids=["pegar", "redirect"])


def callback(client, state: str, nonce: str | None, code: str = "code-W", **extra):
    """La vuelta de belo: sin cookie de sesión (es Strict), solo con la cookie de este navegador si la hay."""
    saved = list(client.cookies.jar)
    client.cookies.clear()
    if nonce:
        client.cookies.set("elo_belo", nonce)
    try:
        return client.get("/api/v1/belo/callback", params={"code": code, "state": state, **extra}, follow_redirects=False)
    finally:
        client.cookies.clear()
        for cookie in saved:
            client.cookies.jar.set_cookie(cookie)


def read_connect_any(api, client, oauth, paste: bool) -> None:
    if paste:
        return read_connect(api, oauth)
    r = api.get("/belo/connect")
    assert r.json()["mode"] == "direct"
    q = query(r.json()["url"])
    done = callback(client, q["state"], r.cookies.get("elo_belo"), "code-R")
    assert done.status_code == 303 and "belo=ok" in done.headers["location"]


@pytest.fixture
def abierto(settings, clock, prices, tmp_path):
    """Escritura abierta a toda cuenta verificada (`*`), espacios abiertos, modo redirect."""
    client, c, oauth = make(settings, clock, prices, tmp_path, paste=False, emails=(), write_emails=("*",), space="")
    with client:
        api = login_as(client)
        sid = c.ledger.space_of_owner("uid-lucia")["id"]
        read_connect_any(api, client, oauth, False)
        yield api, client, c, oauth, sid, tmp_path


def begin_redirect(api):
    r = api.get("/belo/write/connect")
    assert r.status_code == 200, r.text
    return r, query(r.json()["url"]), r.cookies.get("elo_belo")


# ------------------------------------------------------------------ la puerta: lista de emails, no el modo
@MODES
def test_el_asterisco_abre_la_escritura_a_toda_cuenta_con_email_verificado(settings, clock, prices, tmp_path, paste):
    client, c, oauth = make(settings, clock, prices, tmp_path, paste=paste, emails=(), write_emails=("*",), space="")
    with client:
        api = login_as(client, email="otra.persona@example.com")
        read_connect_any(api, client, oauth, paste)
        assert api.get("/belo/write/status").json()["available"] is True
        r = api.get("/belo/write/connect")
        assert r.status_code == 200 and r.json()["mode"] == ("paste" if paste else "direct")


@MODES
def test_el_asterisco_no_abre_a_quien_no_tiene_email_verificado(settings, clock, prices, tmp_path, paste):
    client, c, oauth = make(settings, clock, prices, tmp_path, paste=paste, emails=(), write_emails=("*",), space="")
    with client:
        api = login_as(client, verified=False)
        read_connect_any(api, client, oauth, paste)
        assert api.get("/belo/write/status").json()["available"] is False
        assert api.get("/belo/write/connect").status_code == 404


@MODES
def test_la_lista_vacia_sigue_siendo_nadie(settings, clock, prices, tmp_path, paste):
    client, c, oauth = make(settings, clock, prices, tmp_path, paste=paste, emails=(), write_emails=(), space="")
    with client:
        api = login_as(client)
        read_connect_any(api, client, oauth, paste)
        assert api.get("/belo/write/status").json()["available"] is False
        assert api.get("/belo/write/connect").status_code == 404


@MODES
def test_la_lista_de_emails_sigue_igual(settings, clock, prices, tmp_path, paste):
    for email, expected in ((EMAIL, 200), ("fuera@example.com", 404)):
        client, c, oauth = make(settings, clock, prices, tmp_path / email[:3], paste=paste, emails=(),
                                write_emails=(EMAIL,), space="")
        with client:
            api = login_as(client, email=email)
            read_connect_any(api, client, oauth, paste)
            assert api.get("/belo/write/connect").status_code == expected


def test_un_asterisco_en_la_lista_de_lectura_no_abre_la_escritura(settings, clock, prices, tmp_path):
    client, c, oauth = make(settings, clock, prices, tmp_path, paste=False, emails=("*",), write_emails=None, space="")
    with client:
        api = login_as(client)
        read_connect_any(api, client, oauth, False)
        assert api.get("/belo/write/status").json()["available"] is False and api.get("/belo/write/connect").status_code == 404


def test_el_asterisco_mezclado_con_emails_no_arranca_y_solo_se_lee_como_variable_explicita():
    base = Settings(app_env="dev")
    for mezcla in (("*", "a@example.com"), ("a@example.com", "*")):
        with pytest.raises(ConfigError, match="BELO_WRITE_ALLOWED_EMAILS"):
            replace(base, belo_write_allowed_emails=mezcla).validate_for_startup()
    assert replace(base, belo_write_allowed_emails=("*",)).belo_write_open_to_all is True
    for no in (None, (), ("a@example.com",), ("*@example.com",)):
        assert replace(base, belo_write_allowed_emails=no).belo_write_open_to_all is False
    replace(base, belo_write_allowed_emails=("*",)).validate_for_startup()


def test_las_variables_se_leen_del_entorno(monkeypatch):
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("BELO_WRITE_ALLOWED_EMAILS", " * ")
    monkeypatch.setenv("BELO_CLIENT_ID", " cliente-fijo ")
    monkeypatch.setenv("BELO_CLIENT_SECRET", "secreto-de-belo")
    s = Settings.from_env()
    assert s.belo_write_open_to_all and s.belo_client_id == "cliente-fijo" and s.belo_client_secret == "secreto-de-belo"
    assert "secreto-de-belo" not in repr(s)
    monkeypatch.setenv("BELO_WRITE_ALLOWED_EMAILS", "")
    assert Settings.from_env().belo_write_allowed_emails == () and not Settings.from_env().belo_write_open_to_all
    monkeypatch.delenv("BELO_WRITE_ALLOWED_EMAILS")
    assert Settings.from_env().belo_write_allowed_emails is None


# ------------------------------------------------------------------ escritura en modo redirect
def test_conectar_en_redirect_pide_con_la_direccion_del_dominio_y_ata_el_navegador_con_su_cookie(abierto):
    api, client, c, oauth, sid, _ = abierto
    r, q, nonce = begin_redirect(api)
    assert r.json()["mode"] == "direct" and r.json()["scope"] == FIVE.split()
    assert q["redirect_uri"] == CALLBACK and q["scope"] == FIVE and q["state"].startswith("w.") and nonce
    assert q["code_challenge_method"] == "S256"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "max-age=600" in cookie
    reg = [b for m, u, b in oauth.calls if u.endswith("/oauth/register")][-1]
    assert reg["redirect_uris"] == [CALLBACK] and reg["scope"] == FIVE


def test_la_vuelta_en_redirect_guarda_el_permiso_sin_sesion_y_solo_con_el_state_y_la_cookie(abierto):
    api, client, c, oauth, sid, tmp_path = abierto
    _, q, nonce = begin_redirect(api)
    oauth.token_body = write_body()
    before = c.belo_link.store.tokens(sid)
    r = callback(client, q["state"], nonce)
    assert r.status_code == 303 and r.headers["location"] == "/?belo=write_ok#/panel"
    row = stored(tmp_path, sid)
    assert row is not None and sorted(row["scope"].split()) == sorted(FIVE.split())
    token_call = [b for m, u, b in oauth.calls if u.endswith("/oauth/token")][-1]
    assert token_call["redirect_uri"] == [CALLBACK] and token_call["code"] == ["code-W"]
    assert c.belo_link.store.tokens(sid) == before and WRITE_ACCESS not in str(before)      # la lectura, intacta
    assert W.TRANSFER in c.capabilities(sid) and W.SWAP in c.capabilities(sid)
    assert "elo_belo" in r.headers["set-cookie"] and "max-age=0" in r.headers["set-cookie"].lower()
    assert WRITE_ACCESS not in r.text and WRITE_ACCESS not in r.headers["location"]


def test_el_state_de_escritura_es_de_un_solo_uso(abierto):
    api, client, c, oauth, sid, tmp_path = abierto
    _, q, nonce = begin_redirect(api)
    oauth.token_body = write_body()
    assert "write_ok" in callback(client, q["state"], nonce).headers["location"]
    tokens_before = oauth.count("/oauth/token")
    again = callback(client, q["state"], nonce, code="otro-code")
    assert "write_error" in again.headers["location"] and oauth.count("/oauth/token") == tokens_before


def test_el_state_de_escritura_vence_a_los_5_minutos(abierto, clock):
    api, client, c, oauth, sid, tmp_path = abierto
    _, q, nonce = begin_redirect(api)
    oauth.token_body = write_body()
    clock.advance(minutes=5, seconds=10)
    tokens_before = oauth.count("/oauth/token")
    r = callback(client, q["state"], nonce)
    assert "write_error" in r.headers["location"] and stored(tmp_path, sid) is None and oauth.count("/oauth/token") == tokens_before


def test_sin_la_cookie_de_este_navegador_el_code_no_se_canjea(abierto):
    api, client, c, oauth, sid, tmp_path = abierto
    _, q, nonce = begin_redirect(api)
    oauth.token_body = write_body()
    tokens_before = oauth.count("/oauth/token")
    r = callback(client, q["state"], None)
    assert "write_error" in r.headers["location"] and stored(tmp_path, sid) is None and oauth.count("/oauth/token") == tokens_before


def test_con_la_cookie_de_otro_navegador_el_code_no_se_canjea_y_el_state_se_gasta(abierto):
    api, client, c, oauth, sid, tmp_path = abierto
    _, q, nonce = begin_redirect(api)
    oauth.token_body = write_body()
    tokens_before = oauth.count("/oauth/token")
    r = callback(client, q["state"], "otro-navegador")
    assert "write_error" in r.headers["location"] and stored(tmp_path, sid) is None and oauth.count("/oauth/token") == tokens_before
    assert "write_error" in callback(client, q["state"], nonce).headers["location"]          # ya no sirve ni con la cookie buena


@pytest.mark.parametrize("extra", [{"error": "access_denied"}, {"code": ""}])
def test_una_vuelta_con_error_o_sin_code_no_guarda_nada(abierto, extra):
    api, client, c, oauth, sid, tmp_path = abierto
    _, q, nonce = begin_redirect(api)
    oauth.token_body = write_body()
    r = callback(client, q["state"], nonce, **{"code": "code-W", **extra})
    assert "write_error" in r.headers["location"] and stored(tmp_path, sid) is None


def test_la_compuerta_se_vuelve_a_comprobar_en_la_vuelta_antes_de_canjear_el_code(abierto):
    api, client, c, oauth, sid, tmp_path = abierto
    _, q, nonce = begin_redirect(api)
    oauth.token_body = write_body()
    c.belo_link._write_open_to_all = False                       # mientras la persona aprobaba en belo, se cerró la puerta
    tokens_before = oauth.count("/oauth/token")
    r = callback(client, q["state"], nonce)
    assert "write_error" in r.headers["location"] and stored(tmp_path, sid) is None and oauth.count("/oauth/token") == tokens_before


def test_la_vuelta_no_guarda_un_permiso_distinto_del_que_se_pidio(abierto):
    api, client, c, oauth, sid, tmp_path = abierto
    _, q, nonce = begin_redirect(api)
    oauth.token_body = write_body(scope=FIVE + " pix:write")        # belo concede de más
    r = callback(client, q["state"], nonce)
    assert "write_error" in r.headers["location"] and stored(tmp_path, sid) is None
    assert W.TRANSFER not in c.capabilities(sid)


def test_si_belo_no_acepta_el_code_no_se_guarda_nada_ni_se_filtra_el_secreto(abierto, caplog):
    api, client, c, oauth, sid, tmp_path = abierto
    _, q, nonce = begin_redirect(api)
    oauth.token_status = 400
    r = callback(client, q["state"], nonce)
    assert "write_error" in r.headers["location"] and stored(tmp_path, sid) is None
    assert "code-W" not in caplog.text and q["state"] not in caplog.text


def test_un_state_de_lectura_sigue_su_camino_y_uno_de_escritura_no_completa_la_lectura(abierto):
    api, client, c, oauth, sid, tmp_path = abierto
    r = api.get("/belo/connect")
    qr = query(r.json()["url"])
    assert not qr["state"].startswith("w.")
    wr, qw, nonce_w = begin_redirect(api)
    before = c.belo_link.store.tokens(sid)
    oauth.token_body = write_body()
    assert "write_ok" in callback(client, qw["state"], nonce_w).headers["location"]
    assert c.belo_link.store.tokens(sid) == before                 # el de escritura no tocó la lectura
    assert "belo=ok" in callback(client, qr["state"], r.cookies.get("elo_belo"), "code-R2").headers["location"]


def test_en_redirect_no_se_pega_nada_y_en_pegar_el_callback_no_guarda_escritura(settings, clock, prices, tmp_path, abierto):
    api, client, c, oauth, sid, _ = abierto
    assert api.post("/belo/write/paste", {"url": back_url("w.x")}).status_code == 404
    client2, c2, oauth2 = make(settings, clock, prices, tmp_path / "p", paste=True, emails=(), write_emails=("*",), space="")
    with client2:
        api2 = login_as(client2)
        read_connect(api2, oauth2)
        q = begin(api2)
        sid2 = c2.ledger.space_of_owner("uid-lucia")["id"]
        oauth2.token_body = write_body()
        r = callback(client2, q["state"], "x")
        assert "write_error" in r.headers["location"] and stored(tmp_path / "p", sid2) is None


def test_una_cuenta_demo_o_sin_sesion_no_llega_a_la_escritura_en_redirect(abierto):
    api, client, c, oauth, sid, _ = abierto
    r = client.get("/api/v1/belo/callback", params={"code": "c", "state": "w.inventado"}, follow_redirects=False)
    assert r.status_code == 303 and "write_error" in r.headers["location"]


# ------------------------------------------------------------------ lectura en los dos modos (regresión)
@MODES
def test_la_lectura_conecta_en_los_dos_modos(settings, clock, prices, tmp_path, paste):
    client, c, oauth = make(settings, clock, prices, tmp_path, paste=paste, emails=(), write_emails=("*",), space="")
    with client:
        api = login_as(client)
        read_connect_any(api, client, oauth, paste)
        assert api.get("/belo/summary").json()["connected"] is True
        reg = [b for m, u, b in oauth.calls if u.endswith("/oauth/register")][0]
        assert reg["redirect_uris"] == ([("http://127.0.0.1:8765/callback")] if paste else [CALLBACK])


# ------------------------------------------------------------------ el registro del cliente sigue al redirect vigente
@pytest.fixture
def oauth_unit(tmp_path):
    server = FakeOAuthServer()
    clock = lambda: datetime(2026, 11, 29, 12, 0, tzinfo=UTC)  # noqa: E731

    def build(**kw) -> BeloOAuth:
        store = LinkStore(str(tmp_path / "u.sqlite"), TokenCipher.build(KEY))
        return BeloOAuth(store, clock, lambda: httpx.AsyncClient(transport=httpx.MockTransport(server)), **kw)

    return server, build


async def test_si_cambia_el_redirect_el_cliente_se_registra_solo_con_el_nuevo_y_el_viejo_sigue_guardado(oauth_unit):
    server, build = oauth_unit
    oauth = build()
    a, b = "http://127.0.0.1:8765/callback", CALLBACK
    server.register_response = httpx.Response(201, json={"client_id": "cid-pegar"})
    assert await oauth.client_id(a) == "cid-pegar" and server.count("/oauth/register") == 1
    server.register_response = httpx.Response(201, json={"client_id": "cid-dominio"})
    assert await oauth.client_id(b) == "cid-dominio" and server.count("/oauth/register") == 2
    registrations = [body for m, u, body in server.calls if u.endswith("/oauth/register")]
    assert registrations[-1]["redirect_uris"] == [b]
    assert await oauth.client_id(a) == "cid-pegar" and await oauth.client_id(b) == "cid-dominio"
    assert server.count("/oauth/register") == 2                              # lo ya registrado no se repite
    w1 = await oauth.client_id(b, scope=FIVE, purpose="write")
    assert server.count("/oauth/register") == 3 and w1 == "cid-dominio"
    assert [body["redirect_uris"] for m, u, body in server.calls if u.endswith("/oauth/register")][-1] == [b]


async def test_con_un_cliente_fijo_no_hay_registro_y_basta_el_id(oauth_unit):
    server, build = oauth_unit
    oauth = build(fixed_client_id="  cliente-de-belo ")
    assert await oauth.client_id(CALLBACK) == "cliente-de-belo"
    assert await oauth.client_id(CALLBACK, scope=FIVE, purpose="write") == "cliente-de-belo"
    url = await oauth.authorize_url(CALLBACK, "w.s", "ch", scope=FIVE, purpose="write")
    assert query(url)["client_id"] == "cliente-de-belo" and query(url)["redirect_uri"] == CALLBACK
    await oauth.exchange_code(CALLBACK, "c", "v")
    form = [f for m, u, f in server.calls if u.endswith("/oauth/token")][-1]
    assert form["client_id"] == ["cliente-de-belo"] and "client_secret" not in form
    assert server.count("/oauth/register") == 0


async def test_el_secreto_solo_viaja_al_endpoint_de_tokens_y_solo_con_el_cliente_fijo(oauth_unit):
    server, build = oauth_unit
    oauth = build(fixed_client_id="cliente-de-belo", client_secret="secreto-de-belo")
    url = await oauth.authorize_url(CALLBACK, "s", "ch")
    assert "secreto-de-belo" not in url
    await oauth.exchange_code(CALLBACK, "c", "v")
    assert [f for m, u, f in server.calls if u.endswith("/oauth/token")][-1]["client_secret"] == ["secreto-de-belo"]
    await oauth.refresh("cliente-de-belo", "r1")
    assert [f for m, u, f in server.calls if u.endswith("/oauth/token")][-1]["client_secret"] == ["secreto-de-belo"]
    await oauth.refresh("cliente-registrado-antes", "r2")                      # un vínculo viejo con otro cliente: sin secreto
    assert "client_secret" not in [f for m, u, f in server.calls if u.endswith("/oauth/token")][-1]
    sin_id = build(client_secret="secreto-de-belo")                            # secreto sin id: no se manda a nadie
    server.register_response = httpx.Response(201, json={"client_id": "cid-dcr"})
    await sin_id.exchange_code(CALLBACK, "c", "v")
    assert "client_secret" not in [f for m, u, f in server.calls if u.endswith("/oauth/token")][-1]
