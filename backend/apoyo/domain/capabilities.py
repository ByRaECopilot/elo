"""Contrato de billetera por capacidades: lo que una billetera PUEDE hacer, declarado por ella misma.

El núcleo (planner, guardián, registro) no sabe de qué billetera se trata: pregunta «¿puede esto?» y la app habilita o
deshabilita la función. Un adaptador nuevo declara sus capacidades y listo; no se toca el núcleo.

`WalletCapabilities` es un conjunto CERRADO: agregar un valor es una decisión de contrato (spec + ADR), no un detalle de
un adaptador. Lo que no se declara no se puede: ante la duda, la función queda apagada (fail-closed).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Protocol


class WalletCapabilities(StrEnum):
    READ_BALANCES = "read_balances"
    READ_TRANSACTIONS = "read_transactions"
    READ_VAULTS = "read_vaults"
    READ_VAULT_YIELDS = "read_vault_yields"
    READ_CONTACTS = "read_contacts"
    READ_DEPOSIT_ADDRESSES = "read_deposit_addresses"
    READ_FX_QUOTE = "read_fx_quote"          # cuánto cuesta cambiar de moneda (dentro de belo y en el pool de Curve), solo lectura
    WRITE_VAULT_DEPOSIT = "write_vault_deposit"
    TRANSFER = "transfer"
    SWAP = "swap"
    MOVE_BETWEEN_VAULTS = "move_between_vaults"
    CARD_FREEZE = "card_freeze"


CapabilitySet = frozenset[WalletCapabilities]
NO_CAPABILITIES: CapabilitySet = frozenset()
READ_CAPABILITIES: CapabilitySet = frozenset({
    WalletCapabilities.READ_BALANCES, WalletCapabilities.READ_TRANSACTIONS, WalletCapabilities.READ_VAULTS,
    WalletCapabilities.READ_VAULT_YIELDS, WalletCapabilities.READ_CONTACTS, WalletCapabilities.READ_DEPOSIT_ADDRESSES,
})


class CapabilityDeclaring(Protocol):
    """Todo adaptador de billetera (lector, proveedor) declara aquí lo que puede, por espacio: los permisos concedidos
    cambian de una cuenta a otra."""

    def capabilities(self, space_id: str) -> CapabilitySet: ...


def capabilities_of(source: object, space_id: str) -> CapabilitySet:
    """Las capacidades que declara `source` para el espacio. Quien no declara nada no puede nada (fail-closed)."""
    declare = getattr(source, "capabilities", None)
    if declare is None:
        return NO_CAPABILITIES
    return frozenset(WalletCapabilities(c) for c in declare(space_id))


# ---------------------------------------------------------------------------- decisiones por capacidad (puras)
def proposal_mode(caps: CapabilitySet) -> bool:
    """Sin `transfer` el corte no ejecuta: cada línea del reparto queda como PROPUESTA para que la persona la haga."""
    return WalletCapabilities.TRANSFER not in caps


def can_advise_vault(caps: CapabilitySet) -> bool:
    """Recomendar en qué alcancía poner el ahorro exige poder LEER las alcancías."""
    return WalletCapabilities.READ_VAULTS in caps


def can_estimate_vault_yield(caps: CapabilitySet) -> bool:
    """Estimar lo que rendiría exige además leer sus tasas."""
    return WalletCapabilities.READ_VAULT_YIELDS in caps


def can_analyze_bag(caps: CapabilitySet) -> bool:
    """La bolsa de Elo analiza dónde debe estar exigiendo leer las alcancías Y sus tasas."""
    return {WalletCapabilities.READ_VAULTS, WalletCapabilities.READ_VAULT_YIELDS} <= caps


def can_execute_bag(caps: CapabilitySet) -> bool:
    """La bolsa ejecuta solo si la billetera declara que puede mover entre alcancías; sin ella queda en propuesta."""
    return WalletCapabilities.MOVE_BETWEEN_VAULTS in caps


def can_offer_vault_move(caps: CapabilitySet) -> bool:
    """Mover el ahorro a una alcancía (tarjeta «Tu ahorro a tu alcancía») exige poder escribir un depósito."""
    return WalletCapabilities.WRITE_VAULT_DEPOSIT in caps


def can_quote_fx(caps: CapabilitySet) -> bool:
    """Decir cuánto costaría un cambio de moneda exige poder LEER una cotización (nunca ejecutarla)."""
    return WalletCapabilities.READ_FX_QUOTE in caps


def can_compare_twin(caps: CapabilitySet) -> bool:
    """Comparar con el vault de Twin exige poder leer sus rendimientos. Es lo único que se exige: el costo del cambio en el pool
    es un dato aparte (`read_fx_quote`) y, si falta, el texto omite la cifra y dice que no se calculó."""
    return WalletCapabilities.READ_VAULT_YIELDS in caps
