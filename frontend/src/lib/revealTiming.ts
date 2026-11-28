/**
 * Ritmo de la animación del corte (puro, sin React). El servidor ya registró el corte entero; esto solo decide cuánto
 * se tarda en mostrarlo. Presupuesto: toda la secuencia cabe en `REVEAL_BUDGET_MS`, con cuantas filas tenga el
 * reparto, para que un jurado no piense que se colgó. Las cifras y los textos no dependen de esto.
 */
export const REVEAL_BUDGET_MS = 6000;
const MIN_STEP_MS = 500;

export type RevealTiming = { leadMs: number; stepMs: number; procMs: number };

/** `rows` = filas del reparto (movimientos + la reserva). */
export function revealTiming(rows: number, reducedMotion: boolean): RevealTiming {
  const leadMs = reducedMotion ? 300 : 400;
  const fit = Math.floor((REVEAL_BUDGET_MS - leadMs) / Math.max(1, rows));
  const stepMs = Math.max(MIN_STEP_MS, Math.min(reducedMotion ? 600 : 2200, fit));
  const procMs = reducedMotion ? 0 : Math.min(900, Math.floor(stepMs * 0.45));
  return { leadMs, stepMs, procMs };
}

/** Duración total de la secuencia (para el presupuesto y los tests). */
export function revealDurationMs(rows: number, reducedMotion: boolean): number {
  const { leadMs, stepMs } = revealTiming(rows, reducedMotion);
  return leadMs + rows * stepMs;
}
