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
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

RESOURCE_METADATA_URL = "https://b2b.belo.app/.well-known/oauth-protected-resource"
SCOPE = "account:read transactions:read vaults:read contacts:read deposits:read offline_access"
CLIENT_NAME = "Elo"
HOST_ENV = "ELO_SSH_HOST"
REMOTE = "cd /opt/elo && docker compose exec -T backend python -m apoyo.belo.operator import --space-id {space_id}"
SPACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class LinkError(Exception):
    """Mensaje seguro (nunca lleva tokens, code ni verifier)."""


def say(msg: str) -> None:
    print(msg, flush=True)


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
                "register": amj["registration_endpoint"]}
    except KeyError as exc:
        raise LinkError(f"el servidor de autorización no publica {exc.args[0]}") from None


def register_client(http: httpx.Client, ep: dict, redirect_uri: str) -> str:
    r = http.post(ep["register"], json={
        "client_name": CLIENT_NAME, "redirect_uris": [redirect_uri], "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"], "token_endpoint_auth_method": "none", "scope": SCOPE})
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


def authorize_url(ep: dict, client_id: str, redirect_uri: str, state: str, challenge: str) -> str:
    # El scope va en la URL por nuestra cuenta: el SDK de MCP lo sustituye por el de los metadatos.
    return ep["authorize"] + "?" + urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "scope": SCOPE, "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256", "resource": ep["resource"]})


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


# ---------------------------------------------------------------------------------------------------- callback
def make_server(port: int) -> tuple[HTTPServer, dict]:
    got: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            if urlparse(self.path).path != "/callback" or not ("code" in q or "error" in q):
                self.send_response(404)
                self.end_headers()
                return
            got.update(q)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write("Listo: ya puedes cerrar esta pestaña.".encode())

        def log_message(self, *args):  # nunca se registra la URL: lleva el code
            pass

    server = HTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, got


def wait_for_callback(got: dict, state: str, timeout_s: float) -> str:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if got:
            if got.get("error"):
                raise LinkError(f"belo rechazó la autorización: {str(got['error'])[:40]}")
            if not secrets.compare_digest(got.get("state", ""), state):
                raise LinkError("el state de la vuelta no coincide")
            return got["code"]
        time.sleep(0.2)
    raise LinkError("se acabó el tiempo esperando la autorización en el navegador")


# ---------------------------------------------------------------------------------------------------- entrega
def write_private(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def deliver_ssh(host: str, space_id: str, payload: str) -> int:
    proc = subprocess.run(["ssh", "-o", "BatchMode=yes", host, REMOTE.format(space_id=space_id)],
                          input=payload, text=True, capture_output=True, timeout=120)
    if proc.stdout.strip():
        say(f"servidor: {proc.stdout.strip()}")
    if proc.returncode != 0 and proc.stderr.strip():
        say(f"ssh: {proc.stderr.strip()[:300]}")
    return proc.returncode


# ---------------------------------------------------------------------------------------------------- main
def run(argv: list[str], http_factory=None) -> int:
    ap = argparse.ArgumentParser(description="Vincula tu belo (solo lectura) a tu espacio de Elo en prod.")
    ap.add_argument("--space-id", required=True)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default=os.environ.get(HOST_ENV), help=f"destino ssh (usuario@host); si falta, se lee de ${HOST_ENV}")
    ap.add_argument("--out", type=Path, help="en vez de ssh, escribe el JSON a este archivo (0600)")
    ap.add_argument("--url-file", type=Path, default=Path(tempfile.gettempdir()) / "belo-auth-url.txt")
    ap.add_argument("--timeout", type=float, default=600, help="segundos de espera de la autorización")
    args = ap.parse_args(argv)
    if not SPACE_ID_RE.match(args.space_id):
        say("error: --space-id inválido")
        return 2
    http = http_factory() if http_factory else httpx.Client(timeout=20, headers={"User-Agent": "Elo/1.0"})
    server = None
    try:
        server, got = make_server(args.port)
        redirect_uri = f"http://localhost:{server.server_address[1]}/callback"
        with http:
            ep = discover(http)
            client_id = register_client(http, ep, redirect_uri)
            verifier, challenge = pkce_pair()
            state = secrets.token_urlsafe(32)
            write_private(args.url_file, authorize_url(ep, client_id, redirect_uri, state, challenge))
            say(f"URL de autorización escrita en: {args.url_file}")
            say(f"Ábrela en TU navegador y aprueba; escucho en {redirect_uri} (máx. {int(args.timeout)} s).")
            code = wait_for_callback(got, state, args.timeout)
            tokens = exchange(http, ep, client_id, redirect_uri, code, verifier)
    except LinkError as exc:
        say(f"error: {exc}")
        return 1
    except (httpx.HTTPError, OSError, ValueError) as exc:
        say(f"error: {type(exc).__name__}")
        return 1
    finally:
        if server:
            server.shutdown()
        try:
            args.url_file.unlink()
        except OSError:
            pass
    payload = json.dumps({"client_id": client_id, "redirect_uri": redirect_uri, "tokens": tokens})
    if args.out:
        write_private(args.out, payload)
        say(f"Tokens recibidos y escritos en {args.out} (0600). Entrégalos con `operator import` y bórralo.")
        return 0
    if not args.host:
        say(f"error: falta el host ssh: usa --host usuario@host o define {HOST_ENV}=usuario@host (o usa --out)")
        return 2
    say("Tokens recibidos; enviándolos al servidor por ssh (stdin).")
    return deliver_ssh(args.host, args.space_id, payload)


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
