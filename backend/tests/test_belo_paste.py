"""Conectar belo pegando la dirección de vuelta (redirect loopback). OAuth y MCP van simulados: nada toca la red."""

from __future__ import annotations

import base64
import hashlib
import logging
import sqlite3
from dataclasses import replace
from urllib.parse import parse_qs, quote, urlencode, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from apoyo.app import create_app
from apoyo.belo.mcp_link import TokenCipher
from apoyo.belo.paste import LOOPBACK_REDIRECT_URI, PasteError, parse_pasted
from apoyo.config import Settings

from .conftest import ORIGIN, Api
from .test_belo_link import ACCESS, KEY, REFRESH, FakeOAuthServer, FakeReader, owner
from .test_f17_auth import FakeIdentity, as_api, login, tok

BACK = "http://127.0.0.1:8765/callback"
PASTE = "/belo/paste"


@pytest.fixture
def oauth():
    return FakeOAuthServer()


@pytest.fixture
def reader():
    return FakeReader()


@pytest.fixture
def paste_settings(settings, tmp_path):
    return replace(settings, belo_token_key=KEY, belo_link_db_path=str(tmp_path / "belo_link.sqlite"),
                   loopback_paste_enabled=True)


def make_web(settings, clock, prices, oauth, reader):
    app = create_app(settings, clock=clock, prices=prices, id_verifier=FakeIdentity(), belo_mcp_reader=reader,
                     belo_http_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(oauth)))
    return TestClient(app, base_url=ORIGIN), app


@pytest.fixture
def web(paste_settings, clock, prices, oauth, reader):
    client, app = make_web(paste_settings, clock, prices, oauth, reader)
    with client:
        yield client, app.state.container


def begin(client) -> tuple[Api, dict]:
    """Owner pide la conexión. Devuelve (api, parámetros de la URL de autorización)."""
    api = owner(client)
    r = api.get("/belo/connect")
    assert r.status_code == 200, r.text
    return api, {k: v[0] for k, v in parse_qs(urlparse(r.json()["url"]).query).items()}


def back_url(state: str, code: str = "code-1", base: str = BACK, **extra) -> str:
    return f"{base}?{urlencode({'code': code, 'state': state, **extra})}"


def space_of(c) -> str:
    return c.ledger.space_of_owner("uid-lucia")["id"]


# ------------------------------------------------------------------------------------------ connect en modo loopback
def test_connect_registra_el_cliente_con_el_loopback_fijo_y_no_pone_cookie(web, oauth):
    client, c = web
    api = owner(client)
    r = api.get("/belo/connect")
    q = {k: v[0] for k, v in parse_qs(urlparse(r.json()["url"]).query).items()}
    assert r.json()["mode"] == "paste" and q["redirect_uri"] == BACK == LOOPBACK_REDIRECT_URI
    assert q["code_challenge_method"] == "S256" and "set-cookie" not in r.headers
    reg = next(b for m, u, b in oauth.calls if u.endswith("/oauth/register"))
    assert reg["redirect_uris"] == [BACK]
    assert c.belo_link.store.client_id(BACK) == "cid-1"                       # el client_id queda por loopback
    assert c.belo_link.store.client_id(f"{ORIGIN}/api/v1/belo/callback") is None


def test_con_el_flag_apagado_el_flujo_directo_sigue_igual(paste_settings, clock, prices, oauth, reader):
    client, _ = make_web(replace(paste_settings, loopback_paste_enabled=False), clock, prices, oauth, reader)
    with client:
        api = owner(client)
        r = api.get("/belo/connect")
        q = {k: v[0] for k, v in parse_qs(urlparse(r.json()["url"]).query).items()}
        assert r.json()["mode"] == "direct" and q["redirect_uri"] == f"{ORIGIN}/api/v1/belo/callback"
        assert "elo_belo" in r.headers["set-cookie"]
        assert api.post(PASTE, {"url": back_url(q["state"])}).status_code == 404


def test_el_flag_por_defecto_es_prod_si_y_dev_no(monkeypatch):
    monkeypatch.setenv("SESSION_SALT", "una-sal-propia")
    monkeypatch.delenv("LOOPBACK_PASTE_ENABLED", raising=False)
    monkeypatch.setenv("APP_ENV", "dev")
    assert Settings.from_env().loopback_paste_enabled is False
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("PUBLIC_ORIGIN", ORIGIN)
    assert Settings.from_env().loopback_paste_enabled is True
    monkeypatch.setenv("LOOPBACK_PASTE_ENABLED", "0")
    assert Settings.from_env().loopback_paste_enabled is False


# ------------------------------------------------------------------------------------------ pegado válido
def test_pegar_la_direccion_valida_canjea_el_code_y_vincula(web, oauth):
    client, c = web
    api, q = begin(client)
    r = api.post(PASTE, {"url": back_url(q["state"])})
    assert r.status_code == 200 and r.json() == {"connected": True}
    token_call = next(b for m, u, b in oauth.calls if u.endswith("/oauth/token"))
    assert token_call["code"] == ["code-1"] and token_call["redirect_uri"] == [BACK]
    assert token_call["client_id"] == ["cid-1"] and token_call["grant_type"] == ["authorization_code"]
    verifier = token_call["code_verifier"][0]
    assert base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode() == q["code_challenge"]
    assert c.belo_link.is_connected(space_of(c))
    assert api.get("/belo/summary").json()["connected"] is True


def test_los_tokens_quedan_cifrados_en_reposo(web, paste_settings):
    client, c = web
    api, q = begin(client)
    api.post(PASTE, {"url": back_url(q["state"])})
    raw = open(paste_settings.belo_link_db_path, "rb").read()
    for secret in (ACCESS.encode(), REFRESH.encode(), q["state"].encode(), b"code-1"):
        assert secret not in raw
    row = sqlite3.connect(paste_settings.belo_link_db_path).execute("SELECT tokens_enc FROM belo_link").fetchone()
    stored = TokenCipher(KEY).decrypt(row[0])
    assert stored["access_token"] == ACCESS and stored["redirect_uri"] == BACK


@pytest.mark.parametrize("base", ["http://localhost:8765/callback", "HTTP://LOCALHOST:8765/callback"])
def test_acepta_localhost_y_mayusculas_en_esquema_y_host(web, base):
    client, _ = web
    api, q = begin(client)
    assert api.post(PASTE, {"url": f"  {back_url(q['state'], base=base)}  #frag\n".replace("  #frag\n", "#frag")}).status_code == 200


# ------------------------------------------------------------------------------------------ direcciones que no son de belo
@pytest.mark.parametrize("bad", [
    "https://127.0.0.1:8765/callback?code=c&state=s",            # https
    "http://evil.example:8765/callback?code=c&state=s",          # host ajeno
    "http://127.0.0.1.evil.example:8765/callback?code=c&state=s",
    "http://127.0.0.1:8765@evil.example/callback?code=c&state=s",
    "http://user:pw@127.0.0.1:8765/callback?code=c&state=s",     # credenciales
    "http://127.0.0.1:8766/callback?code=c&state=s",             # otro puerto
    "http://127.0.0.1/callback?code=c&state=s",                  # sin puerto
    "http://127.0.0.1:08765/callback?code=c&state=s",            # puerto con ceros
    "http://127.0.0.1:8765/otra?code=c&state=s",                 # otra ruta
    "http://127.0.0.1:8765/callback/?code=c&state=s",
    "http://127.0.0.1:8765/callback/../x?code=c&state=s",
    "http://[::1]:8765/callback?code=c&state=s",
    "ftp://127.0.0.1:8765/callback?code=c&state=s",
    "?code=c&state=s",
    "hola, esto no es una dirección",
    "http://127.0.0.1:8765/callback?code=c&state=s\nhttp://x",   # salto de línea dentro
    "http://127.0.0.1:8765/callback?code=c&code=d&state=s",      # code repetido
    "http://127.0.0.1:8765/callback?code=c&state=s&state=t",     # state repetido
    "http://127.0.0.1:8765/callback?" + "a=1&" * 30 + "code=c&state=s",
    "",
])
def test_una_direccion_que_no_es_la_vuelta_de_belo_se_rechaza_sin_gastar_nada(web, oauth, bad):
    client, c = web
    api, q = begin(client)
    r = api.post(PASTE, {"url": bad})
    assert r.status_code == 400 and r.json()["error"]["code"] == "BELO_PASTE_NOT_BELO_URL"
    assert not any(u.endswith("/oauth/token") for _, u, _ in oauth.calls) and not c.belo_link.is_connected(space_of(c))
    assert api.post(PASTE, {"url": back_url(q["state"])}).status_code == 200      # el state sigue vivo


def test_el_cuerpo_no_es_un_texto(web):
    client, _ = web
    api, _ = begin(client)
    assert api.post(PASTE, {"url": 5}).status_code == 422 and api.post(PASTE, {}).status_code == 422
    assert api.post(PASTE, {"url": "x" * 5000}).status_code == 422


def test_sin_code_o_con_error_de_belo_el_mensaje_es_propio(web, oauth):
    client, _ = web
    api, q = begin(client)
    r = api.post(PASTE, {"url": f"{BACK}?state={q['state']}"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "BELO_PASTE_NO_CODE"
    r = api.post(PASTE, {"url": f"{BACK}?code=&state={q['state']}"})
    assert r.json()["error"]["code"] == "BELO_PASTE_NO_CODE"
    r = api.post(PASTE, {"url": f"{BACK}?error=access_denied&state={q['state']}"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "BELO_PASTE_DENIED"
    assert not any(u.endswith("/oauth/token") for _, u, _ in oauth.calls)


# ------------------------------------------------------------------------------------------ el state
def test_el_state_es_de_un_solo_uso(web, oauth):
    client, _ = web
    api, q = begin(client)
    assert api.post(PASTE, {"url": back_url(q["state"])}).status_code == 200
    again = api.post(PASTE, {"url": back_url(q["state"], code="code-2")})
    assert again.status_code == 400 and again.json()["error"]["code"] == "BELO_PASTE_STATE_INVALID"
    assert sum(1 for _, u, _ in oauth.calls if u.endswith("/oauth/token")) == 1


def test_el_state_vencido_no_sirve(web, clock, oauth):
    client, _ = web
    api, q = begin(client)
    clock.advance(minutes=11)
    r = api.post(PASTE, {"url": back_url(q["state"])})
    assert r.status_code == 400 and r.json()["error"]["code"] == "BELO_PASTE_STATE_INVALID"
    assert not any(u.endswith("/oauth/token") for _, u, _ in oauth.calls)


@pytest.mark.parametrize("state", ["inventado", ""])
def test_un_state_desconocido_o_ausente_no_sirve(web, state):
    client, _ = web
    api, _ = begin(client)
    r = api.post(PASTE, {"url": back_url(state)})
    assert r.status_code == 400 and r.json()["error"]["code"] == "BELO_PASTE_STATE_INVALID"


def test_el_state_de_otra_sesion_no_se_canjea_ni_se_gasta(web, oauth):
    client, c = web
    api, q = begin(client)
    other = as_api(client, login(client, tok(uid="uid-otra", name="Otra", email="o@example.com")).json())
    r = other.post(PASTE, {"url": back_url(q["state"])})
    assert r.status_code == 400 and r.json()["error"]["code"] == "BELO_PASTE_STATE_INVALID"
    assert not any(u.endswith("/oauth/token") for _, u, _ in oauth.calls)
    assert not c.belo_link.is_connected(c.ledger.space_of_owner("uid-otra")["id"])
    mine = owner(client)                                                      # la dueña vuelve y su state sigue vivo
    assert mine.post(PASTE, {"url": back_url(q["state"])}).status_code == 200
    assert c.belo_link.is_connected(space_of(c))


# ------------------------------------------------------------------------------------------ inyección
def test_lo_que_trae_la_query_nunca_llega_al_canje(web, oauth):
    client, _ = web
    api, q = begin(client)
    nasty = "abc&grant_type=client_credentials&redirect_uri=https://evil.example&code_verifier=robado"
    url = (f"{BACK}?code={quote(nasty, safe='')}&state={q['state']}&redirect_uri=https%3A%2F%2Fevil.example"
           f"&client_id=otro&code_verifier=robado&resource=https%3A%2F%2Fevil.example")
    assert api.post(PASTE, {"url": url}).status_code == 200
    token_call = next(b for m, u, b in oauth.calls if u.endswith("/oauth/token"))
    assert token_call["code"] == [nasty]                                      # va como un solo valor, ya codificado
    assert token_call["grant_type"] == ["authorization_code"] and token_call["redirect_uri"] == [BACK]
    assert token_call["client_id"] == ["cid-1"] and token_call["resource"] == ["https://b2b.belo.app"]
    assert token_call["code_verifier"] != ["robado"] and set(token_call) == {
        "grant_type", "code", "redirect_uri", "client_id", "code_verifier", "resource"}


def test_parse_pasted_descarta_todo_salvo_code_y_state():
    got = parse_pasted(f"{BACK}?code=c1&state=s1&iss=https%3A%2F%2Fx&otro=1#fragmento")
    assert (got.code, got.state) == ("c1", "s1")
    for bad in (None, 5, ["x"]):
        with pytest.raises(PasteError):
            parse_pasted(bad)


# ------------------------------------------------------------------------------------------ fallas y límites
def test_si_belo_rechaza_el_code_el_state_ya_se_gasto_y_el_mensaje_no_filtra(web, oauth):
    client, c = web
    api, q = begin(client)
    oauth.token_status, oauth.token_body = 400, {"error": "invalid_grant", "detail": "TOKEN-INTERNO"}
    r = api.post(PASTE, {"url": back_url(q["state"])})
    assert r.status_code == 502 and r.json()["error"]["code"] == "BELO_PASTE_EXCHANGE_FAILED"
    assert "TOKEN-INTERNO" not in r.text and not c.belo_link.is_connected(space_of(c))
    assert api.post(PASTE, {"url": back_url(q["state"])}).json()["error"]["code"] == "BELO_PASTE_STATE_INVALID"


def test_sesion_csrf_demo_y_limite(web):
    client, _ = web
    api, q = begin(client)
    body = {"url": back_url(q["state"])}
    assert client.post(f"/api/v1{PASTE}", json=body, headers={"Origin": ORIGIN}).status_code == 403   # sin CSRF
    other = TestClient(client.app, base_url=ORIGIN)
    with other:
        assert other.post(f"/api/v1{PASTE}", json=body, headers={"Origin": ORIGIN}).status_code == 401  # sin sesión
        demo = Api(other)
        demo.login()
        assert demo.post(PASTE, body).status_code == 404                                              # demo
    for _ in range(10):
        api.post(PASTE, {"url": "basura"})
    r = api.post(PASTE, body)
    assert r.status_code == 429 and r.json()["error"]["code"] == "RATE_LIMITED"


# ------------------------------------------------------------------------------------------ logs
def test_ni_la_direccion_ni_el_code_ni_los_tokens_llegan_a_los_logs(web, oauth, caplog):
    client, _ = web
    caplog.set_level(logging.DEBUG)
    api, q = begin(client)
    secret_code = "CODE-SECRETO-777"
    ok = api.post(PASTE, {"url": back_url(q["state"], code=secret_code)})
    bad = api.post(PASTE, {"url": back_url(q["state"], code=secret_code)})
    bad_host = api.post(PASTE, {"url": f"https://evil.example/callback?code={secret_code}&state={q['state']}"})
    assert ok.status_code == 200 and bad.status_code == 400 and bad_host.status_code == 400
    api2, q2 = begin(client)
    oauth.token_status, oauth.token_body = 500, {"error": "server_error", "detail": ACCESS + REFRESH}
    failed = api2.post(PASTE, {"url": back_url(q2["state"], code=secret_code)})
    assert failed.status_code == 502
    for needle in (secret_code, q["state"], q2["state"], ACCESS, REFRESH, "127.0.0.1:8765", "evil.example"):
        assert needle not in caplog.text, needle
        assert all(needle not in r.text for r in (ok, bad, bad_host, failed)), needle
    assert "belo_connected" in caplog.text


# ------------------------------------------------------------------------------------------ compuerta por email
def gated_web(paste_settings, clock, prices, oauth, reader, emails):
    client, app = make_web(replace(paste_settings, loopback_paste_allowed_emails=emails), clock, prices, oauth, reader)
    return client, app.state.container


def login_as(client, email="lu@example.com", verified=True, uid="uid-lucia") -> Api:
    return as_api(client, login(client, tok(uid=uid, email=email, verified=verified)).json())


def test_con_la_lista_vacia_el_modo_esta_abierto_a_todos(web):
    client, _ = web
    api, q = begin(client)
    assert api.post(PASTE, {"url": back_url(q["state"])}).status_code == 200


def test_un_email_permitido_conecta(paste_settings, clock, prices, oauth, reader):
    client, c = gated_web(paste_settings, clock, prices, oauth, reader, ("lu@example.com", "otra@example.com"))
    with client:
        api = login_as(client)
        r = api.get("/belo/connect")
        assert r.status_code == 200 and r.json()["mode"] == "paste"
        q = {k: v[0] for k, v in parse_qs(urlparse(r.json()["url"]).query).items()}
        assert api.post(PASTE, {"url": back_url(q["state"])}).status_code == 200


def test_un_email_que_no_esta_en_la_lista_ve_el_sitio_como_no_habilitado(paste_settings, clock, prices, oauth, reader):
    client, c = gated_web(paste_settings, clock, prices, oauth, reader, ("otra@example.com",))
    with client:
        api = login_as(client)
        r = api.get("/belo/connect")
        assert r.status_code == 503 and r.json()["error"]["code"] == "BELO_SITE_NOT_ENABLED"
        assert "set-cookie" not in r.headers and not any(u.endswith("/oauth/register") for _, u, _ in oauth.calls)
        assert api.post(PASTE, {"url": back_url("cualquiera")}).status_code == 404
        assert not c.belo_link.is_connected(space_of(c))


@pytest.mark.parametrize("login_email", ["LU@Example.COM", "  lu@example.com "])
def test_las_mayusculas_no_cambian_el_resultado(paste_settings, clock, prices, oauth, reader, login_email):
    client, _ = gated_web(paste_settings, clock, prices, oauth, reader, ("lu@example.com",))
    with client:
        assert login_as(client, email=login_email.strip()).get("/belo/connect").status_code == 200


def test_la_lista_se_lee_en_minusculas_sin_espacios_ni_repetidos(monkeypatch):
    monkeypatch.setenv("SESSION_SALT", "una-sal-propia")
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("LOOPBACK_PASTE_ALLOWED_EMAILS", " Lu@Example.COM , otra@x.com,,LU@example.com ")
    assert Settings.from_env().loopback_paste_allowed_emails == ("lu@example.com", "otra@x.com")
    monkeypatch.delenv("LOOPBACK_PASTE_ALLOWED_EMAILS")
    assert Settings.from_env().loopback_paste_allowed_emails == ()


def test_la_lista_de_escritura_se_lee_aparte_y_sin_definir_es_none(monkeypatch):
    monkeypatch.setenv("SESSION_SALT", "una-sal-propia")
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.delenv("BELO_WRITE_ALLOWED_EMAILS", raising=False)
    assert Settings.from_env().belo_write_allowed_emails is None                       # sin definir: rige la de lectura
    monkeypatch.setenv("BELO_WRITE_ALLOWED_EMAILS", " Lu@Example.COM , otra@x.com,,LU@example.com ")
    monkeypatch.setenv("LOOPBACK_PASTE_ALLOWED_EMAILS", "")
    s = Settings.from_env()
    assert s.belo_write_allowed_emails == ("lu@example.com", "otra@x.com") and s.loopback_paste_allowed_emails == ()
    monkeypatch.setenv("BELO_WRITE_ALLOWED_EMAILS", "")
    assert Settings.from_env().belo_write_allowed_emails == ()                          # definida y vacía: nadie


def test_un_email_sin_verificar_no_cuenta(paste_settings, clock, prices, oauth, reader):
    client, _ = gated_web(paste_settings, clock, prices, oauth, reader, ("lu@example.com",))
    with client:
        api = login_as(client, verified=False)
        assert api.get("/belo/connect").status_code == 503


def test_la_compuerta_sigue_al_email_del_ultimo_inicio_de_sesion(paste_settings, clock, prices, oauth, reader):
    client, _ = gated_web(paste_settings, clock, prices, oauth, reader, ("lu@example.com",))
    with client:
        assert login_as(client).get("/belo/connect").status_code == 200
        assert login_as(client, email="cambiado@example.com").get("/belo/connect").status_code == 503
        assert login_as(client).get("/belo/connect").status_code == 200


def test_el_email_se_guarda_solo_como_huella_y_no_llega_al_log(paste_settings, clock, prices, oauth, reader, caplog):
    caplog.set_level(logging.DEBUG)
    client, c = gated_web(paste_settings, clock, prices, oauth, reader, ("lu@example.com",))
    with client:
        api = login_as(client)
        api.get("/belo/connect")
        denied = login_as(client, email="intruso@example.com", uid="uid-intruso")
        denied.get("/belo/connect")
        denied.post(PASTE, {"url": back_url("x")})
    raw = open(paste_settings.belo_link_db_path, "rb").read()
    for needle in ("lu@example.com", "intruso@example.com"):
        assert needle.encode() not in raw and needle not in caplog.text
    assert c.belo_link.store.email_hash_of(space_of(c)) is not None


# ------------------------------------------------------------------------------------------ vigencia, invisibles y alcance
def test_en_modo_pegar_el_state_vive_5_minutos(web, clock, oauth):
    client, _ = web
    api, q = begin(client)
    clock.advance(minutes=4, seconds=50)
    api2, q2 = begin(client)                                  # el primero sigue vivo hasta los 5 minutos
    assert api2.post(PASTE, {"url": back_url(q["state"])}).status_code == 200
    clock.advance(minutes=5, seconds=10)
    r = api2.post(PASTE, {"url": back_url(q2["state"])})
    assert r.status_code == 400 and r.json()["error"]["code"] == "BELO_PASTE_STATE_INVALID"


def test_el_state_directo_sigue_viviendo_10_minutos(paste_settings, clock, prices, oauth, reader):
    client, app = make_web(replace(paste_settings, loopback_paste_enabled=False), clock, prices, oauth, reader)
    with client:
        api = owner(client)
        q = {k: v[0] for k, v in parse_qs(urlparse(api.get("/belo/connect").json()["url"]).query).items()}
        clock.advance(minutes=9)
        assert app.state.container.belo_link.store.pop_pending(q["state"], client.cookies.get("elo_belo"), clock()) is not None


@pytest.mark.parametrize("junk", ["\u200b", "\u200e", "\u2060", "\ufeff", "\u202e", "\u00ad"])
def test_los_caracteres_invisibles_se_quitan_antes_de_leer(web, junk):
    client, _ = web
    api, q = begin(client)
    raw = back_url(q["state"])
    dirty = junk + raw[:7] + junk + raw[7:] + junk
    assert api.post(PASTE, {"url": dirty}).status_code == 200
    got = parse_pasted(f"{junk}{BACK}?code=a{junk}b&state=s{junk}")
    assert (got.code, got.state) == ("ab", "s")


def test_connect_dice_si_el_acceso_es_de_solo_lectura(web):
    client, _ = web
    r = owner(client).get("/belo/connect")
    assert r.json()["read_only"] is True
