// Textos del borrador de "Cuéntame tu plan" que no dependen de React ni del formato de moneda (se prueban con node:test).

const asNumber = (s: string): number => Number(s.trim().replace(",", "."));

/** Un umbral escrito como «0» está definido pero no es válido (el plan exige mayor que cero): no es lo mismo que «sin definir». */
export type ThresholdState = "unset" | "zero" | "ok";

export function thresholdState(raw: string): ThresholdState {
  const v = raw.trim();
  if (v === "" || !Number.isFinite(asNumber(v))) return "unset";
  return asNumber(v) > 0 ? "ok" : "zero";
}

export const THRESHOLD_UNSET = "Umbral: sin definir";
export const THRESHOLD_ZERO = "Umbral: 0 no sirve, elige un monto mayor que cero";

/** Título de una fila de apoyo: la persona registrada y, si aún no hay una, el nombre que escribiste («mamá»). */
export function supportTitle(registeredName: string | undefined, hintName: string | undefined, purpose: string): string {
  const who = registeredName ?? (hintName ? `${hintName} (elige a la persona registrada)` : "Beneficiario");
  return `${who} · ${purpose || "sin propósito"}`;
}
