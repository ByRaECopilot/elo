// «Repartir ahora»: lo que se le dice a la persona según lo que respondió el servidor. Sin React: se prueba con node:test.
import type { RunNowResult } from "../api/types";

/** El toast tras un reparto: qué pasó y, si algo espera su OK, cuántos. */
export function cutNowMessage(r: RunNowResult): string {
  if (r.outcome === "no_income") return "No hay cobros por repartir todavía.";
  if (r.outcome === "paused") return "Tu asistente está en pausa: no moví nada.";
  if (r.outcome === "error" || r.outcome === "no_mandate") return "No pude repartir ahora. No moví nada; inténtalo en un momento.";
  const waiting = r.cut?.pending_approvals ?? 0;
  const base = "Listo: repartí lo cobrado según tu plan.";
  return waiting > 0 ? `${base} ${waiting === 1 ? "Un pago espera" : `${waiting} pagos esperan`} tu OK.` : base;
}

/** Las filas «Requerido · Proyectado» solo se muestran si hay algo que repartir. */
export const NOTHING_TO_SPLIT = "No hay cobros por repartir todavía.";
