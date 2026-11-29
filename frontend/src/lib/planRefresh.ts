// Qué se vuelve a leer cuando el plan cambia. Sin React: se prueba con node:test.

/**
 * El Panel pinta cosas que dependen del plan: el aviso «Falta tu firma», el próximo corte (`period`), la meta del mes
 * (`month`) y el estado. Leer solo el plan dejaba el Panel con lo anterior hasta recargar.
 */
export const PLAN_DEPENDENTS = ["mandate", "state", "period", "month"] as const;
export type PlanReaders = Record<(typeof PLAN_DEPENDENTS)[number], () => Promise<unknown>>;

/** Lee todo lo que depende del plan, en paralelo; si una lectura falla, falla el conjunto. */
export async function refreshPlanWith(readers: PlanReaders): Promise<void> {
  await Promise.all(PLAN_DEPENDENTS.map((key) => readers[key]()));
}
