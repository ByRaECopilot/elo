"""Observador: lee movimientos del proveedor (solo `BeloReader`), los guarda crudos y los clasifica."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timedelta

from apoyo.belo import BeloReader
from apoyo.config import Settings
from apoyo.ledger import Ledger

_EPOCH = datetime(2000, 1, 1).astimezone()


class Observer:
    def __init__(self, ledger: Ledger, reader: BeloReader, settings: Settings, clock: Callable[[], datetime]) -> None:
        self.ledger = ledger
        self.reader = reader
        self.settings = settings
        self._clock = clock

    async def sync(self, space_id: str) -> int:
        """Inserta lo nuevo (idempotente por external_id). Devuelve cuántos movimientos eran nuevos."""
        last = self.ledger.last_occurred_at(space_id)
        since = (last - timedelta(minutes=10)) if last else _EPOCH
        movements = await self.reader.list_movements(space_id, since)
        refs = self.ledger.our_provider_refs(space_id)
        new = 0
        for m in movements:
            if m.direction == "in" and m.currency == "USD" and m.amount_minor >= self.settings.income_min_minor:
                cls = "income"
            elif m.direction == "out" and m.provider_ref and m.provider_ref in refs:
                cls = "own_execution"
            else:
                cls = "other"
            if self.ledger.insert_movement(
                space_id=space_id, provider=self.reader.provider, external_id=m.external_id, direction=m.direction,
                amount_minor=m.amount_minor, currency=m.currency, counterparty=m.counterparty,
                description=m.description, occurred_at=m.occurred_at, observed_at=self._clock(),
                classification=cls, provider_ref=m.provider_ref,
                raw_json=json.dumps(m.raw, sort_keys=True, default=str)):
                new += 1
        return new
