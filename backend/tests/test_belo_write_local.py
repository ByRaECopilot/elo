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


def test_una_conexion_ociosa_del_navegador_no_cuelga_el_cierre(script, tmp_path, capsys):
    """Chrome abre sockets especulativos que no mandan nada: ni la vuelta ni el cierre deben quedarse esperándolos."""
    import socket

    url_file, out_file, result = tmp_path / "url.txt", tmp_path / "out.json", {}
    argv = ["--port", "0", "--url-file", str(url_file), "--timeout", "5", "--space-id", "sp-1", "--out", str(out_file)]
    t = threading.Thread(target=lambda: result.update(code=script.run(
        argv, http_factory=lambda: httpx.Client(transport=httpx.MockTransport(Belo())))), daemon=True)
    t.start()
    for _ in range(100):
        if url_file.exists() and url_file.stat().st_size:
            break
        time.sleep(0.05)
    q = {k: v[0] for k, v in parse_qs(urlparse(url_file.read_text()).query).items()}
    idle = socket.create_connection(("127.0.0.1", urlparse(q["redirect_uri"]).port))
    try:
        assert httpx.get(q["redirect_uri"], params={"code": "code-1", "state": q["state"]}, timeout=5).status_code == 200
        t.join(15)
        assert not t.is_alive(), "el script se colgó cerrando el servidor de la vuelta"
        assert result["code"] == 0 and out_file.exists()
    finally:
        idle.close()
    shown = capsys.readouterr().out
    assert "3/5" in shown and "4/5" in shown and "5/5" in shown and WRITE_ACCESS not in shown


def test_ssh_caido_sale_con_codigo_distinto_de_cero(script, tmp_path, monkeypatch, capsys):
    import subprocess

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 255, stdout="", stderr="no route"))
    result, _, _ = run_flow(script, tmp_path, Belo(), ["--space-id", "sp-1", "--host", "u@h"])
    assert result["code"] == 255 and "código 255" in capsys.readouterr().out


def test_los_dos_puentes_comparten_el_servidor_de_la_vuelta(script, tmp_path):
    link = script._read_script()
    assert link.make_server is link._common.make_server and link._common.__name__ == "belo_callback"
    assert script.run.__globals__["_read_script"]().stop_server is link.stop_server


# ---------------------------------------------------------------------------------------------------- modo --paste
def run_paste(script, tmp_path, belo, paste_text, extra=(), fetcher=None, mutate=None):
    """Corre el script en --paste: espera la URL de autorización, deja en el archivo la URL pegada y devuelve el resultado."""
    url_file, paste_file, out_file, result = tmp_path / "url.txt", tmp_path / "paste.txt", tmp_path / "out.json", {}
    argv = ["--paste", "--paste-file", str(paste_file), "--port", "8765", "--url-file", str(url_file), *extra]
    t = threading.Thread(target=lambda: result.update(code=script.run(
        argv, http_factory=lambda: httpx.Client(transport=httpx.MockTransport(belo)), tools_fetcher=fetcher)))
    t.start()
    for _ in range(100):
        if url_file.exists() and url_file.stat().st_size:
            break
        time.sleep(0.05)
    q = {k: v[0] for k, v in parse_qs(urlparse(url_file.read_text()).query).items()}
    result["auth"] = q
    paste_file.write_text(paste_text(q) if callable(paste_text) else paste_text, encoding="utf-8")
    t.join(10)
    assert not t.is_alive()
    return result, out_file, paste_file, url_file


def test_paste_flujo_completo_sin_servidor_y_borra_el_archivo(script, tmp_path, capsys, monkeypatch):
    belo = Belo()
    result, out_file, paste_file, url_file = run_paste(
        script, tmp_path, belo,
        lambda q: f"http://localhost:8765/callback?code=code-PEGADO-1&state={q['state']}\n",
        ["--space-id", "sp-1", "--out", str(tmp_path / "out.json")])
    shown = capsys.readouterr().out
    assert result["code"] == 0 and result["auth"]["redirect_uri"] == "http://localhost:8765/callback"
    assert result["auth"]["scope"] == "vaults:read vaults:write" and result["auth"]["code_challenge_method"] == "S256"
    saved = json.loads(out_file.read_text())
    assert saved["tokens"]["access_token"] == WRITE_ACCESS
    token_call = [b for u, b in belo.calls if u.endswith("/oauth/token")][0]
    assert token_call["code"] == ["code-PEGADO-1"] and token_call["redirect_uri"] == ["http://localhost:8765/callback"]
    assert not paste_file.exists() and not url_file.exists()
    for n in ("1/5", "2/5", "3/5", "4/5", "5/5"):
        assert n in shown
    assert "code-PEGADO-1" not in shown and WRITE_ACCESS not in shown


def test_paste_no_levanta_servidor(script, tmp_path, monkeypatch):
    link = script._read_script()
    monkeypatch.setattr(script, "_read_script", lambda: link)
    monkeypatch.setattr(link, "make_server", lambda port: (_ for _ in ()).throw(AssertionError("sin servidor")))
    result, _, _, _ = run_paste(script, tmp_path, Belo(),
                                lambda q: f"http://localhost:8765/callback?code=c&state={q['state']}",
                                ["--space-id", "sp-1", "--out", str(tmp_path / "out.json")])
    assert result["code"] == 0


def test_paste_con_state_distinto_falla_sin_canjear(script, tmp_path, capsys):
    belo = Belo()
    result, out_file, paste_file, _ = run_paste(
        script, tmp_path, belo, "http://localhost:8765/callback?code=code-MALO&state=otro",
        ["--space-id", "sp-1", "--out", str(tmp_path / "out.json")])
    shown = capsys.readouterr().out
    assert result["code"] == 1 and "state" in shown and "code-MALO" not in shown
    assert not any(u.endswith("/oauth/token") for u, _ in belo.calls) and not out_file.exists() and not paste_file.exists()


def test_paste_con_error_sale_distinto_de_cero_con_el_mensaje(script, tmp_path, capsys):
    belo = Belo()
    result, out_file, paste_file, _ = run_paste(
        script, tmp_path, belo, "http://localhost:8765/callback?error=access_denied&state=x",
        ["--space-id", "sp-1", "--out", str(tmp_path / "out.json")])
    shown = capsys.readouterr().out
    assert result["code"] == 1 and "access_denied" in shown
    assert not any(u.endswith("/oauth/token") for u, _ in belo.calls) and not paste_file.exists()


def test_paste_url_sin_code_ni_error_falla(script, tmp_path, capsys):
    result, _, paste_file, _ = run_paste(script, tmp_path, Belo(), "http://localhost:8765/callback?foo=1",
                                         ["--space-id", "sp-1", "--out", str(tmp_path / "out.json")])
    assert result["code"] == 1 and "code ni error" in capsys.readouterr().out and not paste_file.exists()


def test_paste_archivo_que_nunca_llega_da_timeout_con_reloj_inyectado(script, tmp_path, capsys):
    now, sleeps = [0.0], []

    def clock():
        return now[0]

    def sleep(s):
        sleeps.append(s)
        now[0] += s

    paste_file = tmp_path / "paste.txt"
    code = script.run(["--paste", "--paste-file", str(paste_file), "--port", "8765", "--url-file", str(tmp_path / "url.txt"),
                       "--space-id", "sp-1", "--out", str(tmp_path / "out.json")],
                      http_factory=lambda: httpx.Client(transport=httpx.MockTransport(Belo())), clock=clock, sleep=sleep)
    assert code == 1 and "se acabó el tiempo" in capsys.readouterr().out
    assert set(sleeps) == {1.0} and 899 <= len(sleeps) <= 901      # polling cada 1 s, tope de 15 min
    assert not (tmp_path / "url.txt").exists() and not paste_file.exists()


def test_paste_ignora_un_archivo_viejo_de_otra_sesion(script, tmp_path):
    paste_file = tmp_path / "paste.txt"
    paste_file.write_text("http://localhost:8765/callback?code=viejo&state=viejo")
    now = [0.0]
    code = script.run(["--paste", "--paste-file", str(paste_file), "--port", "8765", "--url-file", str(tmp_path / "url.txt"),
                       "--space-id", "sp-1", "--out", str(tmp_path / "out.json")],
                      http_factory=lambda: httpx.Client(transport=httpx.MockTransport(Belo())),
                      clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    assert code == 1 and not paste_file.exists()                    # se descartó y esperó hasta el tope, no usó «viejo»


@pytest.mark.parametrize("text,expected", [
    ("http://localhost:8765/callback?code=a%2Bb&state=s1", {"code": "a+b", "state": "s1"}),
    ("  http://localhost:8765/callback?state=s1&code=c1#frag \n", {"code": "c1", "state": "s1"}),
    ("localhost:8765/callback?code=c&state=s", {"code": "c", "state": "s"}),
    ("?error=access_denied&state=s", {"error": "access_denied", "state": "s"})])
def test_parse_pasted_url(script, text, expected):
    assert script._read_script()._common.parse_pasted_url(text) == expected
