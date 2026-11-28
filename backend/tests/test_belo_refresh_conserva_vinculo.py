"""Renovar el acceso: solo `invalid_grant` borra el vínculo. Un fallo pasajero de belo no desconecta a nadie."""

from __future__ import annotations

import httpx
import pytest

from .test_belo_link import belo_settings, connected, oauth, reader, web  # noqa: F401  (fixtures compartidas)


def vencer(clock):
    clock.advance(hours=2)                           # el access_token ya no sirve: la próxima lectura renueva


@pytest.mark.parametrize("status,body", [
    (400, {}),                                       # 400 sin error OAuth
    (400, {"error": "invalid_request"}),
    (401, {}),                                       # 401 sin cuerpo
    (401, {"error": "invalid_client"}),
    (429, {"error": "rate_limited"}),
    (500, {}),
    (503, {"error": "temporarily_unavailable"}),
])
def test_un_fallo_que_no_es_invalid_grant_conserva_el_vinculo(web, oauth, clock, status, body):
    client, c = web
    api = connected(client)
    oauth.token_status, oauth.token_body = status, body
    vencer(clock)
    r = api.get("/belo/summary")
    assert r.status_code == 502 and r.json()["error"]["message"] == "No pude leer tu belo ahora."
    assert c.belo_link.store.conn.execute("SELECT COUNT(*) FROM belo_link").fetchone()[0] == 1
    # belo se recupera: el mismo vínculo vuelve a leer sin reconectar
    oauth.token_status = 200
    oauth.token_body = {"access_token": "access-NUEVO", "refresh_token": "refresh-NUEVO", "expires_in": 3600}
    ok = api.get("/belo/summary")
    assert ok.status_code == 200 and ok.json()["connected"] is True


@pytest.mark.parametrize("status", [400, 401])
def test_invalid_grant_explicito_borra_el_vinculo_con_400_o_401(web, oauth, clock, status):
    client, _ = web
    api = connected(client)
    oauth.token_status, oauth.token_body = status, {"error": "invalid_grant"}
    vencer(clock)
    assert api.get("/belo/summary").json() == {"connected": False, "reauth": True}
    assert api.get("/belo/summary").json() == {"connected": False, "reauth": False}


def test_un_error_de_red_al_renovar_conserva_el_vinculo(web, clock):
    client, c = web
    api = connected(client)

    def caido(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sin red", request=request)

    ok_http = c.belo_link.oauth._http
    c.belo_link.oauth._http = lambda: httpx.AsyncClient(transport=httpx.MockTransport(caido))
    vencer(clock)
    r = api.get("/belo/summary")
    assert r.status_code == 502 and r.json()["error"]["message"] == "No pude leer tu belo ahora."
    c.belo_link.oauth._http = ok_http
    assert api.get("/belo/summary").json()["connected"] is True


def test_renovar_sin_scope_en_la_respuesta_conserva_los_permisos_del_vinculo(web, oauth, clock):
    client, c = web
    oauth.token_body["scope"] = "account:read transactions:read vaults:read offline_access"       # vínculo anterior
    api = connected(client)
    oauth.token_body = {"access_token": "access-NUEVO", "refresh_token": "refresh-NUEVO", "expires_in": 3600}
    vencer(clock)
    assert api.get("/belo/summary").json()["connected"] is True
    assert api.get("/belo/contacts").json() == {"status": "missing_permission"}                  # no «aprendió» permisos de más
