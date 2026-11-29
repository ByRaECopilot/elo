"""Piezas comunes de los puentes de operador (`belo-link-local.py`, `belo-write-local.py`): servidor de la vuelta
OAuth, espera con tope, y entrega por ssh.

Los scripts lo cargan por ruta (con `python -I` el directorio del script no está en `sys.path`).
Nada de aquí imprime tokens, code ni verifier.
"""

from __future__ import annotations

import secrets
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

SSH_TIMEOUT_S = 120
SOCKET_TIMEOUT_S = 5


class LinkError(Exception):
    """Mensaje seguro (nunca lleva tokens, code ni verifier)."""


def _utf8_stdout() -> None:
    """La consola de Windows usa cp1252 y revienta con «→» o una tilde rara: se reconfigura la salida a UTF-8 y lo que aun
    así no se pueda escribir se reemplaza, sin cortar el avance del script."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def say(msg: str) -> None:
    _utf8_stdout()
    print(msg, flush=True)


def make_server(port: int) -> tuple[ThreadingHTTPServer, dict]:
    """Servidor de la vuelta. Un hilo por conexión y timeout de socket: los navegadores abren conexiones especulativas
    que no mandan nada, y con un servidor de un solo hilo una sola de ellas bloquea tanto la petición real como el cierre."""
    got: dict = {}
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        timeout = SOCKET_TIMEOUT_S

        def do_GET(self):  # noqa: N802
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            if urlparse(self.path).path != "/callback" or not ("code" in q or "error" in q):
                self.send_response(404)
                self.end_headers()
                return
            with lock:
                if not got:                                       # la primera vuelta manda; las repetidas no la pisan
                    got.update(q)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write("Listo: ya puedes cerrar esta pestaña.".encode())

        def log_message(self, *args):  # nunca se registra la URL: lleva el code
            pass

    class Server(ThreadingHTTPServer):
        daemon_threads = True

    server = Server(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, got


def stop_server(server: ThreadingHTTPServer) -> None:
    """Cierra sin poder colgarse: `shutdown()` espera al bucle y se hace en un hilo con tope."""
    stopper = threading.Thread(target=server.shutdown, daemon=True)
    stopper.start()
    stopper.join(3)
    server.server_close()


def _code_from(got: dict, state: str) -> str:
    """Valida la vuelta (error, state, code) y devuelve el code. Mensajes seguros: nunca lo incluyen."""
    if got.get("error"):
        raise LinkError(f"belo rechazó la autorización: {str(got['error'])[:40]}")
    if not secrets.compare_digest(got.get("state", ""), state):
        raise LinkError("el state de la vuelta no coincide")
    if not got.get("code"):
        raise LinkError("la vuelta no trae code")
    return got["code"]


def wait_for_callback(got: dict, state: str, timeout_s: float) -> str:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if got:
            return _code_from(got, state)
        time.sleep(0.2)
    raise LinkError("se acabó el tiempo esperando la autorización en el navegador")


# ---------------------------------------------------------------------------------------------------- modo --paste
PASTE_TIMEOUT_S = 15 * 60
PASTE_POLL_S = 1.0


def default_paste_file() -> Path:
    return Path(tempfile.gettempdir()) / "belo-callback-url.txt"


def parse_pasted_url(text: str) -> dict:
    """Saca `code`, `state` y `error` de la URL de la vuelta pegada (la de la barra de direcciones del celular).
    Acepta la URL completa o solo desde el `?`; ignora el fragmento y los espacios alrededor."""
    text = text.strip().split("#", 1)[0]
    if "?" not in text:
        raise LinkError("la URL pegada no trae parámetros (code/state)")
    q = {k: v[0] for k, v in parse_qs(text.split("?", 1)[1]).items()}
    if "code" not in q and "error" not in q:
        raise LinkError("la URL pegada no trae code ni error")
    return q


def wait_for_pasted_url(path: Path, state: str, timeout_s: float = PASTE_TIMEOUT_S, poll_s: float = PASTE_POLL_S,
                        clock=time.monotonic, sleep=time.sleep) -> str:
    """Espera (polling) a que `path` tenga la URL de la vuelta pegada y devuelve el code validado.
    `clock` y `sleep` son inyectables para probar el tope sin esperar."""
    deadline = clock() + timeout_s
    while True:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            text = ""
        if text.strip():
            return _code_from(parse_pasted_url(text), state)
        if clock() >= deadline:
            raise LinkError("se acabó el tiempo esperando la URL pegada")
        sleep(poll_s)


def discard(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def deliver_ssh(host: str, remote_command: str, payload: str) -> int:
    """Envía `payload` por stdin a `ssh host remote_command`. Devuelve el código de salida (distinto de 0 si algo falla)."""
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host, remote_command]
    try:
        proc = subprocess.run(cmd, input=payload, text=True, capture_output=True, timeout=SSH_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        say(f"error: ssh no respondió en {SSH_TIMEOUT_S} s")
        return 1
    except OSError as exc:
        say(f"error: no se pudo ejecutar ssh ({type(exc).__name__})")
        return 1
    if proc.stdout.strip():
        say(f"servidor: {proc.stdout.strip()}")
    if proc.returncode != 0:
        say(f"error: ssh terminó con código {proc.returncode}" + (f": {proc.stderr.strip()[:300]}" if proc.stderr.strip() else ""))
    else:
        say("Entrega por ssh terminada.")
    return proc.returncode
