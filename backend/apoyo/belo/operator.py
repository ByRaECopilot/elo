"""Puente de operador: vincula la cuenta belo del dueño a su espacio sin pasar por el flujo web.

Uso (dentro del contenedor backend):
    python -m apoyo.belo.operator spaces
    python -m apoyo.belo.operator import --space-id X < vinculo.json

`import` recibe por stdin `{client_id, redirect_uri, tokens:{access_token, refresh_token, expires_in|expires_at,
scope}}`, guarda el vínculo cifrado con `BELO_TOKEN_KEY` y solo imprime «vinculado» o un error fijo: ni los tokens ni
el contenido de la entrada salen jamás por stdout, stderr ni el log.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from dataclasses import dataclass
from typing import IO

from apoyo.domain import iso, parse_iso

from .mcp_link import SCOPE, LinkStore, TokenCipher

MIN_TTL = timedelta(seconds=60)


@dataclass(frozen=True)
class Paths:
    """Lo único que el puente necesita de la configuración: los dos archivos sqlite y la llave de cifrado."""

    db_path: str
    link_db_path: str
    token_key: str

    @staticmethod
    def from_env(env: Mapping[str, str] | None = None) -> Paths:
        """Mismas variables y valores por defecto que `Settings.from_env` (el módulo `belo` no importa `config`)."""
        env = os.environ if env is None else env
        data_dir = env.get("APOYO_DATA_DIR", "/data" if env.get("APP_ENV", "prod") == "prod" else "./data")
        return Paths(db_path=env.get("APOYO_DB_PATH", f"{data_dir}/apoyo.sqlite"),
                     link_db_path=env.get("APOYO_BELO_LINK_DB_PATH", f"{data_dir}/belo_link.sqlite"),
                     token_key=env.get("BELO_TOKEN_KEY", "").strip())


class OperatorError(Exception):
    """Mensaje fijo y seguro para mostrar al operador."""


def list_spaces(db_path: str) -> list[dict]:
    """Espacios `owner` (id, nombre, fecha), en solo lectura y sin ninguna columna sensible."""
    if not os.path.exists(db_path):
        raise OperatorError("no existe el registro de espacios")
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT id, owner_name, created_at FROM spaces WHERE kind='owner' ORDER BY created_at").fetchall()
    finally:
        conn.close()
    return [{"id": r[0], "owner_name": r[1], "created_at": r[2]} for r in rows]


def _owner_exists(db_path: str, space_id: str) -> bool:
    return any(s["id"] == space_id for s in list_spaces(db_path))


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise OperatorError(f"entrada inválida: falta {field}")
    return value.strip()


def parse_payload(raw: str, now: datetime) -> tuple[dict, str, str]:
    """(tokens normalizados, client_id, redirect_uri). Cualquier forma inesperada es error, sin eco de la entrada."""
    try:
        data = json.loads(raw)
    except ValueError:
        raise OperatorError("entrada inválida: no es JSON") from None
    if not isinstance(data, dict) or not isinstance(data.get("tokens"), dict):
        raise OperatorError("entrada inválida: falta tokens")
    client_id, redirect_uri = _text(data.get("client_id"), "client_id"), _text(data.get("redirect_uri"), "redirect_uri")
    t = data["tokens"]
    access, refresh = _text(t.get("access_token"), "access_token"), _text(t.get("refresh_token"), "refresh_token")
    if t.get("expires_at") is not None:
        try:
            expires_at = iso(parse_iso(_text(t["expires_at"], "expires_at")))
        except ValueError:
            raise OperatorError("entrada inválida: expires_at no es un instante ISO (AAAA-MM-DDTHH:MM:SS.mmmZ)") from None
    else:
        try:
            ttl = timedelta(seconds=int(t["expires_in"]))
        except (KeyError, TypeError, ValueError):
            raise OperatorError("entrada inválida: falta expires_in o expires_at") from None
        expires_at = iso(now + max(ttl, MIN_TTL))
    scope = str(t.get("scope") or SCOPE)
    return ({"access_token": access, "refresh_token": refresh, "expires_at": expires_at, "scope": scope,
             "client_id": client_id, "redirect_uri": redirect_uri}, client_id, redirect_uri)


def import_link(paths: Paths, space_id: str, raw: str, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    cipher = TokenCipher.build(paths.token_key)
    if cipher is None:
        raise OperatorError("BELO_TOKEN_KEY falta o no es una llave válida")
    if not _owner_exists(paths.db_path, space_id):
        raise OperatorError("el espacio no existe o no es owner")
    tokens, _, _ = parse_payload(raw, now)
    parent = os.path.dirname(paths.link_db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    LinkStore(paths.link_db_path, cipher).save_tokens(space_id, tokens, now)


def run(argv: list[str], paths: Paths, stdin: IO[str], out: IO[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m apoyo.belo.operator", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("spaces", help="lista los espacios owner")
    imp = sub.add_parser("import", help="vincula tokens de belo (JSON por stdin) a un espacio owner")
    imp.add_argument("--space-id", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "spaces":
            for s in list_spaces(paths.db_path):
                print(f"{s['id']}\t{s['owner_name'] or '-'}\t{s['created_at']}", file=out)
        else:
            import_link(paths, args.space_id, stdin.read())
            print("vinculado", file=out)
        return 0
    except OperatorError as exc:
        print(f"error: {exc}", file=out)
        return 1
    except Exception:  # noqa: BLE001 — un fallo inesperado no debe volcar valores de la entrada en el traceback
        print("error: fallo inesperado al guardar el vínculo", file=out)
        return 1


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:], Paths.from_env(), sys.stdin, sys.stdout))
