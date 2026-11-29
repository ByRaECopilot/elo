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
    def __init__(self, scope="vaults:read vaults:write", refresh=False, published=None):
        self.calls, self.scope, self.refresh, self.published = [], scope, refresh, published

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = json.loads(request.content) if request.content.startswith(b"{") else dict(parse_qs(request.content.decode()))
        self.calls.append((url, body))
        if url.endswith("/oauth-protected-resource"):
            md = dict(RESOURCE_MD)
            if self.published is not None:
                md["scopes_supported"] = self.published
            return httpx.Response(200, json=md)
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


# ---------------------------------------------------------------------------------------------------- modo --discover
PUBLISHED = ["account:read", "transactions:read", "vaults:read", "vaults:write", "transfers:write", "pix:write",
             "offline_access"]
SEND_SCHEMA = {"type": "object", "properties": {"to": {"type": "string"}, "amount": {"type": "string"}},
               "required": ["to", "amount"]}


def fake_tools(token):
    return [{"name": "belo_get_balances", "schema_sha256": "a" * 64, "inputSchema": {"type": "object"},
             "description": "Lee saldos", "annotations": {"readOnlyHint": True}},
            {"name": "belo_send_transfer", "schema_sha256": "b" * 64, "inputSchema": SEND_SCHEMA,
             "description": "Envía", "annotations": {"readOnlyHint": False}}]


def discover_flow(script, tmp_path, belo, extra=(), fetcher=fake_tools):
    tools_out = tmp_path / "docs" / "tools.json"
    result, out_file, url_file = run_flow(script, tmp_path, belo,
                                          ["--discover", "--tools-out", str(tools_out), *extra], fetcher=fetcher)
    return result, tools_out


def register_body(belo):
    return [b for u, b in belo.calls if u.endswith("/oauth/register")][0]


def test_discover_pide_lo_que_belo_publica_sin_vaults_write_ni_offline_access(script, tmp_path, capsys):
    belo = Belo(scope="account:read transfers:write", published=PUBLISHED)
    result, _ = discover_flow(script, tmp_path, belo)
    wanted = "account:read transactions:read vaults:read transfers:write pix:write"
    assert result["code"] == 0 and result["auth"]["scope"] == wanted
    assert register_body(belo)["scope"] == wanted
    assert "vaults:write" not in result["auth"]["scope"] and "offline_access" not in result["auth"]["scope"]


def test_discover_sin_scopes_publicados_o_con_no_scope_no_manda_scope(script, tmp_path):
    for belo, extra in ((Belo(published=None), []), (Belo(published=PUBLISHED), ["--no-scope"])):
        result, _ = discover_flow(script, tmp_path, belo, extra)
        assert result["code"] == 0 and "scope" not in result["auth"] and "scope" not in register_body(belo)


def test_discover_scope_explicito_nunca_lleva_vaults_write(script, tmp_path):
    belo = Belo(scope="transfers:write")
    result, _ = discover_flow(script, tmp_path, belo, ["--scope", "transfers:write vaults:write offline_access"])
    assert result["auth"]["scope"] == "transfers:write"


def test_discover_imprime_scope_y_esquema_de_escritura_y_guarda_el_listado(script, tmp_path, capsys):
    result, tools_out = discover_flow(script, tmp_path, Belo(scope="account:read transfers:write", published=PUBLISHED))
    shown = capsys.readouterr().out
    assert result["code"] == 0
    assert "scope concedido: account:read transfers:write" in shown
    printed = json.loads("{" + shown[shown.index('"write_tools"'):shown.index("Listado guardado")])
    assert [t["name"] for t in printed["write_tools"]] == ["belo_send_transfer"]
    assert printed["write_tools"][0]["input_schema"] == SEND_SCHEMA
    assert "[read ] belo_get_balances" in shown and WRITE_ACCESS not in shown and "code-1" not in shown
    saved = json.loads(tools_out.read_text(encoding="utf-8"))
    assert saved["granted_scope"] == "account:read transfers:write"
    assert [(t["name"], t["kind"]) for t in saved["tools"]] == [("belo_get_balances", "read"), ("belo_send_transfer", "write")]
    assert WRITE_ACCESS not in tools_out.read_text(encoding="utf-8")


def test_discover_sin_herramientas_de_escritura_avisa_que_marque_la_casilla(script, tmp_path, capsys):
    result, _ = discover_flow(script, tmp_path, Belo(scope="account:read"), fetcher=lambda t: fake_tools(t)[:1])
    assert result["code"] == 0 and "¿marcaste" in capsys.readouterr().out


def test_discover_entrega_por_ssh_con_discovery_y_el_scope_real(script, tmp_path, monkeypatch, capsys):
    import subprocess

    sent = {}

    def fake_run(cmd, **kw):
        sent.update(cmd=cmd, input=kw["input"])
        return subprocess.CompletedProcess(cmd, 0, stdout="vinculado", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    result, _ = discover_flow(script, tmp_path, Belo(scope="account:read transfers:write", published=PUBLISHED),
                              ["--space-id", "sp-1", "--host", "u@h"])
    assert result["code"] == 0
    assert sent["cmd"][-1].endswith("import-write --space-id sp-1 --discovery")
    tokens = json.loads(sent["input"])["tokens"]
    assert tokens["access_token"] == WRITE_ACCESS and tokens["scope"] == "account:read transfers:write"
    assert WRITE_ACCESS not in capsys.readouterr().out


def test_discover_sin_scope_informado_no_entrega_el_token(script, tmp_path, capsys):
    out_file = tmp_path / "out.json"
    result, _ = discover_flow(script, tmp_path, Belo(scope=None, published=None),
                              ["--no-scope", "--space-id", "sp-1", "--out", str(out_file)])
    assert result["code"] == 1 and not out_file.exists() and "no informó el scope" in capsys.readouterr().out


def test_discover_en_paste_pide_sin_vaults_write_y_no_levanta_servidor(script, tmp_path):
    belo = Belo(scope="transfers:write", published=PUBLISHED)
    result, _, _, _ = run_paste(script, tmp_path, belo, lambda q: f"http://localhost:8765/callback?code=c&state={q['state']}",
                                ["--discover", "--tools-out", str(tmp_path / "t.json")], fetcher=fake_tools)
    assert result["code"] == 0 and "vaults:write" not in result["auth"]["scope"]
    assert (tmp_path / "t.json").exists()


def test_scope_sin_discover_se_rechaza(script):
    assert script.run(["--list-tools", "--scope", "x"]) == 2
    assert script.run(["--discover", "--scope", "x", "--no-scope"]) == 2


@pytest.mark.parametrize("name,ann,kind", [
    ("belo_get_balances", None, "read"), ("belo_search_pix_recipients", None, "read"), ("belo_send_transfer", None, "write"),
    ("belo_pay_pix", {"readOnlyHint": False}, "write"), ("belo_convert", None, "write"),
    ("belo_get_x", {"readOnlyHint": False}, "write"), ("anything", {"readOnlyHint": True}, "read")])
def test_clasifica_lectura_y_escritura_y_lo_dudoso_es_escritura(script, name, ann, kind):
    assert script.tool_kind(name, ann) == kind


def test_say_no_revienta_en_una_consola_cp1252(script, monkeypatch):
    """La consola de Windows usa cp1252: «→» no existe allí. La salida se reconfigura a UTF-8 y lo que no se pueda, se reemplaza."""
    import io
    import sys

    buf = io.BytesIO()
    console = io.TextIOWrapper(buf, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stdout", console)
    script._read_script().say("belo→belo: enviar «transferencias» ✓")
    console.flush()
    assert "belo→belo".encode("utf-8") in buf.getvalue()


def test_say_reemplaza_lo_que_la_salida_no_puede_escribir(script, monkeypatch):
    import io
    import sys

    class Narrow(io.TextIOWrapper):
        def reconfigure(self, **kw):               # una salida que no admite UTF-8: se queda como está
            raise ValueError("no soportado")

    buf = io.BytesIO()
    console = Narrow(buf, encoding="ascii", errors="replace")
    monkeypatch.setattr(sys, "stdout", console)
    script._read_script().say("belo→belo")
    console.flush()
    assert buf.getvalue().startswith(b"belo") and b"belo" in buf.getvalue()


def test_clasifica_con_las_pistas_en_snake_case_que_guarda_el_catalogo(script):
    assert script.tool_kind("belo_preview_transfer", {"read_only_hint": False}) == "write"
    assert script.tool_kind("belo_get_transaction", {"read_only_hint": True}) == "read"


# ---------------------------------------------------------------------------------------------------- modo --transfers
TRANSFERS = "account:read transactions:read transfers:read transfers:initiate"


def transfers_flow(script, tmp_path, belo, extra=()):
    return run_flow(script, tmp_path, belo, ["--transfers", *extra])


def test_transfers_pide_exactamente_los_cuatro_permisos_aunque_belo_publique_mas(script, tmp_path):
    belo = Belo(scope=TRANSFERS, published=PUBLISHED)
    result, _, _ = transfers_flow(script, tmp_path, belo)
    assert result["code"] == 0 and result["auth"]["scope"] == TRANSFERS
    assert register_body(belo)["scope"] == TRANSFERS
    for extra in ("pix", "swaps", "vaults", "offline_access", "contacts"):
        assert extra not in result["auth"]["scope"]


def test_transfers_entrega_con_import_write_transfers_y_sin_imprimir_el_token(script, tmp_path, monkeypatch, capsys):
    import subprocess

    sent = {}

    def fake_run(cmd, **kw):
        sent.update(cmd=cmd, input=kw["input"])
        return subprocess.CompletedProcess(cmd, 0, stdout="vinculado", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    result, _, _ = transfers_flow(script, tmp_path, Belo(scope=TRANSFERS), ["--space-id", "sp-1", "--host", "u@h"])
    assert result["code"] == 0 and sent["cmd"][-1].endswith("import-write --space-id sp-1 --transfers")
    assert json.loads(sent["input"])["tokens"]["scope"] == TRANSFERS
    assert WRITE_ACCESS not in capsys.readouterr().out


@pytest.mark.parametrize("granted", [TRANSFERS + " pix:write", TRANSFERS + " swaps:execute", "account:read transfers:read",
                                     TRANSFERS + " offline_access", None])
def test_transfers_no_entrega_un_token_con_permisos_de_mas_o_sin_transfers_initiate(script, tmp_path, capsys, granted):
    out_file = tmp_path / "out.json"
    result, _, _ = transfers_flow(script, tmp_path, Belo(scope=granted), ["--space-id", "sp-1", "--out", str(out_file)])
    assert result["code"] == 1 and not out_file.exists() and WRITE_ACCESS not in capsys.readouterr().out


def test_transfers_no_se_combina_con_otros_modos(script):
    for other in (["--discover"], ["--list-tools"], ["--scope", "x"], ["--no-scope"]):
        assert script.run(["--transfers", *other]) == 2


# ---------------------------------------------------------------------------------------------------- modo --swaps
SWAPS = "account:read transactions:read swaps:execute"
BOTH = "account:read transactions:read transfers:read transfers:initiate swaps:execute"


def test_swaps_pide_exactamente_tres_permisos_aunque_belo_publique_mas(script, tmp_path):
    belo = Belo(scope=SWAPS, published=PUBLISHED)
    result, _, _ = run_flow(script, tmp_path, belo, ["--swaps"])
    assert result["code"] == 0 and result["auth"]["scope"] == SWAPS and register_body(belo)["scope"] == SWAPS
    for extra in ("transfers", "pix", "vaults", "offline_access", "contacts"):
        assert extra not in result["auth"]["scope"]


def test_transfers_y_swaps_combinados_piden_los_cinco_y_nada_mas(script, tmp_path):
    belo = Belo(scope=BOTH, published=PUBLISHED)
    result, _, _ = run_flow(script, tmp_path, belo, ["--transfers", "--swaps"])
    assert result["code"] == 0 and sorted(result["auth"]["scope"].split()) == sorted(BOTH.split())
    assert "pix" not in result["auth"]["scope"]


def test_swaps_entrega_con_import_write_swaps_y_sin_imprimir_el_token(script, tmp_path, monkeypatch, capsys):
    import subprocess

    sent = {}

    def fake_run(cmd, **kw):
        sent.update(cmd=cmd, input=kw["input"])
        return subprocess.CompletedProcess(cmd, 0, stdout="vinculado", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    result, _, _ = run_flow(script, tmp_path, Belo(scope=SWAPS), ["--swaps", "--space-id", "sp-1", "--host", "u@h"])
    assert result["code"] == 0 and sent["cmd"][-1].endswith("import-write --space-id sp-1 --swaps")
    assert json.loads(sent["input"])["tokens"]["scope"] == SWAPS and WRITE_ACCESS not in capsys.readouterr().out


def test_combinados_entregan_con_las_dos_banderas(script, tmp_path, monkeypatch):
    import subprocess

    sent = {}
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: sent.update(cmd=cmd) or subprocess.CompletedProcess(cmd, 0, "", ""))
    result, _, _ = run_flow(script, tmp_path, Belo(scope=BOTH),
                            ["--transfers", "--swaps", "--space-id", "sp-1", "--host", "u@h"])
    assert result["code"] == 0 and sent["cmd"][-1].endswith("import-write --space-id sp-1 --transfers --swaps")


@pytest.mark.parametrize("flags,granted", [
    (["--swaps"], SWAPS + " pix:write"), (["--swaps"], SWAPS + " transfers:initiate"), (["--swaps"], "account:read transactions:read"),
    (["--swaps"], SWAPS + " offline_access"), (["--swaps"], None),
    (["--transfers", "--swaps"], BOTH + " pix:write"), (["--transfers", "--swaps"], BOTH.replace(" swaps:execute", "")),
    (["--transfers"], SWAPS)])
def test_no_se_entrega_un_token_con_permisos_de_mas_o_sin_el_que_habilita_la_funcion(script, tmp_path, capsys, flags, granted):
    out_file = tmp_path / "out.json"
    result, _, _ = run_flow(script, tmp_path, Belo(scope=granted), [*flags, "--space-id", "sp-1", "--out", str(out_file)])
    assert result["code"] == 1 and not out_file.exists() and WRITE_ACCESS not in capsys.readouterr().out


def test_swaps_no_se_combina_con_los_otros_modos(script):
    for other in (["--discover"], ["--list-tools"], ["--scope", "x"], ["--no-scope"]):
        assert script.run(["--swaps", *other]) == 2
