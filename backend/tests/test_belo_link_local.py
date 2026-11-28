"""Script de la PC del operador (`deploy/belo-link-local.py`): flujo completo contra un belo simulado, sin red ni ssh."""

from __future__ import annotations

import importlib.util
import json
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from .test_belo_link import ACCESS, AUTH_MD, REFRESH, RESOURCE_MD

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "belo-link-local.py"


@pytest.fixture(scope="module")
def local():
    spec = importlib.util.spec_from_file_location("belo_link_local", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Belo:
    def __init__(self, register_status=201):
        self.calls, self.register_status = [], register_status

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = json.loads(request.content) if request.content.startswith(b"{") else dict(parse_qs(request.content.decode()))
        self.calls.append((url, body))
        if url.endswith("/oauth-protected-resource"):
            return httpx.Response(200, json=RESOURCE_MD)
        if url.endswith("/oauth-authorization-server"):
            return httpx.Response(200, json=AUTH_MD)
        if url.endswith("/oauth/register"):
            if self.register_status != 201:
                return httpx.Response(self.register_status, json={"error": "invalid_redirect_uri"})
            return httpx.Response(201, json={"client_id": "cid-LOCAL"})
        if url.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3600})
        return httpx.Response(404)


def run_flow(local, tmp_path, belo, extra=(), callback=True):
    url_file = tmp_path / "url.txt"
    out_file = tmp_path / "out.json"
    result = {}

    def target():
        result["code"] = local.run(["--space-id", "sp-1", "--port", "0", "--out", str(out_file), "--url-file", str(url_file),
                                    "--timeout", "5", *extra],
                                   http_factory=lambda: httpx.Client(transport=httpx.MockTransport(belo)))

    t = threading.Thread(target=target)
    t.start()
    if callback:
        for _ in range(100):
            if url_file.exists() and url_file.stat().st_size:
                break
            time.sleep(0.05)
        q = {k: v[0] for k, v in parse_qs(urlparse(url_file.read_text()).query).items()}
        result["auth"] = q
        r = httpx.get(q["redirect_uri"], params={"code": "code-1", "state": q["state"]})
        assert r.status_code == 200
    t.join(10)
    return result, out_file, url_file


def test_flujo_completo_escribe_url_scope_y_json_privado(local, tmp_path, capsys):
    belo = Belo()
    result, out_file, url_file = run_flow(local, tmp_path, belo)
    assert result["code"] == 0
    q = result["auth"]
    assert q["scope"] == "account:read transactions:read vaults:read contacts:read deposits:read offline_access"
    assert q["code_challenge_method"] == "S256" and q["client_id"] == "cid-LOCAL" and q["resource"] == "https://b2b.belo.app"
    assert q["redirect_uri"].startswith("http://localhost:") and q["redirect_uri"].endswith("/callback")
    reg = next(b for u, b in belo.calls if u.endswith("/oauth/register"))
    assert reg["client_name"] == "Elo" and reg["redirect_uris"] == [q["redirect_uri"]]
    token_form = next(b for u, b in belo.calls if u.endswith("/oauth/token"))
    assert token_form["code"] == ["code-1"] and token_form["client_id"] == ["cid-LOCAL"]
    saved = json.loads(out_file.read_text())
    assert saved["client_id"] == "cid-LOCAL" and saved["redirect_uri"] == q["redirect_uri"]
    assert saved["tokens"]["access_token"] == ACCESS and saved["tokens"]["refresh_token"] == REFRESH
    assert not url_file.exists()                                         # la URL temporal no se deja
    shown = capsys.readouterr().out
    assert ACCESS not in shown and REFRESH not in shown and "code-1" not in shown


def test_un_state_ajeno_aborta_sin_canjear(local, tmp_path, capsys):
    belo = Belo()
    url_file = tmp_path / "url.txt"
    result = {}
    t = threading.Thread(target=lambda: result.update(code=local.run(
        ["--space-id", "sp-1", "--port", "0", "--out", str(tmp_path / "o.json"), "--url-file", str(url_file), "--timeout", "5"],
        http_factory=lambda: httpx.Client(transport=httpx.MockTransport(belo)))))
    t.start()
    for _ in range(100):
        if url_file.exists() and url_file.stat().st_size:
            break
        time.sleep(0.05)
    q = {k: v[0] for k, v in parse_qs(urlparse(url_file.read_text()).query).items()}
    httpx.get(q["redirect_uri"], params={"code": "c", "state": "otro"})
    t.join(10)
    assert result["code"] == 1 and not (tmp_path / "o.json").exists()
    assert not any(u.endswith("/oauth/token") for u, _ in belo.calls)


def test_un_registro_rechazado_se_reporta_sin_escribir_nada(local, tmp_path, capsys):
    result, out_file, url_file = run_flow(local, tmp_path, Belo(register_status=400), callback=False)
    assert result["code"] == 1 and not out_file.exists() and not url_file.exists()
    assert "invalid_redirect_uri" in capsys.readouterr().out


def test_space_id_con_caracteres_de_shell_se_rechaza(local):
    assert local.run(["--space-id", "x; rm -rf /"]) == 2
