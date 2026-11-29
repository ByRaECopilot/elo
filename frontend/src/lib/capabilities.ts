// Contrato de billetera por capacidades (lado de la pantalla). La lista llega en `/state`: lo que la billetera de la
// cuenta puede hacer HOY. La pantalla muestra u oculta cada función preguntando por su capacidad, nunca por la billetera.
import type { WalletCapability } from "../api/types.ts";

export type CapabilityLists = {
  capabilities?: readonly WalletCapability[] | null;
  capabilities_on_connect?: readonly WalletCapability[] | null;
};

/** ¿La billetera puede esto ahora? Sin lista (estado aún sin cargar o servidor viejo) no puede nada: la función queda oculta. */
export function can(state: CapabilityLists | null | undefined, cap: WalletCapability): boolean {
  return Boolean(state?.capabilities?.includes(cap));
}

/** ¿Puede esto ahora, o lo daría al conectar o reconectar belo con más permisos? Las lecturas que piden conectar siguen a la vista. */
export function canOrOnConnect(state: CapabilityLists | null | undefined, cap: WalletCapability): boolean {
  return can(state, cap) || Boolean(state?.capabilities_on_connect?.includes(cap));
}
