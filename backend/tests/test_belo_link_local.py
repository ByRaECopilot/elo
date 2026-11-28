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


def test_una_conexion_ociosa_del_navegador_no_cuelga_el_cierre(local, tmp_path, capsys):
    """Chrome abre sockets especulativos que no mandan nada: el servidor de la vuelta no debe quedarse esperándolos."""
    import socket

    belo = Belo()
    url_file = tmp_path / "url.txt"
    out_file = tmp_path / "out.json"
    result = {}
    t = threading.Thread(target=lambda: result.update(code=local.run(
        ["--space-id", "sp-1", "--port", "0", "--out", str(out_file), "--url-file", str(url_file), "--timeout", "5"],
        http_factory=lambda: httpx.Client(transport=httpx.MockTransport(belo)))), daemon=True)
    t.start()
    for _ in range(100):
        if url_file.exists() and url_file.stat().st_size:
            break
        time.sleep(0.05)
    q = {k: v[0] for k, v in parse_qs(urlparse(url_file.read_text()).query).items()}
    port = urlparse(q["redirect_uri"]).port
    idle = socket.create_connection(("127.0.0.1", port))                  # conecta y calla
    try:
        assert httpx.get(q["redirect_uri"], params={"code": "code-1", "state": q["state"]}, timeout=5).status_code == 200
        t.join(15)
        assert not t.is_alive(), "el script se colgó cerrando el servidor de la vuelta"
        assert result["code"] == 0 and out_file.exists()
    finally:
        idle.close()


def test_canje_con_scopes_nuevos_o_sin_scope_termina_y_muestra_progreso(local, tmp_path, capsys):
    for scope_in_response in ("account:read transactions:read vaults:read contacts:read deposits:read offline_access", None):
        belo = Belo()
        base = belo.__call__

        def with_scope(request, base=base, scope=scope_in_response):
            if str(request.url).endswith("/oauth/token"):
                body = {"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3600}
                if scope:
                    body["scope"] = scope
                return httpx.Response(200, json=body)
            return base(request)

        result, out_file, _ = run_flow(local, tmp_path, with_scope)
        assert result["code"] == 0 and json.loads(out_file.read_text())["tokens"]["scope"]
        shown = capsys.readouterr().out
        assert "3/5" in shown and "4/5" in shown and "5/5" in shown
        assert ACCESS not in shown and REFRESH not in shown


def test_un_canje_rechazado_sale_con_error_claro(local, tmp_path, capsys):
    belo = Belo()
    base = belo.__call__
    result, out_file, _ = run_flow(
        local, tmp_path, lambda r: httpx.Response(400, json={"error": "invalid_grant"}) if str(r.url).endswith("/oauth/token") else base(r))
    assert result["code"] == 1 and not out_file.exists()
    assert "canje del code: HTTP 400" in capsys.readouterr().out


def test_ssh_que_no_responde_sale_con_error_y_no_cuelga(local, monkeypatch, capsys):
    import subprocess

    def boom(*a, **k):
        raise subprocess.TimeoutExpired(a[0], 1)

    monkeypatch.setattr(subprocess, "run", boom)
    assert local.deliver_ssh("u@h", "sp-1", "{}") == 1
    assert "ssh no respondió" in capsys.readouterr().out


def test_ssh_con_fallo_reporta_codigo_y_stderr(local, monkeypatch, capsys):
    import subprocess

    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a[0], 255, stdout="", stderr="Permission denied (publickey)"))
    assert local.deliver_ssh("u@h", "sp-1", "{}") == 255
    shown = capsys.readouterr().out
    assert "código 255" in shown and "Permission denied" in shown


def test_paste_flujo_completo_de_lectura_sin_servidor(local, tmp_path, capsys):
    url_file, paste_file, out_file, result = tmp_path / "url.txt", tmp_path / "paste.txt", tmp_path / "out.json", {}
    belo = Belo()
    argv = ["--space-id", "sp-1", "--paste", "--paste-file", str(paste_file), "--port", "8765", "--out", str(out_file),
            "--url-file", str(url_file)]
    t = threading.Thread(target=lambda: result.update(code=local.run(
        argv, http_factory=lambda: httpx.Client(transport=httpx.MockTransport(belo)))))
    t.start()
    for _ in range(100):
        if url_file.exists() and url_file.stat().st_size:
            break
        time.sleep(0.05)
    q = {k: v[0] for k, v in parse_qs(urlparse(url_file.read_text()).query).items()}
    paste_file.write_text(f"http://localhost:8765/callback?code=code-P&state={q['state']}")
    t.join(10)
    assert result["code"] == 0 and q["redirect_uri"] == "http://localhost:8765/callback"
    assert next(b for u, b in belo.calls if u.endswith("/oauth/token"))["code"] == ["code-P"]
    assert json.loads(out_file.read_text())["tokens"]["access_token"] == ACCESS
    assert not paste_file.exists() and not url_file.exists()
    shown = capsys.readouterr().out
    assert "code-P" not in shown and ACCESS not in shown and REFRESH not in shown


def test_paste_con_error_en_la_url_sale_distinto_de_cero(local, tmp_path, capsys):
    paste_file = tmp_path / "paste.txt"
    paste_file.write_text("http://localhost:8765/callback?error=access_denied")
    # El archivo se descarta al arrancar (es de otra sesión): se escribe justo cuando aparece la URL de autorización.
    url_file, result = tmp_path / "url.txt", {}
    t = threading.Thread(target=lambda: result.update(code=local.run(
        ["--space-id", "sp-1", "--paste", "--paste-file", str(paste_file), "--port", "8765", "--out", str(tmp_path / "o.json"),
         "--url-file", str(url_file)], http_factory=lambda: httpx.Client(transport=httpx.MockTransport(Belo())))))
    t.start()
    for _ in range(100):
        if url_file.exists() and url_file.stat().st_size:
            break
        time.sleep(0.05)
    paste_file.write_text("http://localhost:8765/callback?error=access_denied")
    t.join(10)
    assert result["code"] == 1 and "access_denied" in capsys.readouterr().out
