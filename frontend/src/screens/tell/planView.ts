import { fmtMinor } from "../../lib/format.ts";

// Qué muestra la pestaña Plan. Sin React: se prueba con node:test.
// Sin plan firmado se muestra directo el formulario de «Cuéntame tu plan» (la firma sigue siendo obligatoria
// para que Elo mueva algo, pero se pide dentro del formulario, no en una pantalla previa).
export type PlanTabView = "form" | "plan";

export const planTabView = (m: { mandate: { rules: unknown } | null }): PlanTabView =>
  m.mandate?.rules ? "plan" : "form";

/** La línea de «Tus pagos» en la pestaña Plan: lo que suman por moneda al mes, o que no hay pagos propios (un plan de solo apoyo). */
export function obligationsLine(obligations: { pay_currency: string; pay_amount_minor: number }[]): string {
  if (obligations.length === 0) return "Sin pagos propios";
  const by = new Map<string, number>();
  for (const o of obligations) by.set(o.pay_currency, (by.get(o.pay_currency) ?? 0) + o.pay_amount_minor);
  return `${[...by].map(([c, m]) => fmtMinor(m, c)).join(" + ")} al mes`;
}
