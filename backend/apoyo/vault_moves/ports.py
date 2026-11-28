"""Lo que el servicio lee de fuera: el registro principal (solo lectura), el saldo real y el vínculo de escritura."""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal
from typing import Protocol

from apoyo.domain import parse_iso

from .policy import SourceFacts


class SourceReader(Protocol):
    """El registro principal, solo lectura. Un ahorro es la fuente del movimiento; el servicio nunca lo escribe."""

    def space_kind(self, space_id: str) -> str | None: ...
    def timezone(self, space_id: str) -> str: ...
    def space_paused(self, space_id: str) -> bool: ...
    def source(self, space_id: str, intent_id: str) -> SourceFacts | None: ...
    def eligible(self, space_id: str) -> list[tuple[str, SourceFacts]]: ...


class BalanceSource(Protocol):
    async def balance_minor(self, space_id: str, currency: str) -> int | None:
        """Saldo real disponible en esa moneda (centavos). None si no se pudo leer o la forma es desconocida."""


class LedgerSources:
    """`SourceReader` sobre el registro principal. Duck-typed: usa `space`, `intent`, `status_of`, `is_paused` y
    `intents_with_status` del `Ledger`."""

    def __init__(self, ledger, clock) -> None:
        self._l, self._clock = ledger, clock

    def space_kind(self, space_id: str) -> str | None:
        row = self._l.space(space_id)
        return row["kind"] if row else None

    def timezone(self, space_id: str) -> str:
        return self._l.space(space_id)["timezone"]

    def space_paused(self, space_id: str) -> bool:
        return bool(self._l.is_paused(space_id))

    def _facts(self, row, status: str) -> SourceFacts:
        return SourceFacts(row["space_id"], row["kind"], status, parse_iso(row["created_at"]), int(row["amount_minor"]))

    def source(self, space_id: str, intent_id: str) -> SourceFacts | None:
        row = self._l.intent(intent_id)
        if row is None or row["space_id"] != space_id:
            return None
        return self._facts(row, self._l.status_of(intent_id, self._clock()))

    def eligible(self, space_id: str) -> list[tuple[str, SourceFacts]]:
        rows = self._l.intents_with_status(space_id, self._clock())
        return [(r["id"], self._facts(r, r["status"])) for r in rows
                if r["kind"] == "savings_conversion" and r["status"] in ("executed", "proposed")]


class LinkBalances:
    """Saldo real por la conexión de LECTURA (`account:read`), que es la que ya existe. El vínculo de escritura solo
    tiene permisos de alcancías."""

    def __init__(self, link) -> None:
        self._link = link

    async def balance_minor(self, space_id: str, currency: str) -> int | None:
        try:
            rows = await self._link.balances(space_id)
        except Exception:  # noqa: BLE001 — cualquier fallo es «saldo ilegible»: no se mueve nada
            return None
        for r in rows if isinstance(rows, list) else []:
            if isinstance(r, dict) and r.get("currency") == currency:
                try:
                    amount = Decimal(str(r.get("available")))
                except Exception:  # noqa: BLE001
                    return None
                return int((amount * 100).to_integral_value(rounding=ROUND_DOWN)) if amount.is_finite() and amount >= 0 else None
        return None


def minor_to_decimal(minor: int) -> Decimal:
    return Decimal(minor) / 100

