"""Observador: lee movimientos del proveedor (solo `BeloReader`), los guarda crudos y los clasifica."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from apoyo.belo import BeloReader, RealBelo
from apoyo.config import Settings
from apoyo.domain import WalletCapabilities, business_month, capabilities_of, month_bounds_utc, parse_iso
from apoyo.ledger import Ledger

_EPOCH = datetime(2000, 1, 1).astimezone()
REAL_LOOKBACK = timedelta(days=62)      # tope de lo que se relee de belo cuando el último corte es muy viejo

log = logging.getLogger("apoyo.observer")


class Observer:
    def __init__(self, ledger: Ledger, reader: BeloReader, settings: Settings, clock: Callable[[], datetime],
                 real: RealBelo | None = None) -> None:
        self.ledger = ledger
        self.reader = reader
        self.settings = settings
        self._clock = clock
        self.real = real

    def is_real(self, space_id: str) -> bool:
        """¿Este espacio lee datos reales de belo? (la demo y las cuentas sin vínculo, nunca)."""
        return self.real is not None and self.real.active(space_id)

    async def sync(self, space_id: str, *, fresh: bool = False) -> int:
        """Inserta lo nuevo (idempotente por external_id). Devuelve cuántos movimientos eran nuevos.
        `fresh` salta la caché de lectura de belo (antes de cada corte)."""
        if self.is_real(space_id):
            return await self._sync_real(space_id, fresh)
        if WalletCapabilities.READ_TRANSACTIONS not in capabilities_of(self.reader, space_id):
            return 0                    # una billetera que no declara leer movimientos no se consulta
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

    # ------------------------------------------------------------------ datos reales de belo
    def real_window(self, space_id: str) -> tuple[datetime, datetime]:
        """(desde cuándo se lee, desde cuándo un ingreso cuenta como cobro por repartir).

        Un cobro es lo que entró desde el inicio del período: el último corte, o el inicio del mes de negocio si no
        hay cortes. Los gastos se leen desde el inicio del mes (o del último corte, si es anterior), que es lo que
        muestra Tu mes."""
        now, tz = self._clock(), self.ledger.space(space_id)["timezone"]
        month_start = parse_iso(month_bounds_utc(business_month(now, tz), tz)[0])
        last_cut = self.ledger.last_planned_cut_at(space_id)
        floor = now - REAL_LOOKBACK
        income_from = max(last_cut or month_start, floor)
        return max(min(month_start, income_from), floor), income_from

    async def _sync_real(self, space_id: str, fresh: bool) -> int:
        assert self.real is not None
        if fresh:
            self.real.expire(space_id)
        since, income_from = self.real_window(space_id)
        try:
            movements = await self.real.movements(space_id, since)
        except Exception as exc:        # belo caído o vínculo vencido: se sigue con lo ya observado
            log.warning("belo_real_sync_failed type=%s", type(exc).__name__)
            return 0
        new = 0
        for m in movements:
            is_income = (m.direction == "in" and m.currency == "USD" and m.amount_minor >= self.settings.income_min_minor
                         and m.occurred_at >= income_from)
            if self.ledger.insert_movement(
                space_id=space_id, provider="mcp", external_id=m.external_id, direction=m.direction,
                amount_minor=m.amount_minor, currency=m.currency, counterparty=m.counterparty,
                description=m.description, occurred_at=m.occurred_at, observed_at=self._clock(),
                classification="income" if is_income else "other", provider_ref=m.provider_ref,
                raw_json=json.dumps(m.raw, sort_keys=True, default=str)):
                new += 1
        return new


__all__ = ["Observer"]
