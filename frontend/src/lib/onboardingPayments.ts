// Contactos y filas de pago del asistente: de lo registrado al listado, y del formulario a la fila que se guarda.
// Sin React: se prueba con node:test.
import type { MandateView, OnboardingIssue, PaymentKind, PaymentRow } from "../api/types.ts";
import { majorToMinor } from "./format.ts";
import { isTeamRole } from "./team.ts";
import { isDay, isPositive, num } from "../screens/tell/numbers.ts";

export type ContactKind = "person" | "team" | "biller";

/** Alguien a quien se envía o se paga: una persona, un colaborador o un servicio/proveedor registrado. */
export type Contact = {
  /** `p:<id>` persona o colaborador, `b:<id>` servicio: identifica la opción en los formularios. */
  key: string;
  name: string;
  relationship: string;
  kind: ContactKind;
  beneficiaryId: string | null;
  /** Dónde se le paga (su cuenta vigente); null = falta registrarla. */
  destinationId: string | null;
};

export const hasAccount = (c: Contact): boolean => c.destinationId !== null;

/** Los contactos del espacio: personas y colaboradores (con su primera cuenta vigente) y los servicios de pago propios. */
export function contactsOf(view: Pick<MandateView, "beneficiaries" | "own_destinations"> | null | undefined): Contact[] {
  if (!view) return [];
  const people: Contact[] = view.beneficiaries.map((b) => ({
    key: `p:${b.id}`,
    name: b.display_name,
    relationship: b.relationship,
    kind: isTeamRole(b.relationship) ? "team" : "person",
    beneficiaryId: b.id,
    destinationId: b.destinations[0]?.id ?? null,
  }));
  const billers: Contact[] = view.own_destinations
    .filter((d) => d.kind === "biller")
    .map((d) => ({ key: `b:${d.id}`, name: d.label, relationship: "Pago", kind: "biller", beneficiaryId: null, destinationId: d.id }));
  return [...people, ...billers];
}

/** El contacto al que apunta una fila de pago. */
export const contactOfRow = (contacts: Contact[], row: Pick<PaymentRow, "beneficiary_id" | "destination_id">): Contact | undefined =>
  contacts.find((c) => (row.beneficiary_id ? c.beneficiaryId === row.beneficiary_id : c.kind === "biller" && c.destinationId === row.destination_id));

/** Contactos que ya tienen al menos una fila de pago. */
export const contactsWithPayments = (contacts: Contact[], rows: Pick<PaymentRow, "beneficiary_id" | "destination_id">[]): Set<string> =>
  new Set(rows.map((r) => contactOfRow(contacts, r)?.key).filter((k): k is string => !!k));

/* ---------------- formulario de «Nuevo pago» ---------------- */

export type PaymentValues = Record<string, string>;

/** Qué tipo de contacto admite cada tipo de pago. */
const ALLOWED: Record<PaymentKind, ContactKind> = { support: "person", obligation: "biller", team: "team" };
const ALLOWED_TEXT: Record<PaymentKind, string> = {
  support: "Para un apoyo elige a una persona.",
  obligation: "Para un pago elige un servicio o proveedor.",
  team: "Para el equipo elige a un colaborador.",
};

const isKind = (v: string): v is PaymentKind => v === "support" || v === "obligation" || v === "team";

/** Error del campo «Contacto» según el tipo elegido; null si sirve. */
export function contactError(contacts: Contact[], key: string, kind: string): string | null {
  const c = contacts.find((x) => x.key === key);
  if (!c) return "Elige un contacto.";
  if (isKind(kind) && c.kind !== ALLOWED[kind]) return ALLOWED_TEXT[kind];
  if (!hasAccount(c)) return "Primero agrega su cuenta de destino.";
  return null;
}

/** Los valores del formulario a partir de una fila ya guardada (para editarla). */
export function valuesOfRow(contacts: Contact[], row: PaymentRow): PaymentValues {
  return {
    contact: contactOfRow(contacts, row)?.key ?? "",
    kind: row.kind,
    amount: row.amount_minor > 0 ? String(row.amount_minor / 100).replace(".", ",") : "",
    currency: row.currency,
    due_day: row.due_day == null ? "" : String(row.due_day),
    purpose: (row.kind === "obligation" ? row.label : row.purpose) ?? "",
    project: row.project ?? "",
  };
}

/** La fila que se guarda, o null si el formulario no está completo. El tipo decide qué campos lleva. */
export function rowOfValues(contacts: Contact[], values: PaymentValues, id: string): PaymentRow | null {
  const kind = values.kind;
  const c = contacts.find((x) => x.key === values.contact);
  if (!isKind(kind) || !c || c.destinationId === null || contactError(contacts, c.key, kind) !== null) return null;
  if (!isPositive(values.amount ?? "")) return null;
  if (!["PEN", "ARS", "USD"].includes(values.currency)) return null;
  const free = (values.purpose ?? "").trim();
  const row: PaymentRow = {
    id,
    kind,
    beneficiary_id: kind === "obligation" ? null : c.beneficiaryId,
    destination_id: c.destinationId,
    amount_minor: majorToMinor(num(values.amount)),
    currency: values.currency as PaymentRow["currency"],
  };
  if (kind === "obligation") {
    if (!isDay(values.due_day ?? "")) return null;
    row.due_day = num(values.due_day);
    if (free) row.label = free;
  } else if (kind === "support") {
    if (free) row.purpose = free;
  } else {
    const project = (values.project ?? "").trim();
    if (!project) return null;
    row.project = project;
  }
  return row;
}

/* ---------------- problemas que informa el servidor ---------------- */

const ISSUE_TEXT: Record<string, string> = {
  UNREGISTERED_DESTINATION: "Su cuenta ya no está registrada.",
  UNKNOWN_BENEFICIARY: "Esa persona ya no está registrada.",
  SUPPORT_BENEFICIARY_IS_TEAM: "Un colaborador va como pago al equipo, no como apoyo.",
  TEAM_BENEFICIARY_NOT_COLLABORATOR: "Para el equipo hace falta un colaborador.",
  DESTINATION_BENEFICIARY_MISMATCH: "Esa cuenta no es de esa persona.",
  OBLIGATION_DESTINATION_KIND: "Un pago va a un servicio o proveedor.",
  DUPLICATE_KEY: "Ya hay un pago igual a esta persona por este proyecto.",
};

/** El primer problema de una fila, en humano; null si no tiene. */
export function issueText(issues: OnboardingIssue[], rowId: string): string | null {
  const found = issues.find((i) => i.row_id === rowId);
  return found ? (ISSUE_TEXT[found.code] ?? "Revisa este pago.") : null;
}
