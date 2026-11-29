"""Puente de operador de los movimientos reales (dentro del contenedor backend):

    python -m apoyo.vault_moves.operator import-write --space-id X [--transfers] [--swaps] | --discovery < vinculo.json
    python -m apoyo.vault_moves.operator moves --space-id X
    python -m apoyo.vault_moves.operator resolve --move-id M --outcome succeeded|failed --note "..."
    python -m apoyo.vault_moves.operator pause --space-id X [--off]

`import-write` recibe por stdin `{tokens:{access_token, expires_in|expires_at, scope}}` (la salida de
`deploy/belo-write-local.py`), rechaza cualquier scope fuera de `vaults:read vaults:write` y guarda el token
cifrado con `BELO_WRITE_TOKEN_KEY`. Con `--discovery` (puente `belo-write-local.py --discover`) acepta los scopes reales
que belo concedió (pagos con Pix, convertir, enviar transferencias), solo con forma válida de nombre. Con `--transfers` solo
admite los cuatro permisos de las órdenes con transferencia; con `--swaps`, los tres de los cambios de moneda; combinados, la
unión. Pix no entra nunca, y el swap no entra con `--transfers` solo. Solo imprime «vinculado» o un error fijo: ni los tokens ni la entrada salen por
stdout, stderr ni el log. `resolve` cierra a mano un movimiento `unknown` tras mirar la app de belo y queda auditado.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import IO

from apoyo.belo_write.cipher import WriteTokenCipher

from .link import LinkImportError, import_write_link
from .state import derive_from_store
from .store import MovesStore


@dataclass(frozen=True)
class Paths:
    db_path: str
    moves_db_path: str
    write_key: str

    @staticmethod
    def from_env(env: Mapping[str, str] | None = None) -> "Paths":
        """Mismas variables y defaults que `Settings.from_env`."""
        env = os.environ if env is None else env
        data_dir = env.get("APOYO_DATA_DIR", "/data" if env.get("APP_ENV", "prod") == "prod" else "./data")
        return Paths(db_path=env.get("APOYO_DB_PATH", f"{data_dir}/apoyo.sqlite"),
                     moves_db_path=env.get("APOYO_BELO_MOVES_DB_PATH", f"{data_dir}/belo_moves.sqlite"),
                     write_key=env.get("BELO_WRITE_TOKEN_KEY", "").strip())


class OperatorError(Exception):
    """Mensaje fijo y seguro para el operador."""


def _owner_exists(db_path: str, space_id: str) -> bool:
    if not os.path.exists(db_path):
        raise OperatorError("no existe el registro de espacios")
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return conn.execute("SELECT 1 FROM spaces WHERE id=? AND kind='owner'", (space_id,)).fetchone() is not None
    finally:
        conn.close()


def parse_link_payload(raw: str) -> dict:
    try:
        data = json.loads(raw)
    except ValueError:
        raise OperatorError("entrada inválida: no es JSON") from None
    tokens = data.get("tokens") if isinstance(data, dict) else None
    if not isinstance(tokens, dict):
        raise OperatorError("entrada inválida: falta tokens")
    return tokens


def run(argv: list[str], paths: Paths, stdin: IO[str], out: IO[str], now: datetime | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m apoyo.vault_moves.operator", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    imp = sub.add_parser("import-write", help="vincula el token de ESCRITURA (JSON por stdin) a un espacio owner")
    imp.add_argument("--space-id", required=True)
    modes = imp.add_mutually_exclusive_group()
    modes.add_argument("--discovery", action="store_true",
                       help="acepta los scopes reales concedidos por belo, no solo los de alcancías (descubrimiento)")
    imp.add_argument("--transfers", action="store_true",
                     help="mínimo privilegio de las órdenes con transferencia: solo account:read, transactions:read, "
                          "transfers:read y transfers:initiate")
    imp.add_argument("--swaps", action="store_true",
                     help="mínimo privilegio de las órdenes de cambio de moneda: solo account:read, transactions:read y "
                          "swaps:execute (combinable con --transfers)")
    mv = sub.add_parser("moves", help="lista los movimientos del espacio con su estado derivado")
    mv.add_argument("--space-id", required=True)
    rs = sub.add_parser("resolve", help="cierra a mano un movimiento unknown")
    rs.add_argument("--move-id", required=True)
    rs.add_argument("--outcome", required=True, choices=["succeeded", "failed"])
    rs.add_argument("--note", required=True)
    ps = sub.add_parser("pause", help="pausa (o reanuda con --off) los movimientos reales del espacio")
    ps.add_argument("--space-id", required=True)
    ps.add_argument("--off", action="store_true")
    args = ap.parse_args(argv)
    now = now or datetime.now(UTC)
    try:
        if args.cmd == "import-write":
            cipher = WriteTokenCipher.build(paths.write_key)
            if cipher is None:
                raise OperatorError("BELO_WRITE_TOKEN_KEY falta o no es una llave válida")
            if not _owner_exists(paths.db_path, args.space_id):
                raise OperatorError("el espacio no existe o no es owner")
            store = MovesStore(paths.moves_db_path)
            import_write_link(store, cipher, args.space_id, parse_link_payload(stdin.read()), now,
                              discovery=args.discovery, transfers=args.transfers, swaps=args.swaps)
            print("vinculado", file=out)
            return 0
        store = MovesStore(paths.moves_db_path)
        if args.cmd == "moves":
            for m in store.moves(args.space_id):
                d = derive_from_store(store, m, now)
                print(f"{m['id']}\t{d.status}\t{m['amount_minor']}\t{m['currency']}\t{m['created_at']}", file=out)
        elif args.cmd == "resolve":
            move = store.move(args.move_id)
            if move is None:
                raise OperatorError("no existe ese movimiento")
            with store.tx():
                if derive_from_store(store, move, now).status != "unknown":
                    raise OperatorError("solo se resuelve un movimiento en estado unknown")
                store.add_event(args.move_id, "operator_resolution", now=now,
                                provider_status="success" if args.outcome == "succeeded" else "failed",
                                detail={"outcome": args.outcome, "note": args.note[:200]})
            print("resuelto", file=out)
        else:
            with store.tx():
                store.add_pause(args.space_id, not args.off, "operator", now)
            print("reanudado" if args.off else "pausado", file=out)
        return 0
    except (OperatorError, LinkImportError) as exc:
        print(f"error: {exc}", file=out)
        return 1
    except Exception:  # noqa: BLE001 — un fallo inesperado no debe volcar valores de la entrada en el traceback
        print("error: fallo inesperado", file=out)
        return 1


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:], Paths.from_env(), sys.stdin, sys.stdout))
