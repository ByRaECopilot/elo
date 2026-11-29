"""Cliente mínimo de SOLO LECTURA hacia un RPC público de Arbitrum: `eth_call` en lote.

Garantías (cada una tiene su test):
- solo se envía `eth_call` con el bloque `latest` (y `eth_chainId`, una vez, para comprobar que es Arbitrum One); no existe
  ningún camino a transacciones ni a llaves;
- timeout corto por solicitud y tope de llamadas por hora (el RPC público no es nuestro);
- nunca se registra la URL (algunos RPC llevan la clave en la ruta) ni el cuerpo de la respuesta;
- cualquier falla (red, timeout, JSON ilegible, tope) es `TwinUnavailable`: quien llama vuelve a su texto de respaldo.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import httpx

from .registry import CHAIN_ID

log = logging.getLogger("apoyo.twin")

MAX_BATCH = 32
HOUR_S = 3600
PostJson = Callable[[str, Any, float], Awaitable[Any]]


class TwinUnavailable(Exception):
    """La fuente de Twin no respondió o no se pudo leer: sin dato, no se inventa nada."""


async def _post_json(url: str, payload: Any, timeout: float) -> Any:
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, json=payload)
        resp.raise_for_status()
        return resp.json()


class ArbitrumRpc:
    def __init__(self, url: str, timeout_s: float, max_calls_per_hour: int, clock: Callable[[], datetime],
                 post: PostJson | None = None, chain_id: int = CHAIN_ID) -> None:
        self._url, self._timeout, self._cap, self._clock = url, timeout_s, max_calls_per_hour, clock
        self._post = post or _post_json
        self._chain_id = chain_id
        self._chain_ok = False                        # un RPC de otra cadena (o de ninguna) nunca se lee
        self._spent: deque[float] = deque()          # instante (s) de cada llamada hecha en la última hora

    def _charge(self, n: int) -> None:
        now = self._clock().timestamp()
        while self._spent and now - self._spent[0] >= HOUR_S:
            self._spent.popleft()
        if len(self._spent) + n > self._cap:
            raise TwinUnavailable("tope de llamadas por hora")
        self._spent.extend([now] * n)

    async def call_many(self, calls: list[tuple[str, str]]) -> list[str | None]:
        """Un lote de `eth_call` (a, datos). Devuelve el resultado hexadecimal de cada una, o None si esa revirtió.
        Lanza `TwinUnavailable` si el lote entero falla."""
        if not calls:
            return []
        if len(calls) > MAX_BATCH:
            raise TwinUnavailable("lote demasiado grande")
        check = not self._chain_ok
        self._charge(len(calls) + (1 if check else 0))
        payload = [{"jsonrpc": "2.0", "id": i, "method": "eth_call",
                    "params": [{"to": to, "data": data}, "latest"]} for i, (to, data) in enumerate(calls)]
        if check:                                     # la comprobación viaja en el mismo lote: no cuesta otra ida y vuelta
            payload.append({"jsonrpc": "2.0", "id": len(calls), "method": "eth_chainId", "params": []})
        try:
            body = await asyncio.wait_for(self._post(self._url, payload, self._timeout), self._timeout + 1)
        except Exception as exc:  # noqa: BLE001  red, timeout, HTTP o JSON ilegible: todo es «sin dato»
            log.warning("twin_rpc_failed type=%s", type(exc).__name__)
            raise TwinUnavailable(type(exc).__name__) from exc
        if not isinstance(body, list):
            raise TwinUnavailable("respuesta ilegible")
        by_id: dict[int, dict] = {r["id"]: r for r in body if isinstance(r, dict) and isinstance(r.get("id"), int)}
        if check:
            reported = by_id.get(len(calls), {}).get("result")
            try:
                same = isinstance(reported, str) and int(reported, 16) == self._chain_id
            except ValueError:
                same = False
            if not same:
                raise TwinUnavailable("el RPC no es de Arbitrum One")
            self._chain_ok = True
        out: list[str | None] = []
        for i in range(len(calls)):
            item = by_id.get(i)
            if item is None:
                raise TwinUnavailable("falta una respuesta del lote")
            result = item.get("result")
            out.append(result if isinstance(result, str) and result.startswith("0x") and "error" not in item else None)
        return out

    async def call(self, to: str, data: str) -> str:
        got = (await self.call_many([(to, data)]))[0]
        if got is None:
            raise TwinUnavailable("la llamada revirtió")
        return got
