// Texto para lectores de pantalla de una fila «etiqueta + cantidad». Sin él, el lector pega los spans vecinos
// («Comida1 pago»). Se pone en un `sr-only` y los spans visuales van `aria-hidden`. Sin React: se prueba con node:test.

/** «Comida: 1 pago, 40,00 US$»: la etiqueta, dos puntos y el resto separado por comas; omite lo vacío. */
export function spoken(label: string, ...parts: (string | null | undefined | false)[]): string {
  const rest = parts.map((p) => (p || "").trim()).filter(Boolean);
  return rest.length ? `${label.trim()}: ${rest.join(", ")}` : label.trim();
}

export const countPagos = (n: number): string => (n === 1 ? "1 pago" : `${n} pagos`);
