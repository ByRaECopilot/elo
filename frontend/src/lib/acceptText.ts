// «Acepto transferir XXX USDT a otras cuentas»: la aceptación escrita de «Asistente activo» y de «Repartir ahora» con él. Es la
// misma frase, la misma comparación y el mismo aviso en rojo que al aprobar una transferencia real (`transferAcceptance.ts`);
// el servidor la verifica de nuevo y esto solo habilita el botón. Sin React: se prueba con node:test.
export {
  TRANSFER_TRY_SMALL as MONEY_HINT,
  TRANSFER_WARNING as MONEY_WARNING,
  acceptanceMatches as acceptMatches,
  normalizeAcceptance as normalizeAccept,
} from "./transferAcceptance.ts";

/** El texto que se pide con un monto en unidades mínimas: «Acepto transferir 165.72 USDT a otras cuentas». */
export function acceptTextFor(totalMinor: number): string {
  const major = Math.floor(totalMinor / 100);
  const cents = String(totalMinor % 100).padStart(2, "0");
  return `Acepto transferir ${major}.${cents} USDT a otras cuentas`;
}
