"""PriceFeed (api-contract §5.2): API pública de Belo para USD→ARS; USD→PEN y dólares digitales, tasas simuladas fijas.

`usd_rate` nunca lanza. Una lectura se usa tal cual si tiene ≤ 300 s; hasta 24 h se marca «de respaldo»;
sin lectura utilizable se usa la tasa fija de `Settings` (fuente `static_fallback`, si está configurada) o `unavailable`.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Protocol

import httpx

from apoyo.config import Settings
from apoyo.domain.types import FxSource, QuoteRecord

log = logging.getLogger("apoyo.prices")


@dataclass(frozen=True)
class FxResolution:
    status: Literal["ok", "unavailable"]
    rate: Decimal | None
    source: FxSource | None
    quote_id: str | None
    pair_code: str | None
    fetched_at: datetime | None


UNAVAILABLE = FxResolution("unavailable", None, None, None, None, None)


class QuoteStore(Protocol):
    def insert_quote(self, rec: QuoteRecord) -> None: ...
    def latest_ok_quote(self, pair_code: str) -> QuoteRecord | None: ...


class PriceFeed(Protocol):
    async def usd_rate(self, pay_currency: str, now: datetime) -> FxResolution: ...
    async def refresh(self) -> list[QuoteRecord]: ...
    def last_quote(self) -> QuoteRecord | None: ...
    def status(self, now: datetime) -> Literal["ok", "fallback", "error"]: ...


def _simulated(settings: Settings, currency: str) -> FxResolution | None:
    rate = settings.sim_fx_rates.get(currency)
    if rate is None:
        return None
    return FxResolution("ok", rate, "simulated_fixed", None, None, None)


async def _default_get(url: str, timeout: float) -> Any:
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        return resp.json()


class BeloPublicPriceFeed:
    def __init__(self, settings: Settings, clock: Callable[[], datetime] | None = None,
                 store: QuoteStore | None = None,
                 http_get: Callable[[str, float], Awaitable[Any]] | None = None) -> None:
        self.settings = settings
        self._clock = clock or (lambda: datetime.now(UTC))
        self._store = store
        self._get = http_get or _default_get
        self._last: QuoteRecord | None = None
        self._last_attempt: datetime | None = None
        self._last_failed = False
        self._band_cache: tuple[datetime, list] | None = None

    async def refresh(self) -> list[QuoteRecord]:
        now = self._clock()
        self._last_attempt = now
        pair = self.settings.ars_pair
        try:
            data = await asyncio.wait_for(self._get(self.settings.price_url, self.settings.price_timeout_s),
                                          self.settings.price_timeout_s + 1)
            rec = self._parse(data, pair, now)
        except Exception as exc:  # el tipo se persiste; nunca se traga en silencio
            log.warning("price_refresh_failed type=%s", type(exc).__name__)
            rec = QuoteRecord(uuid.uuid4().hex, pair, None, None, None, "error", type(exc).__name__, now)
        self._last_failed = rec.status == "error"
        if rec.status == "ok":
            self._last = rec
        if self._store is not None:
            self._store.insert_quote(rec)
        return [rec]

    @staticmethod
    def _parse(data: Any, pair: str, now: datetime) -> QuoteRecord:
        if not isinstance(data, list):
            raise ValueError("respuesta de precios ilegible")
        for item in data:
            if not isinstance(item, dict) or item.get("pairCode") != pair:
                continue
            try:
                Decimal(str(item["bid"]))
                Decimal(str(item["ask"]))
            except (KeyError, InvalidOperation):
                log.warning("price_item_unparseable pair=%s", pair)
                continue
            spread = item.get("spread")
            return QuoteRecord(uuid.uuid4().hex, pair, str(item["bid"]), str(item["ask"]),
                               None if spread is None else str(spread), "ok", None, now)
        raise ValueError(f"par {pair} ausente")

    async def pair_band(self, pair_codes: tuple[str, ...], now: datetime) -> tuple[Decimal, Decimal] | None:
        """(bid, ask) PÚBLICOS de belo para el primer par de `pair_codes` que publique, o None (nunca lanza). Se lee la misma
        lista pública que usa la cotización del peso, con caché corta; no se inventa nada si el par no está."""
        try:
            cached = self._band_cache
            if cached is None or (now - cached[0]).total_seconds() > self.settings.price_refresh_s:
                data = await asyncio.wait_for(self._get(self.settings.price_url, self.settings.price_timeout_s),
                                              self.settings.price_timeout_s + 1)
                if not isinstance(data, list):
                    return None
                cached = self._band_cache = (now, data)
            for code in pair_codes:
                for item in cached[1]:
                    if isinstance(item, dict) and item.get("pairCode") == code:
                        bid, ask = Decimal(str(item["bid"])), Decimal(str(item["ask"]))
                        if bid.is_finite() and ask.is_finite() and 0 < bid <= ask:
                            return bid, ask
            return None
        except Exception as exc:  # noqa: BLE001 — sin precio público no hay con qué comparar: el que llama falla cerrado
            log.warning("pair_band_failed type=%s", type(exc).__name__)
            return None

    def last_quote(self) -> QuoteRecord | None:
        if self._last is None and self._store is not None:
            self._last = self._store.latest_ok_quote(self.settings.ars_pair)
        return self._last

    def status(self, now: datetime) -> Literal["ok", "fallback", "error"]:
        q = self.last_quote()
        if q is None:
            return "error"
        age = (now - q.fetched_at).total_seconds()
        if age <= self.settings.fx_fresh_seconds and not self._last_failed:
            return "ok"
        return "fallback" if age <= self.settings.fx_fallback_seconds else "error"

    async def usd_rate(self, pay_currency: str, now: datetime) -> FxResolution:
        try:
            sim = _simulated(self.settings, pay_currency)
            if sim is not None and pay_currency != "ARS":
                return sim
            if pay_currency != "ARS":
                return UNAVAILABLE
            stale = self._last_attempt is None or (now - self._last_attempt).total_seconds() > self.settings.price_refresh_s
            if stale:
                await self.refresh()
            q = self.last_quote()
            if q is not None and q.bid is not None:
                age = (now - q.fetched_at).total_seconds()
                if age <= self.settings.fx_fresh_seconds:
                    return FxResolution("ok", Decimal(q.bid), "belo_public_api", q.id, q.pair_code, q.fetched_at)
                if age <= self.settings.fx_fallback_seconds:
                    return FxResolution("ok", Decimal(q.bid), "belo_public_api_fallback", q.id, q.pair_code, q.fetched_at)
            if self.settings.ars_static_fallback_rate is not None:
                return FxResolution("ok", self.settings.ars_static_fallback_rate, "static_fallback", None, None, None)
            return UNAVAILABLE
        except Exception:
            log.exception("usd_rate_failed")
            return UNAVAILABLE


class FixedPriceFeed:
    """Cotización fija sin red (tests y desarrollo sin internet). `ars=None` simula «sin cotización»."""

    def __init__(self, settings: Settings | None = None, ars: Decimal | None = Decimal("1750"),
                 source: FxSource = "belo_public_api", clock: Callable[[], datetime] | None = None) -> None:
        self.settings = settings or Settings()
        self.ars = ars
        self.source = source
        self._clock = clock or (lambda: datetime.now(UTC))
        self.bands: dict[str, tuple[Decimal, Decimal]] = {}      # (bid, ask) públicos por par, para las pruebas

    async def pair_band(self, pair_codes: tuple[str, ...], now: datetime) -> tuple[Decimal, Decimal] | None:
        return next((self.bands[c] for c in pair_codes if c in self.bands), None)

    async def usd_rate(self, pay_currency: str, now: datetime) -> FxResolution:
        if pay_currency == "ARS":
            if self.ars is None:
                return UNAVAILABLE
            return FxResolution("ok", self.ars, self.source, None, "USDT/ARS", now)
        return _simulated(self.settings, pay_currency) or UNAVAILABLE

    async def refresh(self) -> list[QuoteRecord]:
        return []

    def last_quote(self) -> QuoteRecord | None:
        if self.ars is None:
            return None
        return QuoteRecord("fixed-quote", "USDT/ARS", str(self.ars), str(self.ars), None, "ok", None, self._clock())

    def status(self, now: datetime) -> Literal["ok", "fallback", "error"]:
        return "error" if self.ars is None else ("ok" if self.source == "belo_public_api" else "fallback")
