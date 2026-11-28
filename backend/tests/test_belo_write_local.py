"""Script de la PC del dueño (`deploy/belo-write-local.py`): consentimiento de escritura y lista de herramientas contra un
belo simulado, sin red ni ssh. Solo se piden permisos de alcancías y nunca se imprimen tokens."""

from __future__ import annotations

import importlib.util
import json
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from .test_belo_link import AUTH_MD, RESOURCE_MD

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "belo-write-local.py"
WRITE_ACCESS = "write-access-SECRETO-9"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("belo_write_local", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Belo:
    def __init__(self, scope="vaults:read vaults:write", refresh=False):
        self.calls, self.scope, self.refresh = [], scope, refresh

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = json.loads(request.content) if request.content.startswith(b"{") else dict(parse_qs(request.content.decode()))
        self.calls.append((url, body))
        if url.endswith("/oauth-protected-resource"):
            return httpx.Response(200, json=RESOURCE_MD)
        if url.endswith("/oauth-authorization-server"):
            return httpx.Response(200, json=AUTH_MD)
        if url.endswith("/oauth/register"):
            return httpx.Response(201, json={"client_id": "cid-W"})
        if url.endswith("/oauth/token"):
            data = {"access_token": WRITE_ACCESS, "expires_in": 3600, "scope": self.scope}
            return httpx.Response(200, json={**data, **({"refresh_token": "r"} if self.refresh else {})})
        return httpx.Response(404)


def run_flow(script, tmp_path, belo, extra=(), fetcher=None):
    url_file, out_file, result = tmp_path / "url.txt", tmp_path / "out.json", {}
    argv = ["--port", "0", "--url-file", str(url_file), "--timeout", "5", *extra]
    t = threading.Thread(target=lambda: result.update(code=script.run(
        argv, http_factory=lambda: httpx.Client(transport=httpx.MockTransport(belo)), tools_fetcher=fetcher)))
    t.start()
    for _ in range(100):
        if url_file.exists() and url_file.stat().st_size:
            break
        time.sleep(0.05)
    q = {k: v[0] for k, v in parse_qs(urlparse(url_file.read_text()).query).items()}
    result["auth"] = q
    assert httpx.get(q["redirect_uri"], params={"code": "code-1", "state": q["state"]}).status_code == 200
    t.join(10)
    return result, out_file, url_file


def test_pide_solo_permisos_de_alcancias_y_sin_offline_access(script, tmp_path, capsys):
    result, _, url_file = run_flow(script, tmp_path, Belo(), ["--list-tools"], fetcher=lambda tok: [])
    assert result["code"] == 0 and result["auth"]["scope"] == "vaults:read vaults:write"
    assert "offline_access" not in result["auth"]["scope"] and not url_file.exists()


def test_lista_nombres_hash_y_esquema_sin_imprimir_tokens(script, tmp_path, capsys):
    seen = []
    schema = {"type": "object", "properties": {"vaultId": {"type": "string"}}}

    def fetcher(token):
        seen.append(token)
        return [{"name": "vault_deposit", "schema_sha256": script.schema_sha256(schema), "inputSchema": schema}]

    result, _, _ = run_flow(script, tmp_path, Belo(), ["--list-tools"], fetcher=fetcher)
    shown = capsys.readouterr().out
    assert result["code"] == 0 and seen == [WRITE_ACCESS]
    printed = json.loads(shown[shown.index("{\n"):])
    assert printed["tools"][0]["name"] == "vault_deposit" and printed["tools"][0]["inputSchema"] == schema
    assert WRITE_ACCESS not in shown and "code-1" not in shown


@pytest.mark.parametrize("scope", ["vaults:read vaults:write transfers:initiate", "vaults:write swaps:execute",
                                   "vaults:read vaults:write offline_access", "vaults:read"])
def test_un_token_con_permisos_de_mas_no_se_usa_ni_se_entrega(script, tmp_path, capsys, scope):
    called = []
    result, out_file, _ = run_flow(script, tmp_path, Belo(scope=scope),
                                   ["--list-tools", "--space-id", "sp-1", "--out", str(tmp_path / "out.json")],
                                   fetcher=lambda tok: called.append(tok) or [])
    shown = capsys.readouterr().out
    assert result["code"] == 1 and called == [] and not out_file.exists() and WRITE_ACCESS not in shown


def test_entrega_a_archivo_privado_sin_refresh_token_obligatorio(script, tmp_path, capsys):
    result, out_file, _ = run_flow(script, tmp_path, Belo(), ["--space-id", "sp-1", "--out", str(tmp_path / "out.json")])
    saved = json.loads(out_file.read_text())
    assert result["code"] == 0 and saved["tokens"]["access_token"] == WRITE_ACCESS
    assert saved["tokens"]["scope"] == "vaults:read vaults:write"
    assert WRITE_ACCESS not in capsys.readouterr().out


def test_sin_accion_o_con_space_id_peligroso_se_rechaza(script):
    assert script.run([]) == 2
    assert script.run(["--space-id", "x; rm -rf /"]) == 2
