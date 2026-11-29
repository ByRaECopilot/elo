// Aceptación escrita para aprobar una transferencia real a otra cuenta. El servidor da la frase exacta
// (`Intent.transfer_acceptance`) y la vuelve a comprobar al aprobar; aquí solo se decide si el botón se habilita.

/** Sin mayúsculas ni espacios de más: «  acepto  TRANSFERIR 5.00 usdt a otras cuentas » vale. */
export function normalizeAcceptance(text: string): string {
  return text.trim().replace(/\s+/g, " ").toLowerCase();
}

/** ¿Lo escrito coincide con la frase de la orden? Una frase vacía nunca coincide. */
export function acceptanceMatches(typed: string, phrase: string | null | undefined): boolean {
  if (!phrase) return false;
  return normalizeAcceptance(typed) === normalizeAcceptance(phrase);
}

export const TRANSFER_WARNING = "CON ESTA OPERACIÓN SE MOVERÁ REALMENTE TU DINERO";
export const TRANSFER_TRY_SMALL = "Si quieres probar, puedes configurar montos pequeños y ver la transacción operando.";
