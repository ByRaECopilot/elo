"""Puente de operador de belo: CLI `spaces` / `import` y renovación con el cliente con que se obtuvo el vínculo."""

from __future__ import annotations

import io
import json
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from apoyo.belo.mcp_link import SCOPE, TokenCipher
from apoyo.belo.operator import Paths, run
from apoyo.config import Settings

from .test_belo_link import ACCESS, KEY, REFRESH, FakeOAuthServer, FakeReader, belo_settings, oauth, owner, reader, web  # noqa: F401

LOCAL_CLIENT, LOCAL_REDIRECT = "cid-LOCAL", "http://localhost:8765/callback"
NOW = datetime(2026, 11, 28, 15, 0, 0, tzinfo=UTC)


def payload(**over) -> str:
    tokens = {"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3600, "scope": SCOPE}
    body = {"client_id": LOCAL_CLIENT, "redirect_uri": LOCAL_REDIRECT, "tokens": tokens}
    body.update(over)
    return json.dumps(body)


def paths_of(settings) -> Paths:
    return Paths(settings.db_path, settings.belo_link_db_path, settings.belo_token_key)


def cli(settings, *argv, stdin: str = "") -> tuple[int, str]:
    out = io.StringIO()
    code = run(list(argv), paths_of(settings), io.StringIO(stdin), out)
    return code, out.getvalue()


def space_id(container) -> str:
    return container.ledger.space_of_owner("uid-lucia")["id"]


def stored(settings, sid) -> dict:
    row = sqlite3.connect(settings.belo_link_db_path).execute("SELECT tokens_enc FROM belo_link WHERE space_id=?", (sid,)).fetchone()
    return TokenCipher(KEY).decrypt(row[0])


# ------------------------------------------------------------------------------------------ spaces
def test_spaces_lista_solo_owner_sin_datos_sensibles(web, belo_settings):
    client, c = web
    owner(client)
    sid = space_id(c)
    code, out = cli(belo_settings, "spaces")
    assert code == 0
    assert out.strip().split("\t")[0] == sid and len(out.strip().splitlines()) == 1
    assert "uid-lucia" not in out and "@" not in out        # ni uid de Firebase ni correo


def test_spaces_no_lista_los_espacios_demo(web, belo_settings):
    from .conftest import Api
    client, _ = web
    Api(client).login()
    assert cli(belo_settings, "spaces") == (0, "")


def test_spaces_sin_registro_es_error_claro(belo_settings, tmp_path):
    code, out = cli(replace(belo_settings, db_path=str(tmp_path / "no-existe.sqlite")), "spaces")
    assert code == 1 and out.startswith("error:")


# ------------------------------------------------------------------------------------------ import
def test_import_guarda_cifrado_y_solo_imprime_vinculado(web, belo_settings):
    client, c = web
    owner(client)
    sid = space_id(c)
    code, out = cli(belo_settings, "import", "--space-id", sid, stdin=payload())
    assert (code, out.strip()) == (0, "vinculado")
    assert ACCESS not in out and REFRESH not in out
    raw = open(belo_settings.belo_link_db_path, "rb").read()
    assert ACCESS.encode() not in raw and REFRESH.encode() not in raw
    t = stored(belo_settings, sid)
    assert t["access_token"] == ACCESS and t["refresh_token"] == REFRESH
    assert t["client_id"] == LOCAL_CLIENT and t["redirect_uri"] == LOCAL_REDIRECT and t["scope"] == SCOPE
    assert c.belo_link.is_connected(sid)


def test_import_acepta_expires_at_y_lo_normaliza(web, belo_settings):
    client, c = web
    owner(client)
    sid = space_id(c)
    body = json.loads(payload())
    body["tokens"].pop("expires_in")
    body["tokens"]["expires_at"] = "2026-11-28T16:00:00.000Z"
    assert cli(belo_settings, "import", "--space-id", sid, stdin=json.dumps(body))[0] == 0
    assert stored(belo_settings, sid)["expires_at"] == "2026-11-28T16:00:00.000Z"


@pytest.mark.parametrize("case", ["espacio_inexistente", "espacio_demo", "sin_llave", "no_json", "sin_tokens", "sin_client_id",
                                  "sin_refresh", "sin_vencimiento", "expires_at_malo"])
def test_import_rechazado_no_guarda_ni_filtra(web, belo_settings, case):
    from .conftest import Api
    client, c = web
    owner(client)
    sid, raw, settings = space_id(c), payload(), belo_settings
    body = json.loads(raw)
    if case == "espacio_inexistente":
        sid = "no-existe"
    elif case == "espacio_demo":
        sid = Api(client).login()["space_id"]
    elif case == "sin_llave":
        settings = replace(belo_settings, belo_token_key="")
    elif case == "no_json":
        raw = f"esto no es json {ACCESS}"
    elif case == "sin_tokens":
        raw = json.dumps({"client_id": "x", "redirect_uri": "y"})
    elif case == "sin_client_id":
        raw = payload(client_id="")
    elif case == "sin_refresh":
        body["tokens"].pop("refresh_token")
        raw = json.dumps(body)
    elif case == "sin_vencimiento":
        body["tokens"].pop("expires_in")
        raw = json.dumps(body)
    elif case == "expires_at_malo":
        body["tokens"].pop("expires_in")
        body["tokens"]["expires_at"] = f"ayer-{ACCESS}"
        raw = json.dumps(body)
    code, out = cli(settings, "import", "--space-id", sid, stdin=raw)
    assert code == 1 and out.startswith("error:")
    assert ACCESS not in out and REFRESH not in out
    assert not c.belo_link.is_connected(space_id(c))


def test_import_sobrescribe_un_vinculo_anterior(web, belo_settings):
    client, c = web
    owner(client)
    sid = space_id(c)
    cli(belo_settings, "import", "--space-id", sid, stdin=payload())
    cli(belo_settings, "import", "--space-id", sid, stdin=payload(client_id="cid-2"))
    assert stored(belo_settings, sid)["client_id"] == "cid-2"


# ------------------------------------------------------------------------------------------ refresh con el cliente del vínculo
def test_el_refresh_usa_el_cliente_del_vinculo_y_no_el_de_public_origin(web, belo_settings, oauth, reader):  # noqa: F811
    client, c = web
    api = owner(client)
    sid = space_id(c)
    body = json.loads(payload())
    body["tokens"].pop("expires_in")
    body["tokens"]["expires_at"] = "2026-11-28T10:00:00.000Z"          # ya vencido para el reloj de pruebas
    assert cli(belo_settings, "import", "--space-id", sid, stdin=json.dumps(body))[0] == 0
    oauth.token_body = {"access_token": "access-NUEVO", "refresh_token": "refresh-NUEVO", "expires_in": 3600}

    assert api.get("/belo/summary").status_code == 200
    refresh = next(b for m, u, b in oauth.calls if u.endswith("/oauth/token"))
    assert refresh["grant_type"] == ["refresh_token"] and refresh["refresh_token"] == [REFRESH]
    assert refresh["client_id"] == [LOCAL_CLIENT]
    assert oauth.count("/oauth/register") == 0                          # no se registró un cliente para PUBLIC_ORIGIN
    assert reader.tokens[-1] == "access-NUEVO"
    t = stored(belo_settings, sid)                                      # el vínculo conserva su cliente tras renovar
    assert t["access_token"] == "access-NUEVO" and t["client_id"] == LOCAL_CLIENT and t["redirect_uri"] == LOCAL_REDIRECT


def test_un_vinculo_sin_cliente_guardado_se_renueva_con_el_de_la_instancia(web, belo_settings, oauth, clock):  # noqa: F811
    client, c = web
    api = owner(client)
    sid = space_id(c)
    legacy = {"access_token": ACCESS, "refresh_token": REFRESH, "expires_at": "2026-11-28T10:00:00.000Z", "scope": SCOPE}
    c.belo_link.store.save_tokens(sid, legacy, clock())
    oauth.token_body = {"access_token": "access-NUEVO", "expires_in": 3600}
    assert api.get("/belo/summary").status_code == 200
    refresh = next(b for m, u, b in oauth.calls if u.endswith("/oauth/token"))
    assert refresh["client_id"] == ["cid-1"] and oauth.count("/oauth/register") == 1
    assert stored(belo_settings, sid)["client_id"] == "cid-1"


@pytest.mark.parametrize("env", [{"APP_ENV": "prod"}, {"APP_ENV": "dev"}, {"APOYO_DATA_DIR": "/x", "BELO_TOKEN_KEY": " k "},
                                 {"APP_ENV": "prod", "APOYO_DB_PATH": "/a.sqlite", "APOYO_BELO_LINK_DB_PATH": "/b.sqlite"}])
def test_las_rutas_del_puente_coinciden_con_las_de_settings(monkeypatch, env):
    for k in ("APP_ENV", "APOYO_DATA_DIR", "APOYO_DB_PATH", "APOYO_BELO_LINK_DB_PATH", "BELO_TOKEN_KEY"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("SESSION_SALT", "salt")
    try:
        s = Settings.from_env()
    except Exception:  # noqa: BLE001 — la configuración exige otras variables en prod; solo importa el cálculo de rutas
        pytest.skip("Settings.from_env exige más variables en este entorno")
    p = Paths.from_env()
    assert (p.db_path, p.link_db_path, p.token_key) == (s.db_path, s.belo_link_db_path, s.belo_token_key)
