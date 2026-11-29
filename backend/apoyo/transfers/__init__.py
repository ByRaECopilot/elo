"""Transferencias reales por belo para las órdenes (belo→belo, USDT, tope duro de 1 USDT). Apagado por defecto.

Importa al firmante (`apoyo.belo_write`) y lo arma la raíz de composición (`apoyo.app`) con `build_transfers`; el resto de la
aplicación solo conoce el puerto `apoyo.domain.ports.TransferDesk`.
"""

from .factory import build_transfers
from .operator import RoutedOperator
from .service import SWAP_CAP_MINOR, TransferService

__all__ = ["SWAP_CAP_MINOR", "RoutedOperator", "TransferService", "build_transfers"]
