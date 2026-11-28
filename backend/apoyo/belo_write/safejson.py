"""Decodificación de respuestas hostiles: tope de tamaño y de profundidad ANTES de interpretar el JSON.

Los decimales se leen como `Decimal`, nunca como float. Cualquier exceso o JSON roto es `Unparseable`, que el adaptador
traduce a estado `unknown` (nunca a `failed`: una respuesta ilegible no prueba que belo no haya hecho nada).
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

MAX_RESPONSE_BYTES = 64 * 1024
MAX_DEPTH = 32


class Unparseable(Exception):
    """Respuesta demasiado grande, demasiado anidada o que no es JSON."""


def _depth_ok(text: str, limit: int) -> bool:
    depth, in_str, esc = 0, False, False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "[{":
            depth += 1
            if depth > limit:
                return False
        elif ch in "]}":
            depth -= 1
    return True


def decode_limited(text: str, *, max_bytes: int = MAX_RESPONSE_BYTES, max_depth: int = MAX_DEPTH) -> Any:
    if len(text) > max_bytes or len(text.encode("utf-8", "ignore")) > max_bytes:
        raise Unparseable("RESPONSE_TOO_LARGE")
    if not _depth_ok(text, max_depth):
        raise Unparseable("RESPONSE_TOO_DEEP")
    try:
        return json.loads(text, parse_float=Decimal)
    except (ValueError, RecursionError):
        raise Unparseable("NOT_JSON") from None


def structure_depth_ok(value: Any, limit: int = MAX_DEPTH) -> bool:
    """Para contenido ya decodificado por el SDK (structured_content): recorrido iterativo con tope."""
    todo: list[tuple[Any, int]] = [(value, 1)]
    seen = 0
    while todo:
        cur, depth = todo.pop()
        seen += 1
        if depth > limit or seen > 20_000:
            return False
        if isinstance(cur, dict):
            todo.extend((v, depth + 1) for v in cur.values())
        elif isinstance(cur, list):
            todo.extend((v, depth + 1) for v in cur)
    return True
