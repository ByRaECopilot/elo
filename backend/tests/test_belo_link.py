"""Conexión de solo lectura con belo (MCP). OAuth y MCP van simulados: nada de esto toca la red."""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
from dataclasses import replace
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from apoyo.app import create_app
from apoyo.belo import mcp_normalize as norm
from apoyo.belo.mcp_link import (
    SCOPE,
    BeloLinkError,
    SdkMcpReader,
    TokenCipher,
    ToolFailure,
    _decode,
)

from .conftest import ORIGIN, Api
from .test_f17_auth import FakeIdentity, as_api, login, tok

KEY = Fernet.generate_key().decode()
ACCESS, REFRESH = "access-SECRETO-1", "refresh-SECRETO-1"

RESOURCE_MD = {"resource": "https://b2b.belo.app", "authorization_servers": ["https://bifrost.belo.app"]}
AUTH_MD = {"issuer": "https://bifrost.belo.app", "authorization_endpoint": "https://bifrost.belo.app/oauth/authorize",
           "token_endpoint": "https://bifrost.belo.app/oauth/token",
           "registration_endpoint": "https://bifrost.belo.app/oauth/register",
           "code_challenge_methods_supported": ["S256"]}

BALANCES = [{"currency": "USDT", "available": "0.1000000000000000055"},
            {"currency": "ARS", "available": "1250.50", "yield": {"rate": "35.00%"}},
            {"currency": "BTC", "available": "0.00"}, {"currency": "EUR", "available": "0"}]
TXS = {"transactions": [{"id": f"t{i}", "createdAt": f"2026-11-{27 - i // 3:02d}T10:00:00Z", "type": "deposit",
                         "amount": f"{i}.10", "currency": "USD", "description": f"Cobro {i}"} for i in range(14)]}
VAULTS = [{"id": "v1", "details": {"name": "Vacaciones"}, "balance": "300.25", "currencyCode": "USDT",
           "rate": "12.00%"}]


class FakeOAuthServer:
    """Metadatos, registro y token endpoint de belo, con el registro de lo que recibió."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []
        self.token_status = 200
        self.register_response: httpx.Response | None = None
        self.token_body = {"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3600, "scope": SCOPE}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        form = dict(parse_qs(request.content.decode())) if request.method == "POST" and b"=" in request.content[:200] \
            and not request.content.startswith(b"{") else {}
        body = json.loads(request.content) if request.content.startswith(b"{") else {}
        self.calls.append((request.method, url, form or body))
        if url.endswith("/.well-known/oauth-protected-resource"):
            return httpx.Response(200, json=RESOURCE_MD)
        if url.endswith("/.well-known/oauth-authorization-server"):
            return httpx.Response(200, json=AUTH_MD)
        if url.endswith("/oauth/register"):
            return self.register_response or httpx.Response(201, json={"client_id": "cid-1"})
        if url.endswith("/oauth/token"):
            return httpx.Response(self.token_status, json=self.token_body)
        return httpx.Response(404)

    def count(self, suffix: str) -> int:
        return sum(1 for _, u, _ in self.calls if u.endswith(suffix))


class FakeReader:
    def __init__(self):
        self.payloads = {"belo_get_balances": BALANCES, "belo_list_transactions": TXS, "belo_list_vaults": VAULTS}
        self.tokens: list[str] = []
        self.calls: list[tuple[str, dict]] = []
        self.fail_open: Exception | None = None
        self.fail_open_times = 0
        self.by_token: dict[str, dict] = {}      # respuestas propias de un token (otra cuenta de belo)

    async def call_tools(self, access_token, calls):
        self.tokens.append(access_token)
        if self.fail_open is not None and (self.fail_open_times == 0 or len(self.tokens) <= self.fail_open_times):
            raise self.fail_open
        self.calls += calls
        own = self.by_token.get(access_token, self.payloads)
        return [own[name] for name, _ in calls]


@pytest.fixture
def oauth():
    return FakeOAuthServer()


@pytest.fixture
def reader():
    return FakeReader()


@pytest.fixture
def belo_settings(settings, tmp_path):
    return replace(settings, belo_token_key=KEY, belo_link_db_path=str(tmp_path / "belo_link.sqlite"))


@pytest.fixture
def web(belo_settings, clock, prices, oauth, reader):
    app = create_app(belo_settings, clock=clock, prices=prices, id_verifier=FakeIdentity(), belo_mcp_reader=reader,
                     belo_http_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(oauth)))
    with TestClient(app, base_url=ORIGIN) as client:
        yield client, app.state.container


def owner(client) -> Api:
    return as_api(client, login(client, tok()).json())


def connect_and_callback(client, **cookie_over):
    """Pide la conexión como owner y simula la vuelta de belo. Devuelve (respuesta del callback, URL, params)."""
    api = owner(client)
    url = api.get("/belo/connect").json()["url"]
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    cookies = {**client.cookies, **cookie_over}
    client.cookies.clear()
    r = client.get("/api/v1/belo/callback", params={"code": "code-1", "state": q["state"]}, cookies=cookies,
                   follow_redirects=False)
    client.cookies.update(cookies)
    return api, r, url, q


# ------------------------------------------------------------------------------------------ demo y apagado
def test_en_la_demo_las_rutas_de_belo_no_existen(web):
    client, _ = web
    demo = Api(client)
    demo.login()
    assert demo.get("/belo/connect").status_code == 404
    assert demo.get("/belo/summary").status_code == 404
    assert demo.post("/belo/disconnect").status_code == 404


def test_sin_sesion_no_hay_acceso(web):
    client, _ = web
    assert client.get("/api/v1/belo/summary").status_code == 401
    assert client.post("/api/v1/belo/disconnect", headers={"Origin": ORIGIN}).status_code == 401


def test_sin_llave_la_funcion_esta_apagada_incluso_para_owner(settings, clock, prices):
    app = create_app(settings, clock=clock, prices=prices, id_verifier=FakeIdentity())
    with TestClient(app, base_url=ORIGIN) as client:
        api = owner(client)
        assert app.state.container.belo_link is None
        assert api.get("/belo/summary").status_code == 404 and api.get("/belo/connect").status_code == 404
        assert client.get("/api/v1/belo/callback", follow_redirects=False).status_code == 404


def test_una_llave_invalida_apaga_la_funcion_sin_romper_el_arranque(settings, clock, prices):
    app = create_app(replace(settings, belo_token_key="no-es-una-llave"), clock=clock, prices=prices,
                     id_verifier=FakeIdentity())
    assert app.state.container.belo_link is None


# ------------------------------------------------------------------------------------------ connect / callback
def test_connect_arma_la_url_con_pkce_s256_scopes_de_lectura_y_resource(web, oauth):
    client, _ = web
    r = owner(client).get("/belo/connect")
    assert r.status_code == 200
    u = urlparse(r.json()["url"])
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    assert f"{u.scheme}://{u.netloc}{u.path}" == "https://bifrost.belo.app/oauth/authorize"
    assert q["response_type"] == "code" and q["client_id"] == "cid-1" and q["code_challenge_method"] == "S256"
    assert q["scope"] == "account:read transactions:read vaults:read contacts:read deposits:read offline_access"
    assert q["resource"] == "https://b2b.belo.app"
    assert q["redirect_uri"] == f"{ORIGIN}/api/v1/belo/callback"
    assert len(q["state"]) >= 32 and len(q["code_challenge"]) >= 43
    assert "elo_belo" in r.headers["set-cookie"] and "SameSite=lax" in r.headers["set-cookie"]


def test_el_registro_dinamico_ocurre_una_sola_vez(web, oauth):
    client, _ = web
    api = owner(client)
    api.get("/belo/connect")
    api.get("/belo/connect")
    assert oauth.count("/oauth/register") == 1
    reg = next(b for m, u, b in oauth.calls if u.endswith("/oauth/register"))
    assert reg["redirect_uris"] == [f"{ORIGIN}/api/v1/belo/callback"] and reg["token_endpoint_auth_method"] == "none"


def test_sitio_no_habilitado_responde_503_con_codigo_propio(web, oauth, caplog):
    client, _ = web
    oauth.register_response = httpx.Response(400, json={"error": "invalid_redirect_uri",
                                                        "error_description": "host SECRETO-XYZ no permitido"})
    r = owner(client).get("/belo/connect")
    assert r.status_code == 503 and r.json()["error"]["code"] == "BELO_SITE_NOT_ENABLED"
    assert "set-cookie" not in r.headers
    assert "SECRETO-XYZ" not in caplog.text and "SECRETO-XYZ" not in r.text


@pytest.mark.parametrize("resp", [httpx.Response(400, json={"error": "invalid_client_metadata"}),
                                  httpx.Response(400, text="no es json"), httpx.Response(500, json={"error": "invalid_redirect_uri"})])
def test_otras_fallas_del_registro_siguen_siendo_502(web, oauth, resp):
    client, _ = web
    oauth.register_response = resp
    r = owner(client).get("/belo/connect")
    assert r.status_code == 502 and r.json()["error"]["code"] == "BELO_UNAVAILABLE"


def test_callback_canjea_el_code_guarda_cifrado_y_redirige_al_panel(web, oauth, reader, belo_settings):
    client, c = web
    api, r, url, q = connect_and_callback(client)
    assert r.status_code == 303 and r.headers["location"] == "/?belo=ok#/panel"
    token_call = next(b for m, u, b in oauth.calls if u.endswith("/oauth/token"))
    assert token_call["grant_type"] == ["authorization_code"] and token_call["code"] == ["code-1"]
    verifier = token_call["code_verifier"][0]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert challenge == q["code_challenge"]
    assert token_call["resource"] == ["https://b2b.belo.app"] and token_call["client_id"] == ["cid-1"]

    raw = open(belo_settings.belo_link_db_path, "rb").read()
    for secret in (ACCESS.encode(), REFRESH.encode(), verifier.encode(), q["state"].encode()):
        assert secret not in raw                                  # ni tokens, ni verifier, ni state en claro
    row = sqlite3.connect(belo_settings.belo_link_db_path).execute("SELECT space_id, tokens_enc FROM belo_link").fetchone()
    assert row[0] == api.client.get("/api/v1/session").json()["space_id"]
    assert TokenCipher(KEY).decrypt(row[1])["access_token"] == ACCESS


def test_el_state_es_de_un_solo_uso(web):
    client, _ = web
    api, r, _, q = connect_and_callback(client)
    assert r.headers["location"] == "/?belo=ok#/panel"
    again = client.get("/api/v1/belo/callback", params={"code": "c2", "state": q["state"]},
                       cookies={"elo_belo": "x"}, follow_redirects=False)
    assert again.headers["location"] == "/?belo=error#/panel"


@pytest.mark.parametrize("case", ["sin_cookie", "otra_cookie", "state_ajeno", "con_error", "sin_code"])
def test_callback_rechazado_no_guarda_nada(web, oauth, case):
    client, c = web
    api = owner(client)
    q = {k: v[0] for k, v in parse_qs(urlparse(api.get("/belo/connect").json()["url"]).query).items()}
    nonce = client.cookies.get("elo_belo")
    client.cookies.clear()
    params = {"code": "code-1", "state": q["state"]}
    cookies = {"elo_belo": nonce}
    if case == "sin_cookie":
        cookies = {}
    elif case == "otra_cookie":
        cookies = {"elo_belo": "de-otro-navegador"}
    elif case == "state_ajeno":
        params["state"] = "inventado"
    elif case == "con_error":
        params = {"error": "access_denied", "state": q["state"]}
    elif case == "sin_code":
        params.pop("code")
    r = client.get("/api/v1/belo/callback", params=params, cookies=cookies, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/?belo=error#/panel"
    assert not c.belo_link.store.has_link(c.ledger.space_of_owner("uid-lucia")["id"])
    assert not any(u.endswith("/oauth/token") for _, u, _ in oauth.calls)


def test_el_state_vencido_no_sirve(web, clock):
    client, _ = web
    api = owner(client)
    q = {k: v[0] for k, v in parse_qs(urlparse(api.get("/belo/connect").json()["url"]).query).items()}
    clock.advance(minutes=11)
    r = client.get("/api/v1/belo/callback", params={"code": "c", "state": q["state"]}, follow_redirects=False)
    assert r.headers["location"] == "/?belo=error#/panel"


def test_un_fallo_del_token_endpoint_redirige_con_error_sin_detalles(web, oauth):
    client, _ = web
    oauth.token_status, oauth.token_body = 500, {"error": "server_error", "detail": "TOKEN-INTERNO"}
    _, r, _, _ = connect_and_callback(client)
    assert r.headers["location"] == "/?belo=error#/panel" and "TOKEN" not in r.text


# ------------------------------------------------------------------------------------------ summary
def connected(client):
    api, r, *_ = connect_and_callback(client)
    assert r.headers["location"] == "/?belo=ok#/panel"
    return api


def test_summary_sin_conexion(web):
    client, _ = web
    assert owner(client).get("/belo/summary").json() == {"connected": False, "reauth": False}


def test_summary_normaliza_montos_como_string_decimal(web, reader):
    client, _ = web
    api = connected(client)
    r = api.get("/belo/summary")
    assert r.status_code == 200
    body = r.json()
    assert body["connected"] is True and body["read_only"] is True and body["partial"] is False
    assert body["balances"] == [{"currency": "USD", "available": "0"}, {"currency": "USDC", "available": "0"},
                                {"currency": "USDT", "available": "0.1000000000000000055"},
                                {"currency": "ARS", "available": "1250.5"}]      # BTC y EUR en 0 no se muestran
    assert len(body["transactions"]) == 10
    assert set(body["transactions"][0]) == {"id", "date", "type", "amount", "currency", "description"}
    assert body["vaults"] == [{"name": "Vacaciones", "balance": "300.25", "currency": "USDT", "rate": "12.00%"}]
    assert reader.tokens[-1] == ACCESS
    assert ("belo_list_transactions", {"limit": 10}) in reader.calls
    for b in body["balances"]:
        assert isinstance(b["available"], str)


def test_las_llamadas_al_mcp_son_solo_de_lectura(web, reader):
    client, _ = web
    connected(client).get("/belo/summary")
    assert {n for n, _ in reader.calls} <= {"belo_get_balances", "belo_list_transactions", "belo_list_vaults"}


def test_la_respuesta_nunca_trae_tokens(web):
    client, _ = web
    api = connected(client)
    for path in ("/belo/summary", "/belo/connect"):
        assert ACCESS not in api.get(path).text and REFRESH not in api.get(path).text


def test_error_del_mcp_se_muestra_sin_detalles(web, reader, caplog):
    client, _ = web
    api = connected(client)
    reader.fail_open = RuntimeError(f"boom con {ACCESS} y detalles internos")
    r = api.get("/belo/summary")
    assert r.status_code == 502
    assert r.json()["error"]["code"] == "BELO_UNAVAILABLE" and r.json()["error"]["message"] == "No pude leer tu belo ahora."
    assert "boom" not in r.text and ACCESS not in r.text
    assert ACCESS not in caplog.text


def test_si_fallan_movimientos_o_alcancias_el_saldo_se_muestra(web, reader):
    client, _ = web
    api = connected(client)

    async def partial(token, calls):
        return [BALANCES, ToolFailure(), VAULTS]

    reader.call_tools = partial
    body = api.get("/belo/summary").json()
    assert body["partial"] is True and body["transactions"] == [] and body["balances"]


def test_una_forma_desconocida_de_saldos_es_error_no_un_saldo_falso(web, reader):
    client, _ = web
    api = connected(client)
    reader.payloads["belo_get_balances"] = {"algo": {"raro": True}}
    assert api.get("/belo/summary").status_code == 502


# ------------------------------------------------------------------------------------------ refresh
def test_token_vencido_se_renueva_antes_de_leer(web, oauth, reader, clock):
    client, _ = web
    api = connected(client)
    oauth.token_body = {"access_token": "access-NUEVO", "refresh_token": "refresh-NUEVO", "expires_in": 3600}
    clock.advance(hours=2)
    assert api.get("/belo/summary").status_code == 200
    assert reader.tokens[-1] == "access-NUEVO"
    refresh = next(b for m, u, b in oauth.calls if u.endswith("/oauth/token") and b.get("grant_type") == ["refresh_token"])
    assert refresh["refresh_token"] == [REFRESH]
    clock.advance(minutes=1)
    api.get("/belo/summary")
    assert sum(1 for _, u, b in oauth.calls if u.endswith("/oauth/token") and b.get("grant_type") == ["refresh_token"]) == 1


def test_un_access_token_revocado_se_renueva_y_se_reintenta(web, oauth, reader):
    client, _ = web
    api = connected(client)
    oauth.token_body = {"access_token": "access-NUEVO", "expires_in": 3600}
    reader.fail_open, reader.fail_open_times = RuntimeError("401"), len(reader.tokens) + 1
    assert api.get("/belo/summary").status_code == 200
    assert reader.tokens[-1] == "access-NUEVO"


def test_refresh_rechazado_pide_reconectar_y_borra_el_vinculo(web, oauth, clock):
    client, c = web
    api = connected(client)
    oauth.token_status, oauth.token_body = 400, {"error": "invalid_grant"}
    clock.advance(hours=2)
    assert api.get("/belo/summary").json() == {"connected": False, "reauth": True}
    assert api.get("/belo/summary").json() == {"connected": False, "reauth": False}


# ------------------------------------------------------------------------------------------ disconnect
def test_disconnect_borra_el_vinculo_y_exige_csrf(web):
    client, c = web
    api = connected(client)
    no_csrf = client.post("/api/v1/belo/disconnect", headers={"Origin": ORIGIN})
    assert no_csrf.status_code == 403 and api.get("/belo/summary").json()["connected"] is True
    assert api.post("/belo/disconnect").json() == {"connected": False}
    assert api.get("/belo/summary").json() == {"connected": False, "reauth": False}


def test_un_espacio_no_lee_el_vinculo_de_otro(web):
    client, _ = web
    connected(client)
    other = as_api(client, login(client, tok(uid="uid-otra", name="Otra", email="o@example.com")).json())
    assert other.get("/belo/summary").json() == {"connected": False, "reauth": False}


# ------------------------------------------------------------------------------------------ cifrado y normalización
def test_con_otra_llave_el_vinculo_no_se_puede_leer():
    blob = TokenCipher(KEY).encrypt({"access_token": ACCESS})
    with pytest.raises(BeloLinkError):
        TokenCipher(Fernet.generate_key().decode()).decrypt(blob)
    assert ACCESS not in blob


def test_decimal_nunca_float():
    payload = json.loads('[{"currency":"USDT","available":0.1000000000000000055511151231257827}]', parse_float=Decimal)
    assert norm.balances(payload)[2] == {"currency": "USDT", "available": "0.1000000000000000055511151231257827"}
    assert norm.to_decimal(float("nan")) is None and norm.to_decimal("1e999999") is not None
    assert norm.to_decimal("abc") is None and norm.to_decimal(True) is None
    assert norm.amount_str(Decimal("1E+3")) == "1000" and norm.amount_str(Decimal("-0.00")) == "0"


def test_los_saldos_aceptan_mapa_por_moneda_y_objetos_anidados():
    out = norm.balances({"balances": {"ARS": "10.50", "BRL": {"amount": "0"}}})
    assert {"currency": "ARS", "available": "10.5"} in out and all(b["currency"] != "BRL" for b in out)
    assert norm.balances([{"asset": "USDC", "balance": {"amount": "5.25", "currency": "USDC"}}])[1] == \
        {"currency": "USDC", "available": "5.25"}
    assert [b["currency"] for b in norm.balances([])] == ["USD", "USDC", "USDT"]


def test_movimientos_con_fecha_numerica_y_contraparte():
    out = norm.transactions([{"id": 7, "timestamp": 1_795_000_000_000, "kind": "transfer", "amount": {"amount": "3.5", "currency": "ars"},
                              "counterparty": {"name": "  Ana   Pérez "}}])
    assert out[0]["amount"] == "3.5" and out[0]["currency"] == "ARS" and out[0]["description"] == "Ana Pérez"
    assert out[0]["date"].startswith("2026-") and out[0]["id"] == "7"


def test_decode_prefiere_el_texto_json_con_decimales_exactos():
    class Block:
        text = '{"x": 0.1000000000000000055511151231257827}'

    class Res:
        is_error, content, structured_content = False, [Block()], None

    assert _decode(Res())["x"] == Decimal("0.1000000000000000055511151231257827")
    Res.is_error = True
    assert isinstance(_decode(Res()), ToolFailure)


async def test_el_lector_rechaza_herramientas_que_no_son_de_lectura():
    with pytest.raises(BeloLinkError):
        await SdkMcpReader().call_tools("tok", [("belo_transfer", {})])
