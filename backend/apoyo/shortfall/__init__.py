"""Aviso de faltante: antes de cada corte, ¿lo que se espera cobrar alcanza para los pagos que vencen antes?

El cálculo es puro (`apoyo.domain.shortfall`); aquí se juntan sus insumos (plan, saldo, cobros esperados, cotización) y se
reparten sus salidas: el panel lee `views()` y el scheduler llama a `notify_due()` para avisar por Telegram UNA vez por
faltante, `shortfall_notice_days` días antes del vencimiento. Nada de esto mueve dinero: son avisos y propuestas.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from apoyo.config import Settings
from apoyo.domain import DuePayment, ExpectedCollection, MandateRules, Money, Shortfall, debit_for_pay, find_shortfalls
from apoyo.domain import next_collection, parse_iso
from apoyo.domain.ports import Notifier
from apoyo.domain.timeutil import business_month
from apoyo.ledger import Ledger
from apoyo.prices import PriceFeed

from . import texts
from .store import ShortfallStore

log = logging.getLogger("apoyo.shortfall")

LATE_COLLECTION_LABEL = "Cliente de EE. UU."
LATE_COLLECTION_DAYS = 3      # «Simular cobro atrasado»: el cobro llega este número de días después del pago


def _next_month(year: int, month: int) -> tuple[int, int]:
    return (year + 1, 1) if month == 12 else (year, month + 1)


class ShortfallService:
    def __init__(self, ledger: Ledger, store: ShortfallStore, prices: PriceFeed, notifier: Notifier, settings: Settings,
                 clock: Callable[[], datetime], read_balance: Callable[[str], Awaitable[int | None]],
                 in_proposal_mode: Callable[[str], bool]) -> None:
        self._ledger, self.store, self._prices, self._notifier = ledger, store, prices, notifier
        self._settings, self._clock, self._read_balance, self._in_proposal_mode = settings, clock, read_balance, in_proposal_mode

    # ------------------------------------------------------------------ insumos
    def _today(self, space_id: str) -> date:
        return self._clock().astimezone(ZoneInfo(self._ledger.space(space_id)["timezone"])).date()

    async def _usd_amount(self, rule) -> Decimal | None:
        """El pago de una obligación en USD (redondeo hacia arriba, como al reservar); sin cotización no hay monto."""
        if rule.pay_currency == "USD":
            return Decimal(rule.pay_amount_minor) / 100
        res = await self._prices.usd_rate(rule.pay_currency, self._clock())
        if res.status != "ok" or not res.rate:
            return None
        return Decimal(debit_for_pay(rule.pay_amount_minor, rule.pay_currency, res.rate)) / 100

    async def due_payments(self, space_id: str, until: date) -> list[DuePayment]:
        """Pagos propios del plan, aún sin cubrir, que vencen desde hoy hasta `until` (sin contar lo ya vencido)."""
        row = self._ledger.latest_mandate(space_id)
        first = self._ledger.first_mandate(space_id)
        if row is None or first is None:
            return []
        rules = MandateRules.from_json(row["rules_json"])
        tz = self._ledger.space(space_id)["timezone"]
        first_month = business_month(parse_iso(first["signed_at"]), tz)
        covered = self._ledger.covered_obligations(space_id, self._clock())
        today = self._today(space_id)
        out: list[DuePayment] = []
        year, month = today.year, today.month
        while date(year, month, 1) <= until:
            stamp = f"{year}-{month:02d}"
            for rule in rules.obligations:
                due = date(year, month, rule.due_day)
                if stamp < first_month or (rule.key, stamp) in covered or due < today or due > until:
                    continue
                amount = await self._usd_amount(rule)
                if amount is not None:
                    out.append(DuePayment(rule.key, rule.label, due, amount))
            year, month = _next_month(year, month)
        return out

    async def shortfalls(self, space_id: str) -> tuple[list[Shortfall], Decimal]:
        """(faltantes, reserva disponible en USD). Sin cobros esperados, sin saldo legible o sin plan: nada que avisar."""
        today = self._today(space_id)
        collections = self.store.expected(space_id)
        nxt = next_collection(collections, today)
        mandate = self._ledger.latest_mandate(space_id)
        if nxt is None or mandate is None:
            return [], Decimal(0)
        balance = await self._read_balance(space_id)
        if balance is None:
            return [], Decimal(0)
        target = MandateRules.from_json(mandate["rules_json"]).buffer_target_minor
        held = max(0, balance - self._ledger.reserved_minor(space_id, self._clock()))
        free, reserve = Decimal(max(0, held - target)) / 100, Decimal(min(target, held)) / 100
        payments = await self.due_payments(space_id, nxt.expected_on)
        return find_shortfalls(today=today, payments=payments, collections=collections, free=free,
                               reserve=reserve), reserve

    # ------------------------------------------------------------------ salidas
    async def views(self, space_id: str) -> list[dict]:
        """Los avisos vigentes tal como los ve el panel (`period.shortfall`)."""
        found, reserve = await self.shortfalls(space_id)
        today, proposal = self._today(space_id), self._in_proposal_mode(space_id)
        return [self._view(s, today, proposal, reserve) for s in found]

    @staticmethod
    def _view(s: Shortfall, today: date, proposal: bool, reserve: Decimal) -> dict:
        usd = lambda amount: Money(int(amount * 100), "USD").to_dict()  # noqa: E731
        return {
            "key": s.key, "obligation_key": s.payment.key, "label": s.payment.label,
            "due_on": s.payment.due_on.isoformat(), "collection_on": s.collection.expected_on.isoformat(),
            "collection_label": s.collection.label, "payment": usd(s.payment.amount), "shortfall": usd(s.amount),
            "headline": texts.headline(s), "detail": texts.detail(s, today, proposal), "proposal_mode": proposal,
            "options": texts.options(s, today, reserve),
        }

    async def notify_due(self, space_id: str) -> int:
        """Avisa por Telegram de cada faltante cuyo pago vence en `shortfall_notice_days` días o menos. Una sola vez por
        faltante: sin chat vinculado no se marca (se avisará cuando lo haya); con chat, un envío fallido tampoco se repite."""
        found, reserve = await self.shortfalls(space_id)
        today, proposal, sent = self._today(space_id), self._in_proposal_mode(space_id), 0
        for s in found:
            if (s.payment.due_on - today).days > self._settings.shortfall_notice_days or self.store.was_sent(space_id, s.key):
                continue
            if await self._notifier.shortfall_warned(space_id, texts.telegram_text(s, today, proposal, reserve)):
                self.store.mark_sent(space_id, s.key, self._clock())
                sent += 1
        return sent

    # ------------------------------------------------------------------ demo
    async def simulate_late_collection(self, space_id: str) -> ExpectedCollection | None:
        """«Simular cobro atrasado»: el cobro esperado pasa a llegar unos días DESPUÉS del próximo pago que vence.
        None si no hay ningún pago próximo (sin plan o todo cubierto)."""
        today = self._today(space_id)
        horizon = date(*_next_month(*_next_month(today.year, today.month)), 1)
        ahead = await self.due_payments(space_id, horizon)
        if not ahead:
            return None
        first = min(ahead, key=lambda p: (p.due_on, p.key))
        late = ExpectedCollection(LATE_COLLECTION_LABEL, first.due_on + timedelta(days=LATE_COLLECTION_DAYS))
        self.store.set_expected(space_id, late.label, late.expected_on, self._clock())
        return late
