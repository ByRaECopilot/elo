// Orden en que se reparte cada corte: los dos predefinidos, «Personalizado» (cualquier otra permutación) y el
// movimiento de filas. Sin React: se prueba con node:test.
import type { Bucket } from "../api/types.ts";

export type OrderChoice = "end" | "first" | "custom";

export const ORDERS: Record<Exclude<OrderChoice, "custom">, Bucket[]> = {
  end: ["obligations", "team", "support", "buffer", "savings"],
  first: ["savings", "obligations", "team", "support", "buffer"],
};

export const sameOrder = (a: readonly Bucket[], b: readonly Bucket[]): boolean =>
  a.length === b.length && a.every((x, i) => x === b[i]);

/** Qué opción del conmutador corresponde al orden: uno de los predefinidos o «Personalizado». */
export const choiceOf = (o: readonly Bucket[]): OrderChoice =>
  sameOrder(o, ORDERS.end) ? "end" : sameOrder(o, ORDERS.first) ? "first" : "custom";

/** Copia con el elemento de `from` puesto en la posición `to`; fuera de rango no cambia nada. */
export function moveItem<T>(list: readonly T[], from: number, to: number): T[] {
  const out = [...list];
  if (from === to || from < 0 || to < 0 || from >= out.length || to >= out.length) return out;
  const [item] = out.splice(from, 1);
  out.splice(to, 0, item);
  return out;
}

/** La fila sobre la que está el puntero (por su coordenada Y) dados los bordes de cada fila; el extremo más cercano si está fuera. */
export function rowIndexAt(rows: readonly { top: number; bottom: number }[], y: number): number {
  if (rows.length === 0) return -1;
  const at = rows.findIndex((r) => y >= r.top && y < r.bottom);
  if (at >= 0) return at;
  return y < rows[0].top ? 0 : rows.length - 1;
}

/** Mueve `bucket` al lugar que ocupa `target`, sobre el orden completo (el equipo oculto conserva su sitio relativo). */
export function moveBucket(order: readonly Bucket[], bucket: Bucket, target: Bucket): Bucket[] {
  return moveItem(order, order.indexOf(bucket), order.indexOf(target));
}

/** Apoyo antes que los pagos propios: el servidor pide que la persona lo reconozca al firmar. */
export const supportBeforePayments = (o: readonly Bucket[]): boolean => o.indexOf("support") < o.indexOf("obligations");

/** Código con que el servidor pide reconocer ese orden (`acknowledged_warnings`). */
export const SUPPORT_BEFORE_OBLIGATIONS = "SUPPORT_BEFORE_OBLIGATIONS";
