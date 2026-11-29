"""Borrado de cuenta: saca del servidor TODO lo de un espacio `owner`, en todos los archivos sqlite donde vive.

Orden: primero los archivos auxiliares (vínculos con belo, movimientos, órdenes, bolsa, avisos, borrador, simulador) y el
registro principal al final. Si algo falla a medias, el espacio sigue existiendo y la persona puede repetir el borrado;
al revés quedarían filas sueltas sin espacio al que volver. Cada archivo se borra en su propia transacción.

Dinero en vuelo: mientras haya una operación cuyo resultado belo todavía no cerró, el borrado se rechaza (`in_flight`).
Borrar el rastro de una transferencia que quizá se está ejecutando dejaría dinero sin cuenta a la que atribuirlo.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from apoyo.domain import iso
from apoyo.ledger.erase import erase_space

IN_FLIGHT_WINDOW = timedelta(days=7)      # el mismo horizonte con que las órdenes abiertas se siguen sondeando


@dataclass
class AccountEraser:
    ledger: object
    clock: Callable[[], datetime]
    link_store: object | None = None          # LinkStore: vínculo de lectura con belo
    proposals: object | None = None           # ProposalStore: cortes en modo propuesta
    sim: object | None = None                 # SimulatedBelo: saldos y movimientos simulados
    moves_stores: tuple = field(default_factory=tuple)      # MovesStore: vínculo de escritura y movimientos a alcancías
    transfer_store: object | None = None      # TransferStore: órdenes de transferencia y cambio
    bag_store: object | None = None
    assistant_store: object | None = None
    shortfall_store: object | None = None
    onboarding: object | None = None
    real: object | None = None                # RealBelo: cachés en memoria
    vault_in_flight: Callable[[str, datetime], bool] | None = None    # ¿hay un movimiento a alcancía sin cerrar? (lo arma la raíz)

    def in_flight(self, space_id: str) -> list[str]:
        """Qué sigue en el aire para este espacio (vacío = se puede borrar). Solo códigos, nunca datos de la persona."""
        now = self.clock()
        out: list[str] = []
        since = iso(now - IN_FLIGHT_WINDOW)
        if any(i["status"] == "unknown" and i["created_at"] >= since
               for i in self.ledger.intents_with_status(space_id, now)):
            out.append("PAYMENT_RESULT_UNKNOWN")
        if self.transfer_store is not None and self.transfer_store.open_orders(space_id, now):
            out.append("TRANSFER_OPEN")
        if self.vault_in_flight is not None and self.vault_in_flight(space_id, now):
            out.append("VAULT_MOVE_OPEN")
        return out

    def erase(self, space_id: str) -> dict[str, int]:
        """Borra todo el espacio. Devuelve filas borradas por tabla (solo conteos, para el log y las pruebas)."""
        counts: dict[str, int] = {}
        for part in (self.link_store, self.proposals, self.sim, *self.moves_stores, self.transfer_store, self.bag_store, self.assistant_store,
                     self.shortfall_store, self.onboarding):
            if part is not None:
                for table, n in part.purge_space(space_id).items():
                    counts[table] = counts.get(table, 0) + n
        if self.real is not None:
            self.real.forget(space_id)
        counts.update({f"ledger.{t}": n for t, n in erase_space(self.ledger, space_id).items()})
        return counts
