"""Gastos: lo que la persona paga con belo aparece solo en la actividad de su cuenta (movimientos `out` que el
observador clasificó `other`). El agente los categoriza y la persona puede corregir la categoría o dejar un detalle.

Es un registro: no pasa por la política, no llega al ejecutor ni a Belo y no mueve dinero; solo se resta de «Libre»
en Tu mes. El monto se guarda también en USD, convertido con la cotización del `PriceFeed` en el momento de
categorizarlo: Tu mes (en USD) no cambia después aunque la tasa cambie."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import datetime

from apoyo.domain import debit_for_pay
from apoyo.domain.expenses import CATEGORIES, clean_note, guess_category
from apoyo.domain.money import EXPONENTS
from apoyo.domain.ports import Notifier, NullNotifier
from apoyo.domain.types import ApoyoError, NotFound
from apoyo.ledger import Ledger
from apoyo.prices import PriceFeed

from .privacy import llm_safe_text

log = logging.getLogger("apoyo.expenses")
CategorizeFn = Callable[[str, str | None], Awaitable[str | None]]    # (comercio, espacio) -> categoría o None


class _Keep:
    """Marca «no tocar» para el detalle (None ya significa «quitarlo»)."""


KEEP = _Keep()


class ExpenseInvalid(ApoyoError):
    http_status, code = 422, "EXPENSE_INVALID"


class ExpenseRateUnavailable(ApoyoError):
    http_status, code = 503, "FX_QUOTE_UNAVAILABLE"


class ExpenseService:
    def __init__(self, ledger: Ledger, prices: PriceFeed, clock: Callable[[], datetime],
                 notifier: Notifier | None = None, categorize: CategorizeFn | None = None) -> None:
        self._ledger = ledger
        self._prices = prices
        self._clock = clock
        self._notifier = notifier or NullNotifier()
        self._categorize = categorize
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def quote_usd(self, currency: str, amount_minor: int) -> tuple[int, str | None, str | None]:
        """(USD en centavos, tasa, fuente). USD no se convierte. Sin cotización confiable lanza `ExpenseRateUnavailable`."""
        if currency == "USD":
            return amount_minor, None, None
        if currency not in EXPONENTS:
            raise ExpenseInvalid("Moneda no admitida.")
        fx = await self._prices.usd_rate(currency, self._clock())
        if fx.status != "ok" or fx.rate is None or fx.rate <= 0:
            raise ExpenseRateUnavailable("No tengo una cotización confiable para convertir ese gasto a USD.")
        return max(1, debit_for_pay(amount_minor, currency, fx.rate)), str(fx.rate), fx.source

    @staticmethod
    def _llm_text(movement: sqlite3.Row, text: str) -> str | None:
        """Lo que sale hacia el modelo. Un gasto de la cuenta real de belo (`provider` «mcp») manda solo lo mínimo y, si el
        texto trae datos personales, nada (se categoriza por reglas); la demo manda su texto de ejemplo tal cual."""
        if movement["provider"] != "mcp":
            return text or None
        safe = llm_safe_text(text)
        if safe is None and text:
            log.info("expense_llm_skipped_personal_data")          # solo el hecho: nunca el texto
        return safe

    async def ingest(self, space_id: str) -> list[str]:
        """Categoriza los gastos nuevos de la cuenta y avisa (una vez, en lote). Devuelve los movimientos nuevos."""
        async with self._locks[space_id]:
            new: list[str] = []
            for m in self._ledger.expenses.unlabeled(space_id):
                if m["currency"] not in EXPONENTS:
                    continue
                try:
                    usd, rate, source = await self.quote_usd(m["currency"], m["amount_minor"])
                except ApoyoError:
                    continue                       # sin cotización: se reintenta en la próxima vuelta
                text = " ".join(x for x in (m["counterparty"], m["description"]) if x)
                category, by = guess_category(text), "rules"
                to_llm = self._llm_text(m, text)
                if category == "other" and self._categorize is not None and to_llm:
                    try:
                        guessed = await self._categorize(to_llm, space_id)
                    except Exception as exc:
                        log.warning("expense_categorize_failed type=%s", type(exc).__name__)
                        guessed = None
                    if guessed in CATEGORIES and guessed != "other":
                        category, by = guessed, "llm"
                if self._ledger.expenses.add_first_label(
                        space_id=space_id, movement_id=m["id"], category=category, categorized_by=by, usd_minor=usd,
                        fx_rate=rate, fx_source=source, now=self._clock()):
                    new.append(m["id"])
        if new:
            try:
                await self._notifier.expenses_recorded(space_id, new)
            except Exception as exc:
                log.warning("expense_notify_failed type=%s", type(exc).__name__)
        return new

    def relabel(self, space_id: str, movement_id: str, *, category: str | None = None,
                note: str | None | _Keep = KEEP, channel: str, session_id: str | None = None,
                telegram_link_id: str | None = None) -> sqlite3.Row:
        """Corrige la categoría y/o el detalle de un gasto propio. Sin cambios reales no escribe nada."""
        if category is not None and category not in CATEGORIES:
            raise ExpenseInvalid("Esa categoría no existe.")
        for _ in range(3):
            row = self._ledger.expenses.get(movement_id)
            if row is None or row["space_id"] != space_id:
                raise NotFound("No encontrado.")
            new_note = row["note"] if isinstance(note, _Keep) else clean_note(note)
            by = "user" if category is not None else row["categorized_by"]
            new_category = category or row["category"]
            if (new_category, new_note, by) == (row["category"], row["note"], row["categorized_by"]):
                return row
            if self._ledger.expenses.add_revision(
                    previous=row, category=new_category, categorized_by=by, note=new_note, channel=channel,
                    session_id=session_id, telegram_link_id=telegram_link_id, now=self._clock()):
                return self._ledger.expenses.get(movement_id)
        raise ExpenseInvalid("El gasto cambió mientras lo editabas; vuelve a intentarlo.")

    def find_match(self, space_id: str, amount_minor: int, currency: str) -> sqlite3.Row | None:
        """El gasto reciente con ese monto exacto en esa moneda (el más nuevo), para asociarle un detalle."""
        return next((r for r in self._ledger.expenses.recent(space_id)
                     if r["amount_minor"] == amount_minor and r["currency"] == currency), None)
