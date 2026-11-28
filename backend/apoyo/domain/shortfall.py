"""Aviso de faltante (puro, sin E/S ni reloj): ¿alcanza lo que hay para los pagos que vencen antes del próximo cobro?

Todo en `Decimal` (USD). El faltante se mide contra lo LIBRE (saldo sin lo reservado ni la reserva objetivo; los cobros
ya entrados y sin repartir ya están dentro del saldo). La reserva se evalúa aparte: dice si podría cubrir el hueco, es
una opción que la persona decide.

Sin fechas de cobro esperadas no hay horizonte y no hay aviso: nada se supone.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

ZERO = Decimal(0)


@dataclass(frozen=True)
class DuePayment:
    key: str                 # clave de la obligación del plan
    label: str
    due_on: date
    amount: Decimal          # USD


@dataclass(frozen=True)
class ExpectedCollection:
    label: str
    expected_on: date


@dataclass(frozen=True)
class Shortfall:
    payment: DuePayment
    collection: ExpectedCollection
    amount: Decimal          # lo que falta para ESTE pago, USD
    reserve_covers: bool     # la reserva alcanza para todo lo que falta hasta este pago

    @property
    def key(self) -> str:
        """Identifica el faltante: el mismo pago ante el mismo cobro es el mismo aviso aunque el monto se mueva."""
        return f"{self.payment.key}:{self.payment.due_on.isoformat()}:{self.collection.expected_on.isoformat()}"


def next_collection(collections: Iterable[ExpectedCollection], today: date) -> ExpectedCollection | None:
    """El cobro esperado más cercano que todavía no pasó (hoy cuenta)."""
    ahead = [c for c in collections if c.expected_on >= today]
    return min(ahead, key=lambda c: (c.expected_on, c.label)) if ahead else None


def find_shortfalls(*, today: date, payments: Iterable[DuePayment], collections: Iterable[ExpectedCollection],
                    free: Decimal, reserve: Decimal) -> list[Shortfall]:
    """Un `Shortfall` por cada pago que vence antes del próximo cobro esperado y no queda cubierto con lo libre.

    Los pagos se acumulan por fecha: cada uno compite por lo libre que dejaron los anteriores, de modo que la suma de
    los faltantes es exactamente lo que falta en total.
    """
    nxt = next_collection(collections, today)
    if nxt is None:
        return []
    free, reserve = max(ZERO, free), max(ZERO, reserve)
    before = sorted((p for p in payments if today <= p.due_on < nxt.expected_on and p.amount > 0),
                    key=lambda p: (p.due_on, p.key))
    out: list[Shortfall] = []
    need, gap_before = ZERO, ZERO
    for p in before:
        need += p.amount
        gap = max(ZERO, need - free)
        if gap > gap_before:
            out.append(Shortfall(p, nxt, gap - gap_before, gap <= reserve))
        gap_before = gap
    return out
