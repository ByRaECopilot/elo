"""Scheduler: tarea asyncio en el lifespan de FastAPI (functional.md §2.2).

Duerme hasta el primero de `scheduler_interval_seconds` o la solicitud de corte de demo más próxima, y se despierta
antes con `wake()`: así un «Simular corte en N» corre ≤ 1 s después de su hora. En cada vuelta recorre los espacios
`owner` y los demo en uso (una petición con su sesión o un corte de demo pendiente); por espacio sincroniza cobros, barre aprobaciones caducadas y corre el
corte de demo o del plan que toque. Todo corte pasa por `pipeline.run_cut` (idempotente por instante).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from apoyo.config import Settings
from apoyo.cuts import latest_due_cut
from apoyo.domain import MandateRules, parse_iso
from apoyo.expenses import ExpenseService
from apoyo.ledger import Ledger
from apoyo.pipeline import Pipeline
from apoyo.shortfall import ShortfallService
from apoyo.bag import BagService

from .activity import SessionActivity

log = logging.getLogger("apoyo.scheduler")

DEMO_ACTIVITY_WINDOW = timedelta(minutes=45)     # un espacio demo sin uso en este lapso sale del recorrido
_MIN_RETRY_SECONDS = 1.0     # tras un tick fallido no se reintenta en bucle apretado


class Scheduler:
    def __init__(self, pipeline: Pipeline, ledger: Ledger, settings: Settings, clock: Callable[[], datetime],
                 expenses: ExpenseService | None = None,
                 jobs: list[Callable[[], Awaitable[object]]] | None = None,
                 shortfall: ShortfallService | None = None, activity: SessionActivity | None = None,
                 bag: BagService | None = None) -> None:
        self.pipeline = pipeline
        self.ledger = ledger
        self.settings = settings
        self._clock = clock
        self._expenses = expenses
        self._shortfall = shortfall
        self._bag = bag
        self._activity = activity or SessionActivity()
        self._jobs = list(jobs or [])        # trabajos periódicos que la composición inyecta (p. ej. sondear movimientos abiertos)
        self._task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self._last_tick_failed = False

    def wake(self) -> None:
        """Recalcula la espera (lo llama `POST /demo/cut` tras insertar la solicitud)."""
        self._wake.set()

    # ------------------------------------------------------------------ una vuelta
    async def tick(self) -> int:
        """Recorre los espacios y corre lo que toque. Devuelve cuántos espacios revisó."""
        since = self._clock() - DEMO_ACTIVITY_WINDOW
        spaces = list(dict.fromkeys(self.ledger.active_space_ids(since) + self._activity.recent(since)))
        # Primero los cortes de demo vencidos de TODOS los espacios: el «Simular corte en N» de una persona no espera
        # a que otro espacio termine de categorizar gastos con el modelo (hasta 8 s por gasto, en serie).
        for space_id in spaces:
            try:
                await self._run_due_demo_cut(space_id)
            except Exception as exc:
                log.exception("scheduler_demo_cut_failed type=%s", type(exc).__name__)
        for space_id in spaces:
            try:
                await self._tick_space(space_id)
            except Exception as exc:     # un espacio con problemas no frena a los demás
                log.exception("scheduler_space_failed type=%s", type(exc).__name__)
        for job in self._jobs:
            try:
                await job()
            except Exception as exc:     # un trabajo caído no frena a los demás ni al bucle
                log.exception("scheduler_job_failed type=%s", type(exc).__name__)
        return len(spaces)

    async def _run_due_demo_cut(self, space_id: str) -> None:
        request = self.ledger.pending_demo_request(space_id)
        if request is not None and parse_iso(request["scheduled_for"]) <= self._clock():
            await self.pipeline.run_cut(space_id, parse_iso(request["scheduled_for"]), "demo", request["id"])

    async def _tick_space(self, space_id: str) -> None:
        pipeline = self.pipeline
        await pipeline.observer.sync(space_id)                       # lo cobrado se ve sin esperar el corte
        if self._expenses is not None:
            await self._expenses.ingest(space_id)                    # y lo pagado con belo, ya categorizado
        await pipeline.guardian.sweep_expired(space_id)
        await self._run_due_demo_cut(space_id)                       # un corte de demo que venció mientras tanto
        try:
            await self._run_schedule_cut(space_id)
        finally:
            await self._warn_shortfall(space_id)                     # con o sin corte, el aviso no depende de él
            await self._night_of_elo(space_id)

    async def _warn_shortfall(self, space_id: str) -> None:
        """Avisa por Telegram de lo que no alcanzará a cubrirse; un fallo aquí no frena nada más."""
        if self._shortfall is None:
            return
        try:
            await self._shortfall.notify_due(space_id)
        except Exception as exc:
            log.exception("scheduler_shortfall_failed type=%s", type(exc).__name__)

    async def _night_of_elo(self, space_id: str) -> None:
        """La bolsa de Elo (si la persona la fijó): la noche a su hora y el reporte de la mañana; un fallo no frena nada."""
        if self._bag is None:
            return
        try:
            await self._bag.tick(space_id)
        except Exception as exc:
            log.exception("scheduler_bag_failed type=%s", type(exc).__name__)

    async def _run_schedule_cut(self, space_id: str) -> None:
        L, pipeline = self.ledger, self.pipeline
        now = self._clock()

        mandate_row = L.latest_mandate(space_id)                     # corte del plan
        if mandate_row is None:
            return
        rules = MandateRules.from_json(mandate_row["rules_json"])
        tz = L.space(space_id)["timezone"]
        since = parse_iso(L.first_mandate(space_id)["signed_at"])
        last = L.last_schedule_cut_at(space_id)
        if last is not None and last > since:
            since = last
        due = latest_due_cut(rules.cut_schedule, tz, since, now)
        if due is not None and L.cut_run_at(space_id, due) is None:
            await pipeline.run_cut(space_id, due, "schedule")

    # ------------------------------------------------------------------ bucle
    def _timeout(self) -> float:
        timeout = float(self.settings.scheduler_interval_seconds)
        since = self._clock() - DEMO_ACTIVITY_WINDOW        # una solicitud más vieja ya no la recorre nadie: no despierta al bucle
        pending = [r for r in self.ledger.pending_demo_requests() if parse_iso(r["scheduled_for"]) >= since]
        if pending:
            until = (parse_iso(pending[0]["scheduled_for"]) - self._clock()).total_seconds()
            timeout = min(timeout, max(0.0, until))
        if self._last_tick_failed:
            timeout = max(timeout, _MIN_RETRY_SECONDS)
        return timeout

    async def _loop(self) -> None:
        while True:
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), self._timeout())
                continue                                             # lo despertaron: recalcular la espera
            except asyncio.TimeoutError:
                pass
            try:
                await self.tick()
                self._last_tick_failed = False
            except Exception as exc:     # un fallo no mata el bucle; el tipo queda en el log
                self._last_tick_failed = True
                log.exception("scheduler_tick_failed type=%s", type(exc).__name__)

    def start(self) -> None:
        if self.settings.scheduler_enabled and self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
