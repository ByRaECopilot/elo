// Textos del borrador de "Cuéntame tu plan" que no dependen de React ni del formato de moneda (se prueban con node:test).

const asNumber = (s: string): number => Number(s.trim().replace(",", "."));

/** Un umbral escrito como «0» está definido pero no es válido (el plan exige mayor que cero): no es lo mismo que «sin definir». */
export type ThresholdState = "unset" | "zero" | "ok";

export function thresholdState(raw: string): ThresholdState {
  const v = raw.trim();
  if (v === "" || !Number.isFinite(asNumber(v))) return "unset";
  return asNumber(v) > 0 ? "ok" : "zero";
}

export const THRESHOLD_UNSET = "Tope de OK: sin definir";
export const THRESHOLD_ZERO = "Tope de OK: 0 no sirve, elige un monto mayor que cero";

/** Título de una fila de apoyo: la persona registrada y, si aún no hay una, el nombre que escribiste («mamá»). */
export function supportTitle(registeredName: string | undefined, hintName: string | undefined, purpose: string): string {
  const who = registeredName ?? (hintName ? `${hintName} (elige a la persona registrada)` : "Beneficiario");
  return purpose ? `${who} · ${purpose}` : who;
}

/** Plan completo de Lucía (los datos de la demo), como lo diría ella. Cabe en la caja de 600 y no deja nada «sin definir». */
export const EXAMPLE_PLAN =
  "Cobro unos USD 2.000 al mes. Pago el alquiler el día 5 (S/ 1.800) y el celular e internet el día 10 (S/ 150). " +
  "Apoyo a mi mamá Graciela con ARS 90.000 para luz y gas, y a mi hermano Tomás con ARS 200.000 para la cuota de la facultad, " +
  "hasta 15 % de mi ingreso. Dejo una reserva de USD 300. Ahorro el 30 % de lo que sobre para el viaje a Rosario, " +
  "meta USD 1.200. Pídeme OK cuando un envío pase de USD 100. Cortes el 15 y a fin de mes a las 18:00.";
