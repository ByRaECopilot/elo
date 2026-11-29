"""Puente de operador, vínculo de ESCRITURA de belo. Tres modos, del menor al mayor privilegio.

Corre en la PC del dueño. Hace el OAuth con un cliente loopback (registro dinámico, PKCE S256, redirect
http://localhost:<puerto>/callback), como `belo-link-local.py`, y SIN `offline_access`: el token dura lo que dura y se
reconecta para cada sesión. NUNCA imprime tokens: solo rutas, avance, esquemas y la respuesta del servidor.

  (sin modo)     consentimiento con `vaults:read vaults:write` (mover a una alcancía). belo no ofrece ese permiso: queda por si
                 algún día lo ofrece.
    --list-tools   imprime el nombre, el hash del `inputSchema` y el esquema de cada herramienta que belo ofrece.
    --space-id X   entrega el token al servidor (`import-write`, que solo admite permisos de alcancías).

  --transfers    MÍNIMO PRIVILEGIO para las órdenes con transferencia (F-27): pide EXACTAMENTE `account:read transactions:read
                 transfers:read transfers:initiate`, nada de Pix ni swap.
  --swaps        MÍNIMO PRIVILEGIO para las órdenes de cambio de moneda USDT↔soles (F-29): pide EXACTAMENTE `account:read
                 transactions:read swaps:execute`, nada de transferencias ni Pix.
                 Se pueden combinar (`--transfers --swaps`): los cinco permisos juntos y nada más. Con cualquiera de los dos el
                 script se niega a entregar un token cuyo scope traiga algo fuera de lo pedido o no traiga el permiso que
                 habilita la función (`transfers:initiate` / `swaps:execute`); el servidor lo vuelve a comprobar
                 (`import-write --transfers` / `--swaps`). Son los modos que se usan para encender las órdenes.

  --discover     DESCUBRIMIENTO: pide lo que belo publica y lista las herramientas reales (ver más abajo). Su token puede traer
                 permisos de más (Pix, swap) y solo se entrega con `import-write --discovery`: úsalo para descubrir, no para
                 operar.

    uv run --with httpx --with mcp python app/deploy/belo-write-local.py --transfers --paste --space-id <id> --host usuario@host

Con `--paste` (aprobar desde el celular) no se levanta servidor: la página de vuelta (localhost) falla en el celular,
pero su barra de direcciones trae la URL con `code` y `state`; esa URL se deja en `--paste-file`
(por defecto %TEMP%/belo-callback-url.txt) y el script la lee (polling cada 1 s, tope de 15 min), la valida y la borra.

MODO `--discover` (descubrimiento de las escrituras que belo SÍ ofrece: pagos con Pix, convertir, enviar transferencias)
------------------------------------------------------------------------------------------------------------------
La pantalla de consentimiento de belo ofrece esas escrituras desmarcadas por defecto y no ofrece ninguna para mover dinero a
una alcancía, así que este modo NO fija `vaults:write`. Pide el consentimiento con los scopes que belo publica en sus
metadatos (sin `offline_access` ni `vaults:write`), o con `--scope "a b"`, o sin scope con `--no-scope`; así belo muestra la
pantalla completa y el dueño marca «Enviar transferencias» (y lo que quiera) con su propia mano. Después:

  * imprime el scope concedido y, de cada herramienta de escritura que el MCP lista, su nombre, su hash y su `inputSchema`;
  * guarda el listado completo (lecturas y escrituras) en `docs/belo-mcp-tools.json` (`--tools-out` lo cambia), que es lo que
    se usa para integrar las órdenes;
  * con `--space-id` entrega el token cifrado al servidor igual que hoy (ssh + stdin, `import-write --discovery`, que lo
    guarda con `BELO_WRITE_TOKEN_KEY`).

    uv run --with httpx --with mcp python app/deploy/belo-write-local.py --discover --paste --space-id <id> --host usuario@host

Si el listado trae esquemas con datos de la cuenta, revísalo antes de commitearlo. NUNCA imprime tokens.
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
from datetime import UTC, datetime
from pathlib import Path

WRITE_SCOPE = "vaults:read vaults:write"
ALLOWED_SCOPES = {"vaults:read", "vaults:write", "account:read", "transactions:read"}
HOST_ENV = "ELO_SSH_HOST"
REMOTE = ("cd /opt/elo && docker compose exec -T backend python -m apoyo.vault_moves.operator import-write "
          "--space-id {space_id}")
MCP_URL = "https://b2b.belo.app/mcp"
SPACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# Modo --discover
DISCOVER_REMOTE = REMOTE + " --discovery"
# Modos --transfers y --swaps: los únicos permisos que Elo pide para las órdenes con dinero real
BASE_SCOPE = ("account:read", "transactions:read")
TRANSFERS_ONLY = ("transfers:read", "transfers:initiate")
SWAPS_ONLY = ("swaps:execute",)
TRANSFERS_SCOPE = " ".join(BASE_SCOPE + TRANSFERS_ONLY)
SWAPS_SCOPE = " ".join(BASE_SCOPE + SWAPS_ONLY)


def limited_scope(transfers: bool, swaps: bool) -> str:
    """El scope EXACTO que se pide en los modos de mínimo privilegio."""
    return " ".join(BASE_SCOPE + (TRANSFERS_ONLY if transfers else ()) + (SWAPS_ONLY if swaps else ()))


def limited_remote(space_id: str, transfers: bool, swaps: bool) -> str:
    return REMOTE.format(space_id=space_id) + (" --transfers" if transfers else "") + (" --swaps" if swaps else "")
DEFAULT_TOOLS_OUT = Path(__file__).resolve().parent.parent / "docs" / "belo-mcp-tools.json"
SCOPE_NAME_RE = re.compile(r"^[A-Za-z0-9:._-]{1,64}$")
NEVER_REQUEST = frozenset({"offline_access", "vaults:write"})     # sin refresh token, y ese permiso no existe en belo
READ_PREFIXES = ("get_", "list_", "read_", "search_", "find_", "view_", "show_", "fetch_", "lookup_", "quote_", "check_")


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


def transfers_scope_problem(scope: str | None, transfers: bool = True, swaps: bool = False) -> str | None:
    """El token de las órdenes trae el permiso que habilita cada función pedida (`transfers:initiate`, `swaps:execute`) y nada
    fuera de lo pedido."""
    granted = set((scope or "").split())
    if not granted:
        return "belo no informó el scope concedido"
    extra = sorted(granted - set(limited_scope(transfers, swaps).split()))
    if extra:
        return f"el token trae permisos de más: {', '.join(extra)}"
    if transfers and "transfers:initiate" not in granted:
        return "el token no trae transfers:initiate (¿marcaste «Enviar transferencias»?)"
    if swaps and "swaps:execute" not in granted:
        return "el token no trae swaps:execute (¿marcaste «Convertir entre monedas»?)"
    return None


def discover_scope_problem(scope: str | None) -> str | None:
    """Forma del scope concedido en el modo --discover: no se limita a un conjunto (la idea es ver lo que belo concede),
    pero un valor vacío o con caracteres raros no se entrega."""
    names = (scope or "").split()
    if not names:
        return "belo no informó el scope concedido"
    if len(names) > 24 or not all(SCOPE_NAME_RE.match(n) for n in names):
        return "el scope concedido no tiene forma de lista de nombres"
    return None


def requested_scope(published: list[str], explicit: str | None, no_scope: bool) -> str:
    """Scope que se pide en --discover: nada (`--no-scope`), el indicado (`--scope`) o lo que belo publica, sin
    `offline_access` ni `vaults:write`. Cadena vacía = no se manda el parámetro."""
    if no_scope:
        return ""
    if explicit is not None:
        return " ".join(n for n in explicit.split() if n not in NEVER_REQUEST)
    return " ".join(n for n in published if n not in NEVER_REQUEST)


def tool_kind(name: str, annotations: dict | None) -> str:
    """`read` o `write`. La pista `readOnlyHint` de belo manda; sin ella, por el prefijo del nombre. Lo dudoso es `write`."""
    ann = annotations or {}
    hint = ann.get("readOnlyHint", ann.get("read_only_hint"))
    if hint is True:
        return "read"
    if hint is False:
        return "write"
    bare = name.lower().removeprefix("belo_")
    return "read" if bare.startswith(READ_PREFIXES) else "write"


def build_catalog(tools: list[dict], granted_scope: str, now: datetime | None = None) -> dict:
    """Listado para integrar: todas las herramientas con su clase, hash y esquema. Sin tokens ni datos de la cuenta."""
    items = []
    for t in sorted(tools, key=lambda x: x["name"]):
        items.append({"name": t["name"], "kind": tool_kind(t["name"], t.get("annotations")),
                      "schema_sha256": t.get("schema_sha256") or schema_sha256(t.get("inputSchema")),
                      "description": t.get("description"), "annotations": t.get("annotations"),
                      "inputSchema": t.get("inputSchema")})
    return {"captured_at": (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ"), "mcp_url": MCP_URL,
            "granted_scope": granted_scope, "tools": items}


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
        ann = getattr(t, "annotations", None)
        ann = ann.model_dump(exclude_none=True) if hasattr(ann, "model_dump") else (ann or None)
        desc = getattr(t, "description", None)
        out.append({"name": str(t.name), "schema_sha256": schema_sha256(schema), "inputSchema": schema,
                    "description": str(desc)[:600] if desc else None, "annotations": ann})
    return sorted(out, key=lambda x: x["name"])


def _discover_finish(args, link, tokens: dict, granted: str, tools_fetcher) -> int:
    """Parte final del modo --discover: lista las herramientas, guarda el catálogo y entrega el token. Nunca imprime tokens."""
    say = link.say
    problem = discover_scope_problem(granted)
    if "offline_access" in granted.split():
        say("aviso: belo concedió offline_access; Elo no lo pidió y descarta el refresh token.")
    try:
        tools = (tools_fetcher or (lambda t: asyncio.run(fetch_tools(t))))(tokens["access_token"])
    except Exception as exc:  # noqa: BLE001 — sin traza: podría arrastrar cabeceras
        say(f"error al listar herramientas: {type(exc).__name__}")
        return 1
    catalog = build_catalog(tools, granted)
    writes = [t for t in catalog["tools"] if t["kind"] == "write"]
    say(f"5/5 Scope concedido: {granted or '(belo no lo informó)'}. El MCP lista {len(catalog['tools'])} herramientas "
        f"({len(writes)} de escritura).")
    for t in catalog["tools"]:
        say(f"  [{t['kind']:5}] {t['name']}  sha256={t['schema_sha256'][:12]}")
    if writes:
        say(json.dumps({"write_tools": [{"name": t["name"], "schema_sha256": t["schema_sha256"],
                                         "input_schema": t["inputSchema"]} for t in writes]},
                       indent=2, ensure_ascii=False, sort_keys=True))
    else:
        say("belo no listó ninguna herramienta de escritura: ¿marcaste «Enviar transferencias» (o lo que quieras usar) "
            "en la pantalla?")
    args.tools_out.parent.mkdir(parents=True, exist_ok=True)
    args.tools_out.write_text(json.dumps(catalog, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    say(f"Listado guardado en {args.tools_out}. Revísalo antes de commitearlo.")
    if not args.space_id:
        return 0
    if problem:
        say(f"error: {problem}. No se entrega este token.")
        return 1
    payload = json.dumps({"tokens": tokens})
    if args.out:
        link.write_private(args.out, payload)
        say(f"Token escrito en {args.out} (0600). Entrégalo con `import-write --discovery` y bórralo.")
        return 0
    if not args.host:
        say(f"error: falta el host ssh: usa --host usuario@host o define {HOST_ENV}=usuario@host (o usa --out)")
        return 2
    return link._common.deliver_ssh(args.host, DISCOVER_REMOTE.format(space_id=args.space_id), payload)


def _transfers_finish(args, link, tokens: dict, granted: str) -> int:
    """Modos --transfers / --swaps: comprueba que el token sea de mínimo privilegio y lo entrega. Nunca imprime tokens."""
    say = link.say
    problem = transfers_scope_problem(granted, args.transfers, args.swaps)
    if problem:
        say(f"error: {problem}. No se entrega ni se usa este token.")
        return 1
    say(f"5/5 Scope concedido: {granted}. Solo permisos de transferencia.")
    if not args.space_id:
        return 0
    payload = json.dumps({"tokens": tokens})
    if args.out:
        link.write_private(args.out, payload)
        say(f"Token escrito en {args.out} (0600). Entrégalo con `import-write{' --transfers' if args.transfers else ''}{' --swaps' if args.swaps else ''}` y bórralo.")
        return 0
    if not args.host:
        say(f"error: falta el host ssh: usa --host usuario@host o define {HOST_ENV}=usuario@host (o usa --out)")
        return 2
    return link._common.deliver_ssh(args.host, limited_remote(args.space_id, args.transfers, args.swaps), payload)


def run(argv: list[str], http_factory=None, tools_fetcher=None, clock=None, sleep=None) -> int:
    link = _read_script()
    say = link.say
    ap = argparse.ArgumentParser(description="Consentimiento de escritura de belo (alcancías) para Elo.")
    ap.add_argument("--list-tools", action="store_true", help="imprime nombre, hash y esquema de cada herramienta")
    ap.add_argument("--transfers", action="store_true",
                    help="mínimo privilegio para las órdenes con transferencia: pide solo account:read transactions:read "
                         "transfers:read transfers:initiate")
    ap.add_argument("--swaps", action="store_true",
                    help="mínimo privilegio para las órdenes de cambio USDT↔soles: pide solo account:read transactions:read "
                         "swaps:execute (combinable con --transfers)")
    ap.add_argument("--discover", action="store_true",
                    help="descubre las escrituras que belo ofrece (Pix, convertir, transferir): consentimiento SIN vaults:write")
    ap.add_argument("--scope", help="con --discover: scopes a pedir, separados por espacios (por defecto, los que belo publica)")
    ap.add_argument("--no-scope", action="store_true", help="con --discover: no mandar scope; belo decide qué ofrecer")
    ap.add_argument("--tools-out", type=Path, default=DEFAULT_TOOLS_OUT,
                    help="con --discover: dónde guardar el listado de herramientas (por defecto docs/belo-mcp-tools.json)")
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
    limited = args.transfers or args.swaps
    if limited and (args.discover or args.list_tools or args.scope is not None or args.no_scope):
        say("error: --transfers y --swaps piden un scope fijo y no se combinan con --discover, --list-tools, --scope ni --no-scope")
        return 2
    if not limited and not args.discover and not args.list_tools and not args.space_id:
        say("error: pide --transfers, --swaps, --discover, --list-tools, --space-id o varios")
        return 2
    if not args.discover and (args.scope is not None or args.no_scope):
        say("error: --scope y --no-scope solo valen con --discover")
        return 2
    if args.scope is not None and args.no_scope:
        say("error: --scope y --no-scope se excluyen")
        return 2
    if args.space_id and not SPACE_ID_RE.match(args.space_id):
        say("error: --space-id inválido")
        return 2
    import httpx

    http = http_factory() if http_factory else httpx.Client(timeout=link.HTTP_TIMEOUT, headers={"User-Agent": "Elo/1.0"})
    server = None
    asked = WRITE_SCOPE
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
            if limited:
                asked = limited_scope(args.transfers, args.swaps)
                say(f"Pido solo: {asked}.")
            if args.discover:
                asked = requested_scope(ep.get("scopes") or [], args.scope, args.no_scope)
                say(f"Scopes que belo publica: {' '.join(ep.get('scopes') or []) or '(ninguno)'}")
                say(f"Pido: {asked or '(sin scope: belo decide qué ofrecer)'}; nunca offline_access ni vaults:write.")
            say("2/5 Registrando el cliente loopback...")
            client_id = link.register_client(http, ep, redirect_uri, asked)
            verifier, challenge = link.pkce_pair()
            state = secrets.token_urlsafe(32)
            link.write_private(args.url_file, link.authorize_url(ep, client_id, redirect_uri, state, challenge, asked))
            say(f"URL de autorización escrita en: {args.url_file}")
            ask_text = ("revisa la pantalla completa y marca solo lo que quieras que Elo use (las escrituras vienen desmarcadas)"
                        if args.discover else
                        "marca solo " + " y ".join(
                            n for n, on in (("«Enviar transferencias»", args.transfers),
                                            ("«Convertir entre monedas»", args.swaps)) if on)
                        + " (y deja lo demás desmarcado)" if limited
                        else f"aprueba SOLO «{WRITE_SCOPE}»")
            if args.paste:
                say(f"Ábrela en tu navegador y {ask_text}. La página de vuelta dará error: es normal. "
                    f"Copia la URL completa de la barra de direcciones y déjala en {args.paste_file} (máx. 15 min).")
                code = link._common.wait_for_pasted_url(
                    args.paste_file, state, clock=clock or time.monotonic, sleep=sleep or time.sleep)
            else:
                say(f"Ábrela en TU navegador y {ask_text}; escucho en {redirect_uri} (máx. {int(args.timeout)} s).")
                code = link.wait_for_callback(got, state, args.timeout)
            say("3/5 Autorización recibida; canjeando el code por el token...")
            tokens = exchange_write(http, ep, client_id, redirect_uri, code, verifier, link)
            granted = tokens.get("scope") or ("" if args.discover or limited else WRITE_SCOPE)
            say(f"4/5 Canje correcto (scope concedido: {granted or '(belo no lo informó)'}).")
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
    if args.discover:
        return _discover_finish(args, link, tokens, granted, tools_fetcher)
    if limited:
        return _transfers_finish(args, link, tokens, granted)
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
