"""Lectura única compartida: si varias personas piden lo mismo a la vez, la red se consulta una sola vez y todas reciben ese
resultado (o ese error). Sin esto, N pantallas abiertas con la caché fría serían N lecturas completas al RPC público."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Hashable
from typing import TypeVar

T = TypeVar("T")


class SingleFlight:
    def __init__(self) -> None:
        self._tasks: dict[Hashable, asyncio.Future] = {}

    async def run(self, key: Hashable, make: Callable[[], Awaitable[T]]) -> T:
        running = asyncio.get_running_loop()
        task = self._tasks.get(key)
        if task is None or task.done() or task.get_loop() is not running:
            task = asyncio.ensure_future(make())
            self._tasks[key] = task
            task.add_done_callback(lambda t, k=key: self._tasks.pop(k, None) if self._tasks.get(k) is t else None)
        # shield: que una persona cancele su espera no cancela la lectura de las demás
        return await asyncio.shield(task)
