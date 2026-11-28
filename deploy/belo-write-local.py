"""Puente de operador, vínculo de ESCRITURA: consentimiento con `vaults:read vaults:write`, lista de herramientas y entrega.

Corre en la PC del dueño. Hace el OAuth con un cliente loopback (registro dinámico, PKCE S256, redirect
http://localhost:<puerto>/callback), como `belo-link-local.py`, pero pidiendo SOLO permisos de alcancías y SIN
`offline_access`: el token dura lo que dura y se reconecta para cada sesión. Con ese token:

  --list-tools   imprime el nombre, el hash del `inputSchema` y el esquema de cada herramienta que belo ofrece
                 (nada más: ni tokens ni datos de la cuenta). Es lo que hay que pasarle a Atenea para fijar
                 `BELO_WRITE_TOOLS`.
  --space-id X   entrega el token al servidor: `ssh <host> "... python -m apoyo.vault_moves.operator import-write
                 --space-id X"` por stdin, o a un archivo 0600 con `--out`.

    uv run --with httpx --with mcp python app/deploy/belo-write-local.py --list-tools
    uv run --with httpx --with mcp python app/deploy/belo-write-local.py --list-tools --space-id <id> --host usuario@host

Con `--paste` (aprobar desde el celular) no se levanta servidor: la página de vuelta (localhost) falla en el celular,
pero su barra de direcciones trae la URL con `code` y `state`; esa URL se deja en `--paste-file`
(por defecto `%TEMP%\\belo-callback-url.txt`) y el script la lee (polling cada 1 s, tope de 15 min), la valida y la borra.

El script se niega a entregar un token cuyo scope traiga permisos de más (transferencias, swaps, offline_access); el
servidor lo vuelve a comprobar. NUNCA imprime tokens: solo rutas, avance, esquemas y la respuesta del servidor.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.util
import json
import os
import re
import secrets
import sys
import tempfile
import time
from pathlib import Path

WRITE_SCOPE = "vaults:read vaults:write"
ALLOWED_SCOPES = {"vaults:read", "vaults:write", "account:read", "transactions:read"}
HOST_ENV = "ELO_SSH_HOST"
REMOTE = ("cd /opt/elo && docker compose exec -T backend python -m apoyo.vault_moves.operator import-write "
          "--space-id {space_id}")
MCP_URL = "https://b2b.belo.app/mcp"
SPACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def schema_sha256(input_schema) -> str:
    """Misma regla que `apoyo.belo_write.tools.schema_sha256` (hay un test que las compara)."""
    canonical = json.dumps(input_schema, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _read_script():
    """Reutiliza el descubrimiento, el registro y el servidor de callback del puente de lectura."""
    path = Path(__file__).with_name("belo-link-local.py")
    spec = importlib.util.spec_from_file_location("belo_link_local", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.SCOPE = WRITE_SCOPE        # el registro y la URL de autorización toman el scope de este módulo global
    return mod


def exchange_write(http, ep: dict, client_id: str, redirect_uri: str, code: str, verifier: str, link) -> dict:
    """Canje del code. A diferencia del de lectura, no exige refresh_token (no se pide `offline_access`)."""
    r = http.post(ep["token"], data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri, "client_id": client_id,
        "code_verifier": verifier, "resource": ep["resource"]}, headers={"Accept": "application/json"})
    if r.status_code >= 400:
        raise link.LinkError(f"canje del code: HTTP {r.status_code}")
    data = r.json()
    if not data.get("access_token"):
        raise link.LinkError("belo no devolvió access_token")
    return {k: data[k] for k in ("access_token", "expires_in", "scope") if data.get(k) is not None}


def scope_problem(scope: str | None) -> str | None:
    granted = set((scope or WRITE_SCOPE).split())
    extra = sorted(granted - ALLOWED_SCOPES)
    if extra:
        return f"el token trae permisos de más: {', '.join(extra)}"
    if "vaults:write" not in granted:
        return "el token no trae vaults:write"
    return None


async def fetch_tools(access_token: str) -> list[dict]:
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with asyncio.timeout(60):
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {access_token}"}, timeout=30) as hc:
            async with streamable_http_client(MCP_URL, http_client=hc) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    res = await session.list_tools()
    out = []
    for t in res.tools:
        schema = getattr(t, "input_schema", None)
        if schema is None:
            schema = getattr(t, "inputSchema", None)
        out.append({"name": str(t.name), "schema_sha256": schema_sha256(schema), "inputSchema": schema})
    return sorted(out, key=lambda x: x["name"])


def run(argv: list[str], http_factory=None, tools_fetcher=None, clock=None, sleep=None) -> int:
    link = _read_script()
    say = link.say
    ap = argparse.ArgumentParser(description="Consentimiento de escritura de belo (alcancías) para Elo.")
    ap.add_argument("--list-tools", action="store_true", help="imprime nombre, hash y esquema de cada herramienta")
    ap.add_argument("--space-id", help="entrega el token a este espacio owner del servidor")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default=os.environ.get(HOST_ENV), help=f"destino ssh; si falta, se lee de ${HOST_ENV}")
    ap.add_argument("--out", type=Path, help="en vez de ssh, escribe el JSON a este archivo (0600)")
    ap.add_argument("--url-file", type=Path, default=Path(tempfile.gettempdir()) / "belo-write-auth-url.txt")
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--paste", action="store_true",
                    help="sin servidor local: espera la URL de la vuelta pegada en --paste-file (para aprobar desde el celular)")
    ap.add_argument("--paste-file", type=Path, default=link._common.default_paste_file(),
                    help="archivo donde aparece la URL pegada (por defecto %%TEMP%%/belo-callback-url.txt; máx. 15 min)")
    args = ap.parse_args(argv)
    if not args.list_tools and not args.space_id:
        say("error: pide --list-tools, --space-id o ambos")
        return 2
    if args.space_id and not SPACE_ID_RE.match(args.space_id):
        say("error: --space-id inválido")
        return 2
    import httpx

    http = http_factory() if http_factory else httpx.Client(timeout=link.HTTP_TIMEOUT, headers={"User-Agent": "Elo/1.0"})
    server = None
    try:
        if args.paste:
            link._common.discard(args.paste_file)      # un archivo viejo no debe pasar por la vuelta de esta sesión
            redirect_uri = f"http://localhost:{args.port}/callback"
        else:
            server, got = link.make_server(args.port)
            redirect_uri = f"http://localhost:{server.server_address[1]}/callback"
        with http:
            say("1/5 Descubriendo los servidores de belo...")
            ep = link.discover(http)
            say("2/5 Registrando el cliente loopback...")
            client_id = link.register_client(http, ep, redirect_uri)
            verifier, challenge = link.pkce_pair()
            state = secrets.token_urlsafe(32)
            link.write_private(args.url_file, link.authorize_url(ep, client_id, redirect_uri, state, challenge))
            say(f"URL de autorización escrita en: {args.url_file}")
            if args.paste:
                say(f"Ábrela en tu navegador y aprueba SOLO «{WRITE_SCOPE}». La página de vuelta dará error: es normal. "
                    f"Copia la URL completa de la barra de direcciones y déjala en {args.paste_file} (máx. 15 min).")
                code = link._common.wait_for_pasted_url(
                    args.paste_file, state, clock=clock or time.monotonic, sleep=sleep or time.sleep)
            else:
                say(f"Ábrela en TU navegador y aprueba SOLO «{WRITE_SCOPE}»; escucho en {redirect_uri} (máx. {int(args.timeout)} s).")
                code = link.wait_for_callback(got, state, args.timeout)
            say("3/5 Autorización recibida; canjeando el code por el token...")
            tokens = exchange_write(http, ep, client_id, redirect_uri, code, verifier, link)
            say(f"4/5 Canje correcto (scope: {tokens.get('scope') or WRITE_SCOPE}).")
    except link.LinkError as exc:
        say(f"error: {exc}")
        return 1
    except (httpx.HTTPError, OSError, ValueError) as exc:
        say(f"error: {type(exc).__name__}")
        return 1
    except Exception as exc:  # noqa: BLE001 - cualquier otro fallo sale con mensaje y código, nunca en silencio
        say(f"error inesperado: {type(exc).__name__}")
        return 1
    finally:
        if server:
            link.stop_server(server)
        link._common.discard(args.url_file)
        if args.paste:
            link._common.discard(args.paste_file)      # lleva el code: se borra pase lo que pase
    problem = scope_problem(tokens.get("scope"))
    if problem:
        say(f"error: {problem}. No se entrega ni se usa este token.")
        return 1
    say("5/5 Consentimiento verificado: solo permisos de alcancías.")
    if args.list_tools:
        try:
            tools = (tools_fetcher or (lambda t: asyncio.run(fetch_tools(t))))(tokens["access_token"])
        except Exception as exc:  # noqa: BLE001 — sin traza: podría arrastrar cabeceras
            say(f"error al listar herramientas: {type(exc).__name__}")
            return 1
        say(json.dumps({"tools": tools}, indent=2, ensure_ascii=False, sort_keys=True))
    if not args.space_id:
        return 0
    payload = json.dumps({"tokens": tokens})
    if args.out:
        link.write_private(args.out, payload)
        say(f"Token escrito en {args.out} (0600). Entrégalo con `import-write` y bórralo.")
        return 0
    if not args.host:
        say(f"error: falta el host ssh: usa --host usuario@host o define {HOST_ENV}=usuario@host (o usa --out)")
        return 2
    return link._common.deliver_ssh(args.host, REMOTE.format(space_id=args.space_id), payload)


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
