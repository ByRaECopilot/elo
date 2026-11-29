"""Precio de referencia: la API pública de belo (bid y ask por par), la misma de `BeloPublicPriceFeed`.

Una consulta trae todos los pares; se guarda 5 min y las consultas simultáneas comparten una sola. Sin dato o con un par
ilegible, `TwinUnavailable`. El mid es el promedio de bid y ask; el costo de cambiar dentro de belo sale de su diferencia."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from .flight import SingleFlight
from .rpc import TwinUnavailable


async def _get_json(url: str, timeout: float) -> Any:
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        return resp.json()


class MidPrices:
    def __init__(self, url: str, timeout_s: float, cache_s: int, clock: Callable[[], datetime],
                 get: Callable[[str, float], Awaitable[Any]] | None = None) -> None:
        self._url, self._timeout, self._ttl, self._clock = url, timeout_s, cache_s, clock
        self._get = get or _get_json
        self._books: dict[str, tuple[Decimal, Decimal]] = {}
        self._at: float | None = None
        self._flight = SingleFlight()

    async def _refresh(self) -> None:
        try:
            data = await self._get(self._url, self._timeout)
        except Exception as exc:  # noqa: BLE001
            raise TwinUnavailable(f"precio: {type(exc).__name__}") from exc
        if not isinstance(data, list):
            raise TwinUnavailable("precio ilegible")
        books: dict[str, tuple[Decimal, Decimal]] = {}
        for item in data:
            try:
                bid, ask = Decimal(str(item["bid"])), Decimal(str(item["ask"]))
                if bid.is_finite() and ask.is_finite() and 0 < bid <= ask:
                    books[str(item["pairCode"])] = (bid, ask)
            except (KeyError, TypeError, InvalidOperation):
                continue
        self._books, self._at = books, self._clock().timestamp()

    async def book(self, pair: str) -> tuple[Decimal, Decimal]:
        """(bid, ask) del par `USDT/<token>`: cuántas unidades del token por 1 USDT al vender y al comprar USDT."""
        if self._at is None or self._clock().timestamp() - self._at >= self._ttl:
            await self._flight.run("prices", self._refresh)
        got = self._books.get(pair)
        if got is None:
            raise TwinUnavailable(f"par {pair} ausente")
        return got

    async def mid(self, pair: str) -> Decimal:
        bid, ask = await self.book(pair)
        return (bid + ask) / 2
