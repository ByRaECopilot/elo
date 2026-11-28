// Qué falta para firmar y qué apoyos quedan fuera de lo firmado. Sin React: se prueba con node:test.
// Regla: un pago propio entra al plan solo con su destino de pago, y un apoyo con persona registrada, su cuenta, un
// monto y un propósito; si no, queda «pendiente» y no se firma. Lo demás (equipo, tope, reserva, ahorro, umbral) sigue obligatorio.
import type { Form, OblRow, SupRow } from "./model";
import { isDay, isPct, isPositive } from "./numbers.ts";

/** Dónde se corrige: el mismo objetivo que abre la ventana de edición. */
export type IssueTarget = { type: "obl" | "team"; id: string } | { type: "cap" | "buffer" | "savings" | "threshold" };
export type SignIssue = { text: string; target: IssueTarget | null };

export const isSupportReady = (s: SupRow): boolean =>
  !!s.beneficiary_id && !!s.destination_id && isPositive(s.amount) && s.purpose.trim() !== "";

/** Por qué un apoyo no entra todavía; null si entra. */
export function supportPendingReason(s: SupRow): string | null {
  if (!s.beneficiary_id) return "Pendiente: registra a esta persona para incluirla";
  if (!s.destination_id) return "Pendiente: registra su cuenta de destino para incluirla";
  if (!isPositive(s.amount)) return "Pendiente: falta el monto para incluirla";
  if (s.purpose.trim() === "") return "Pendiente: falta para qué es para incluirla";
  return null;
}

export const signableSupport = (f: Form): SupRow[] => f.support.filter(isSupportReady);

/** Un pago propio entra al plan solo con su destino de pago registrado (el backend rechaza un pago sin destino). */
export const isObligationSignable = (o: OblRow): boolean => !!o.destination_id;
export const signableObligations = (f: Form): OblRow[] => f.obligations.filter(isObligationSignable);

/** Por qué un pago propio no entra todavía; null si entra. */
export const obligationPendingReason = (o: OblRow): string | null =>
  isObligationSignable(o) ? null : "Pendiente: registra el destino de pago para incluirlo";

/** Nombres de los pagos propios que no se firmarán («alquiler», «celular»), en el orden del formulario. */
export const pendingObligationNames = (f: Form): string[] =>
  f.obligations.filter((o) => !isObligationSignable(o)).map((o) => o.label.trim() || "pago sin nombre");

/** Todo lo que queda fuera de lo firmado: primero los pagos propios, luego los apoyos. */
export const unsignedNames = (f: Form, nameOf: (s: SupRow) => string | undefined): string[] => [
  ...pendingObligationNames(f),
  ...pendingSupportNames(f, nameOf),
];

/** Nombres de los apoyos que no se firmarán, en el orden del formulario («mamá», «hermano»). */
export function pendingSupportNames(f: Form, nameOf: (s: SupRow) => string | undefined): string[] {
  return f.support
    .filter((s) => !isSupportReady(s))
    .map((s) => nameOf(s) || s.hint_name || s.purpose.trim() || "apoyo sin nombre");
}

/** Nada entra en lo firmado: ni pagos con destino, ni equipo, ni apoyos completos. */
export const nothingToSign = (f: Form): boolean => !signableObligations(f).length && !f.team.length && !signableSupport(f).length;

const list = (parts: string[]): string =>
  parts.length > 1 ? `${parts.slice(0, -1).join(", ")} y ${parts[parts.length - 1]}` : parts[0];

const lacking = (checks: [boolean, string][]): string[] => checks.filter(([missing]) => missing).map(([, what]) => what);

/** Lo que impide firmar, en el orden de la pantalla y con el campo al que lleva cada cosa. */
export function signIssues(f: Form): SignIssue[] {
  const out: SignIssue[] = [];
  if (nothingToSign(f))
    out.push({
      text: f.obligations.length
        ? "No queda nada que firmar: registra el destino de pago de tus pagos o agrega un apoyo completo"
        : "Agrega al menos un pago, un pago al equipo o un apoyo completo",
      target: null,
    });
  // un pago sin destino no bloquea: queda pendiente, como un apoyo sin persona registrada
  for (const o of signableObligations(f)) {
    const lacks = lacking([
      [!o.label.trim(), "el nombre"],
      [!isDay(o.due_day), "el día (1 a 28)"],
      [!isPositive(o.amount), "el monto"],
    ]);
    if (lacks.length) out.push({ text: `«${o.label.trim() || "Pago sin nombre"}»: falta ${list(lacks)}`, target: { type: "obl", id: o.id } });
  }
  for (const t of f.team) {
    const lacks = lacking([
      [!t.beneficiary_id, "el colaborador"],
      [!t.project.trim(), "el proyecto o pagador"],
      [!isPositive(t.amount), "el monto"],
      [!t.destination_id, "su cuenta de destino"],
    ]);
    if (lacks.length) out.push({ text: `Pago al equipo: falta ${list(lacks)}`, target: { type: "team", id: t.id } });
  }
  if (!isPct(f.capPct)) out.push({ text: "Tope de apoyo: escribe un porcentaje de 1 a 100", target: { type: "cap" } });
  if (!isPositive(f.buffer)) out.push({ text: "Reserva: escribe cuánto se queda en tu cuenta", target: { type: "buffer" } });
  const savings = lacking([
    [!f.goalName.trim(), "el nombre de la meta"],
    [!isPositive(f.goalTarget), "cuánto quieres juntar"],
    [!isPct(f.surplusPct), "el porcentaje de lo que sobre"],
  ]);
  if (savings.length) out.push({ text: `Ahorro: falta ${list(savings)}`, target: { type: "savings" } });
  if (!isPositive(f.threshold)) out.push({ text: "Umbral de OK: escribe desde qué monto te pido OK", target: { type: "threshold" } });
  return out;
}
