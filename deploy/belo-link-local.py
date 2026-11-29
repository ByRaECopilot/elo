"""Puente de operador: vincula tu cuenta belo a tu espacio de Elo en producción, sin pasar por el flujo web.

Corre en la PC del operador. Hace el OAuth de SOLO LECTURA contra belo con un cliente loopback (registro dinámico,
PKCE S256, redirect http://localhost:<puerto>/callback), escribe la URL de autorización en un archivo (no abre el
navegador), espera la vuelta con el code, canjea los tokens y los entrega al servidor:

    uv run --with httpx python app/deploy/belo-link-local.py --space-id <id>

Por defecto los envía por stdin a `ssh <host> "cd /opt/elo && docker compose exec -T backend python -m
apoyo.belo.operator import --space-id <id>"`. Con `--out ARCHIVO` los escribe ahí (permisos 0600) para entregarlos tú.
Los ids de espacio se listan con `python -m apoyo.belo.operator spaces` (ver el README).

Este script NUNCA imprime tokens: solo rutas, el avance y la respuesta del servidor («vinculado» o un error).
"""

from __future__ import annotations

import argparse
import base64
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
from urllib.parse import urlencode

import httpx

RESOURCE_METADATA_URL = "https://b2b.belo.app/.well-known/oauth-protected-resource"
SCOPE = "account:read transactions:read vaults:read contacts:read deposits:read offline_access"
CLIENT_NAME = "Elo"
HTTP_TIMEOUT = httpx.Timeout(20.0, connect=10.0)
HOST_ENV = "ELO_SSH_HOST"
REMOTE = "cd /opt/elo && docker compose exec -T backend python -m apoyo.belo.operator import --space-id {space_id}"
SPACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _load_common():
    """Piezas comunes (servidor de la vuelta, espera, ssh): se cargan por ruta porque con `python -I` el directorio del
    script no está en `sys.path`."""
    name = "belo_callback"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("belo_callback.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_common = _load_common()
LinkError = _common.LinkError
say = _common.say
make_server = _common.make_server
stop_server = _common.stop_server
wait_for_callback = _common.wait_for_callback


# ---------------------------------------------------------------------------------------------------- OAuth
def discover(http: httpx.Client) -> dict:
    rm = http.get(RESOURCE_METADATA_URL)
    if rm.status_code != 200:
        raise LinkError(f"metadatos del recurso: HTTP {rm.status_code}")
    rmj = rm.json()
    servers = rmj.get("authorization_servers") or []
    if not servers:
        raise LinkError("el recurso no declara servidor de autorización")
    am = http.get(f"{str(servers[0]).rstrip('/')}/.well-known/oauth-authorization-server")
    if am.status_code != 200:
        raise LinkError(f"metadatos del servidor de autorización: HTTP {am.status_code}")
    amj = am.json()
    try:
        return {"resource": str(rmj.get("resource") or "https://b2b.belo.app").rstrip("/"),
                "authorize": amj["authorization_endpoint"], "token": amj["token_endpoint"],
                "register": amj["registration_endpoint"],
                "scopes": published_scopes(rmj, amj)}
    except KeyError as exc:
        raise LinkError(f"el servidor de autorización no publica {exc.args[0]}") from None


def published_scopes(*metadata: dict) -> list[str]:
    """Scopes que belo declara (`scopes_supported`) en los metadatos del recurso o del servidor de autorización; sin
    duplicados y en el orden en que aparecen. Es información pública, no un secreto."""
    seen: list[str] = []
    for md in metadata:
        listed = md.get("scopes_supported")
        for name in listed if isinstance(listed, list) else []:
            if isinstance(name, str) and name and name not in seen:
                seen.append(name)
    return seen


def register_client(http: httpx.Client, ep: dict, redirect_uri: str, scope: str | None = None) -> str:
    """`scope=None` usa el de este módulo; `scope=""` registra el cliente sin scope (belo decide qué ofrece)."""
    scope = SCOPE if scope is None else scope
    body = {"client_name": CLIENT_NAME, "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "token_endpoint_auth_method": "none"}
    if scope:
        body["scope"] = scope
    r = http.post(ep["register"], json=body)
    if r.status_code not in (200, 201):
        detail = ""
        try:
            detail = str(r.json().get("error", ""))[:60]
        except ValueError:
            pass
        raise LinkError(f"registro del cliente: HTTP {r.status_code} {detail}".strip())
    cid = r.json().get("client_id")
    if not isinstance(cid, str) or not cid:
        raise LinkError("el registro del cliente no devolvió client_id")
    return cid


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    return verifier, base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def authorize_url(ep: dict, client_id: str, redirect_uri: str, state: str, challenge: str,
                  scope: str | None = None) -> str:
    # El scope va en la URL por nuestra cuenta: el SDK de MCP lo sustituye por el de los metadatos.
    # `scope=None` usa el de este módulo; `scope=""` no manda el parámetro.
    scope = SCOPE if scope is None else scope
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "state": state,
              "code_challenge": challenge, "code_challenge_method": "S256", "resource": ep["resource"]}
    if scope:
        params["scope"] = scope
    return ep["authorize"] + "?" + urlencode(params)


def exchange(http: httpx.Client, ep: dict, client_id: str, redirect_uri: str, code: str, verifier: str) -> dict:
    r = http.post(ep["token"], data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri, "client_id": client_id,
        "code_verifier": verifier, "resource": ep["resource"]}, headers={"Accept": "application/json"})
    if r.status_code >= 400:
        raise LinkError(f"canje del code: HTTP {r.status_code}")
    data = r.json()
    if not data.get("access_token") or not data.get("refresh_token"):
        raise LinkError("belo no devolvió access_token y refresh_token")
    out = {k: data[k] for k in ("access_token", "refresh_token", "expires_in", "scope") if data.get(k) is not None}
    out.setdefault("scope", SCOPE)
    return out


# ---------------------------------------------------------------------------------------------------- entrega
def write_private(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def deliver_ssh(host: str, space_id: str, payload: str) -> int:
    return _common.deliver_ssh(host, REMOTE.format(space_id=space_id), payload)


# ---------------------------------------------------------------------------------------------------- main
def run(argv: list[str], http_factory=None, clock=None, sleep=None) -> int:
    ap = argparse.ArgumentParser(description="Vincula tu belo (solo lectura) a tu espacio de Elo en prod.")
    ap.add_argument("--space-id", required=True)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default=os.environ.get(HOST_ENV), help=f"destino ssh (usuario@host); si falta, se lee de ${HOST_ENV}")
    ap.add_argument("--out", type=Path, help="en vez de ssh, escribe el JSON a este archivo (0600)")
    ap.add_argument("--url-file", type=Path, default=Path(tempfile.gettempdir()) / "belo-auth-url.txt")
    ap.add_argument("--timeout", type=float, default=600, help="segundos de espera de la autorización")
    ap.add_argument("--paste", action="store_true",
                    help="sin servidor local: espera la URL de la vuelta pegada en --paste-file (para aprobar desde el celular)")
    ap.add_argument("--paste-file", type=Path, default=_common.default_paste_file(),
                    help="archivo donde aparece la URL pegada (por defecto %%TEMP%%/belo-callback-url.txt; máx. 15 min)")
    args = ap.parse_args(argv)
    if not SPACE_ID_RE.match(args.space_id):
        say("error: --space-id inválido")
        return 2
    http = http_factory() if http_factory else httpx.Client(timeout=HTTP_TIMEOUT, headers={"User-Agent": "Elo/1.0"})
    server = None
    try:
        if args.paste:
            _common.discard(args.paste_file)           # un archivo viejo no debe pasar por la vuelta de esta sesión
            redirect_uri = f"http://localhost:{args.port}/callback"
        else:
            server, got = make_server(args.port)
            redirect_uri = f"http://localhost:{server.server_address[1]}/callback"
        with http:
            say("1/5 Descubriendo los servidores de belo...")
            ep = discover(http)
            say("2/5 Registrando el cliente loopback...")
            client_id = register_client(http, ep, redirect_uri)
            verifier, challenge = pkce_pair()
            state = secrets.token_urlsafe(32)
            write_private(args.url_file, authorize_url(ep, client_id, redirect_uri, state, challenge))
            say(f"URL de autorización escrita en: {args.url_file}")
            if args.paste:
                say("Ábrela en tu navegador y aprueba. La página de vuelta dará error: es normal. "
                    f"Copia la URL completa de la barra de direcciones y déjala en {args.paste_file} (máx. 15 min).")
                code = _common.wait_for_pasted_url(args.paste_file, state, clock=clock or time.monotonic, sleep=sleep or time.sleep)
            else:
                say(f"Ábrela en TU navegador y aprueba; escucho en {redirect_uri} (máx. {int(args.timeout)} s).")
                code = wait_for_callback(got, state, args.timeout)
            say("3/5 Autorización recibida; canjeando el code por tokens...")
            tokens = exchange(http, ep, client_id, redirect_uri, code, verifier)
            say(f"4/5 Canje correcto (scope: {tokens['scope']}).")
    except LinkError as exc:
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
            stop_server(server)
        _common.discard(args.url_file)
        if args.paste:
            _common.discard(args.paste_file)           # lleva el code: se borra pase lo que pase
    payload = json.dumps({"client_id": client_id, "redirect_uri": redirect_uri, "tokens": tokens})
    if args.out:
        write_private(args.out, payload)
        say(f"5/5 Tokens recibidos y escritos en {args.out} (0600). Entrégalos con `operator import` y bórralo.")
        return 0
    if not args.host:
        say(f"error: falta el host ssh: usa --host usuario@host o define {HOST_ENV}=usuario@host (o usa --out)")
        return 2
    say("5/5 Tokens recibidos; enviándolos al servidor por ssh (stdin).")
    return deliver_ssh(args.host, args.space_id, payload)


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
