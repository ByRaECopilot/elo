"""`BeloOperator` de la aplicación cuando las órdenes pueden salir por belo: el simulador atiende a la demo y a todo lo que
no es real; un espacio con datos reales solo manda por belo una transferencia COTIZADA y aprobada (`TransferService.execute`).
Cualquier otra operación sobre un espacio real (pagar una factura, convertir a la meta) no tiene riel en belo: se rechaza antes
de enviar nada.
"""

from __future__ import annotations

from collections.abc import Callable

from apoyo.belo import BeloOperator, DestinationRef, OperationReceipt, Payment

from .service import TransferService


class RoutedOperator:
    provider = "simulated"      # el del simulador, que es lo que la demo espera; `provider_for` dice el de cada espacio

    def __init__(self, sim: BeloOperator, transfers: TransferService, is_real: Callable[[str], bool]) -> None:
        self._sim, self._transfers, self._is_real = sim, transfers, is_real

    def provider_for(self, space_id: str) -> str:
        return "mcp" if self._is_real(space_id) else "simulated"

    async def send_transfer(self, space_id: str, *, destination: DestinationRef, payment: Payment, reference: str,
                            idempotency_key: str) -> OperationReceipt:
        if not self._is_real(space_id):
            return await self._sim.send_transfer(space_id, destination=destination, payment=payment,
                                                 reference=reference, idempotency_key=idempotency_key)
        return await self._transfers.execute(space_id, idempotency_key)

    async def pay_bill(self, space_id: str, *, destination: DestinationRef, payment: Payment, reference: str,
                       idempotency_key: str) -> OperationReceipt:
        if not self._is_real(space_id):
            return await self._sim.pay_bill(space_id, destination=destination, payment=payment, reference=reference,
                                            idempotency_key=idempotency_key)
        return _no_rail()

    async def convert_to_goal(self, space_id: str, *, payment: Payment, to_asset: str,
                              idempotency_key: str) -> OperationReceipt:
        if not self._is_real(space_id):
            return await self._sim.convert_to_goal(space_id, payment=payment, to_asset=to_asset,
                                                   idempotency_key=idempotency_key)
        return _no_rail()

    async def get_operation(self, space_id: str, idempotency_key: str) -> OperationReceipt | None:
        return await self._sim.get_operation(space_id, idempotency_key) if not self._is_real(space_id) else None


def _no_rail() -> OperationReceipt:
    """Nada salió: Elo no envía esto por belo."""
    return OperationReceipt("failed", None, None, None, None, "NO_RAIL", {"stage": "not_sent"})
