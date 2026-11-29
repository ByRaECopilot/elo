// Modelo del formulario de "Cuéntame tu plan": texto tecleado (unidades) <-> MandateRules (unidades mínimas).
import type { MandateDraft, MandateRules, MandateView, PaymentRow } from "../../api/types";
import { scheduleOfSelection, selectionOfSchedule, type CutSelection } from "../../lib/cutPlan.ts";
import { majorToMinor, minorToMajor } from "../../lib/format.ts";
import { matchBeneficiary, matchBiller } from "./matching.ts";
import { isDay, isPct, isPositive, isShare, num } from "./numbers.ts";
import { obligationPendingReason, signIssues, signableObligations, signableSupport, supportPendingReason } from "./signing.ts";

type Currency = "PEN" | "ARS" | "USD";

/** Si ni el plan vigente ni el borrador traen cortes: el 15 y fin de mes, 18:00. */
const DEFAULT_CUTS: MandateRules["cut_schedule"] = {
  rules: [
    { kind: "monthly_day", day: 15, time: "18:00" },
    { kind: "month_end", time: "18:00" },
  ],
};

export type OblRow = {
  id: string;
  key: string;
  label: string;
  due_day: string;
  amount: string;
  currency: Currency;
  destination_id: string;
};
export type SupRow = {
  id: string;
  beneficiary_id: string;
  /** Nombre que escribió la persona («mamá»); el borrador no trae ids, así que ayuda a elegir a quién registrado. */
  hint_name?: string;
  purpose: string;
  amount: string;
  currency: Currency;
  destination_id: string;
};
/** Pago a un colaborador: sale cuando entra el cobro cuyo pagador dice `project`. */
export type TeamRow = {
  id: string;
  beneficiary_id: string;
  project: string;
  amount: string;
  currency: Currency;
  destination_id: string;
};
export type Form = {
  obligations: OblRow[];
  team: TeamRow[];
  support: SupRow[];
  capPct: string;
  buffer: string;
  goalName: string;
  goalTarget: string;
  surplusPct: string;
  threshold: string;
  /** Meta de ingresos del mes (USD): lo que la persona espera cobrar. */
  income: string;
  /** «¿Cuándo reparto?»; sin él (formulario vacío) los cortes salen del plan vigente, del borrador o del valor por defecto. */
  cuts?: CutSelection;
};

export const EMPTY_FORM: Form = {
  obligations: [],
  team: [],
  support: [],
  capPct: "",
  buffer: "",
  goalName: "",
  goalTarget: "",
  surplusPct: "",
  threshold: "",
  income: "",
};

export { num, isPositive, isPct, isShare, isDay };

const txt = (minor: number | undefined | null) => (minor == null ? "" : String(minorToMajor(minor)).replace(".", ","));
const pct = (bps: number | undefined) => (bps === undefined ? "" : String(bps / 100).replace(".", ","));
let seq = 0;
export const newId = (p: string) => `${p}-${++seq}`;

/** Convierte lo que devolvió el modelo en el formulario. El borrador nunca trae destinos: se completan desde lo registrado. */
export function draftToForm(draft: MandateDraft, view: MandateView): { form: Form; suggested: Set<string> } {
  const r = draft.rules;
  const known = view.mandate?.rules;
  const suggested = new Set<string>();
  const form: Form = {
    ...EMPTY_FORM,
    obligations: (r.obligations ?? []).map((o) => {
      const id = newId("obl");
      suggested.add(id);
      return {
        id,
        key: o.key || id,
        label: o.label,
        due_day: o.due_day == null ? "" : String(o.due_day),
        amount: txt(o.pay_amount_minor),
        currency: o.pay_currency ?? "PEN",
        destination_id:
          o.destination_id ||
          known?.obligations.find((k) => k.key === o.key)?.destination_id ||
          matchBiller(o.label, view.own_destinations)?.id ||
          "",
      };
    }),
    // el borrador solo habla de pagos y apoyo: el equipo ya firmado se conserva para no perderlo al reescribir el plan
    team: (known?.team ?? []).map((t) => ({
      id: newId("team"),
      beneficiary_id: t.beneficiary_id,
      project: t.project,
      amount: txt(t.pay_amount_minor),
      currency: t.pay_currency,
      destination_id: t.destination_id,
    })),
    support: (r.support ?? []).map((s) => {
      const id = newId("sup");
      suggested.add(id);
      const ben =
        view.beneficiaries.find((b) => b.id === s.beneficiary_id) ?? matchBeneficiary(s.beneficiary_name, view.beneficiaries);
      return {
        id,
        beneficiary_id: ben?.id ?? "",
        hint_name: s.beneficiary_name,
        purpose: s.purpose ?? "",
        amount: txt(s.pay_amount_minor),
        currency: s.pay_currency ?? "ARS",
        destination_id: s.destination_id || ben?.destinations[0]?.id || "",
      };
    }),
    // lo que el texto no menciona se conserva del plan vigente
    capPct: pct(r.support_cap_income_bps) || pct(known?.support_cap_income_bps),
    buffer: txt(r.buffer_target_minor) || txt(known?.buffer_target_minor),
    goalName: r.savings?.goal_name || known?.savings.goal_name || "",
    goalTarget: txt(r.savings?.goal_target_minor) || txt(known?.savings.goal_target_minor),
    surplusPct: pct(r.savings?.surplus_bps) || pct(known?.savings.surplus_bps),
    threshold: txt(r.approval_threshold_minor) || txt(known?.approval_threshold_minor),
    // el modelo no siempre extrae la meta: sin ella el formulario la pide, no se firma con 0
    income: txt(r.expected_monthly_income_minor ?? known?.expected_monthly_income_minor),
    cuts: selectionOfSchedule(known?.cut_schedule ?? r.cut_schedule ?? DEFAULT_CUTS),
  };
  if (r.support_cap_income_bps !== undefined) suggested.add("cap");
  if (r.buffer_target_minor != null) suggested.add("buffer");
  if (r.savings?.goal_name) suggested.add("savings");
  if (r.approval_threshold_minor != null) suggested.add("threshold");
  if (r.expected_monthly_income_minor != null) suggested.add("income");
  return { form, suggested };
}

const MISSING: Record<string, string> = {
  obligations: "pagos propios",
  support: "apoyo",
  support_cap_income_bps: "tope de apoyo",
  buffer_target_minor: "reserva",
  savings: "ahorro",
  approval_threshold_minor: "tope de OK",
};
export const missingLabels = (missing: string[]) => missing.map((m) => MISSING[m]).filter(Boolean);

/** Lo que falta para firmar, con el campo al que lleva cada cosa. */
export const formIssues = signIssues;

/** Reglas a firmar: lo que no está en el formulario (orden, tope por movimiento…) se conserva del plan vigente. */
export function formToRules(f: Form, base: MandateRules | null, draftRules: MandateDraft["rules"] | null): MandateRules {
  const thresholdMinor = majorToMinor(num(f.threshold));
  const incomeMinor = isPositive(f.income)
    ? majorToMinor(num(f.income))
    : (base?.expected_monthly_income_minor ?? draftRules?.expected_monthly_income_minor ?? 0);
  return {
    base_currency: "USD",
    expected_monthly_income_minor: incomeMinor,
    priority_order: base?.priority_order ?? ["obligations", "team", "support", "buffer", "savings"],
    ...(base?.shortfall_mode ? { shortfall_mode: base.shortfall_mode } : {}),
    // un pago propio sin destino de pago no se firma (el backend lo rechazaría): queda pendiente en el formulario
    obligations: signableObligations(f).map((o) => ({
      key: o.key,
      label: o.label.trim(),
      destination_id: o.destination_id,
      pay_amount_minor: majorToMinor(num(o.amount)),
      pay_currency: o.currency,
      due_day: num(o.due_day),
    })),
    team: f.team.map((t) => ({
      beneficiary_id: t.beneficiary_id,
      destination_id: t.destination_id,
      project: t.project.trim(),
      pay_amount_minor: majorToMinor(num(t.amount)),
      pay_currency: t.currency,
    })),
    // un apoyo sin persona registrada, cuenta o monto no se firma: queda pendiente en el formulario
    support: signableSupport(f).map((s) => ({
      beneficiary_id: s.beneficiary_id,
      destination_id: s.destination_id,
      purpose: s.purpose.trim(),
      pay_amount_minor: majorToMinor(num(s.amount)),
      pay_currency: s.currency,
    })),
    support_cap_income_bps: Math.round(num(f.capPct) * 100),
    buffer_target_minor: majorToMinor(num(f.buffer)),
    savings: {
      goal_name: f.goalName.trim(),
      goal_target_minor: majorToMinor(num(f.goalTarget)),
      surplus_bps: Math.round(num(f.surplusPct) * 100),
      target_asset: base?.savings.target_asset ?? "USDT",
    },
    approval_threshold_minor: thresholdMinor,
    // sin plan previo, igualar el tope por envío al umbral haría que todo envío sobre el umbral se bloqueara en vez de pedir el OK
    per_move_cap_minor: base?.per_move_cap_minor ?? draftRules?.per_move_cap_minor ?? Math.max(thresholdMinor, incomeMinor),
    cut_schedule: f.cuts ? scheduleOfSelection(f.cuts) : (base?.cut_schedule ?? draftRules?.cut_schedule ?? DEFAULT_CUTS),
    approval_window_minutes: base?.approval_window_minutes ?? draftRules?.approval_window_minutes ?? 15,
  };
}

/** El formulario con el plan firmado, para editarlo sin empezar de cero. */
export function rulesToForm(r: MandateRules): Form {
  return {
    obligations: r.obligations.map((o) => ({
      id: newId("obl"),
      key: o.key,
      label: o.label,
      due_day: String(o.due_day),
      amount: txt(o.pay_amount_minor),
      currency: o.pay_currency,
      destination_id: o.destination_id,
    })),
    team: (r.team ?? []).map((t) => ({
      id: newId("team"),
      beneficiary_id: t.beneficiary_id,
      project: t.project,
      amount: txt(t.pay_amount_minor),
      currency: t.pay_currency,
      destination_id: t.destination_id,
    })),
    support: r.support.map((s) => ({
      id: newId("sup"),
      beneficiary_id: s.beneficiary_id,
      purpose: s.purpose,
      amount: txt(s.pay_amount_minor),
      currency: s.pay_currency,
      destination_id: s.destination_id,
    })),
    capPct: pct(r.support_cap_income_bps),
    buffer: txt(r.buffer_target_minor),
    goalName: r.savings.goal_name,
    goalTarget: txt(r.savings.goal_target_minor),
    surplusPct: pct(r.savings.surplus_bps),
    threshold: txt(r.approval_threshold_minor),
    income: txt(r.expected_monthly_income_minor),
    cuts: selectionOfSchedule(r.cut_schedule),
  };
}

/* ---------------- «Tus pagos»: las tres listas del plan vistas como una sola, con el mismo formato del asistente ---------------- */

export type PaymentItem = {
  /** La fila como la edita el formulario «Nuevo pago» del asistente (lo incompleto queda en cero o vacío). */
  row: PaymentRow;
  /** Por qué todavía no entra a lo firmado; null si entra. */
  pending: string | null;
  /** Nombre a mostrar si el contacto ya no está registrado. */
  fallbackName: string;
};

const minorOf = (amount: string): number => (isPositive(amount) ? majorToMinor(num(amount)) : 0);

/** Pagos propios, equipo y apoyo en una sola lista. */
export function formPayments(f: Form): PaymentItem[] {
  return [
    ...f.obligations.map((o) => ({
      row: {
        id: o.id,
        kind: "obligation" as const,
        beneficiary_id: null,
        destination_id: o.destination_id,
        amount_minor: minorOf(o.amount),
        currency: o.currency,
        due_day: isDay(o.due_day) ? num(o.due_day) : null,
        label: o.label,
      },
      pending: obligationPendingReason(o),
      fallbackName: o.label || "Pago",
    })),
    ...f.team.map((t) => ({
      row: {
        id: t.id,
        kind: "team" as const,
        beneficiary_id: t.beneficiary_id || null,
        destination_id: t.destination_id,
        amount_minor: minorOf(t.amount),
        currency: t.currency,
        project: t.project,
      },
      pending: null,
      fallbackName: "Colaborador",
    })),
    ...f.support.map((s) => ({
      row: {
        id: s.id,
        kind: "support" as const,
        beneficiary_id: s.beneficiary_id || null,
        destination_id: s.destination_id,
        amount_minor: minorOf(s.amount),
        currency: s.currency,
        purpose: s.purpose,
      },
      pending: supportPendingReason(s),
      fallbackName: s.hint_name || "Apoyo",
    })),
  ];
}

/** Todos los ids de fila del formulario (para que un pago nuevo no repita ninguno). */
export const paymentIds = (f: Form): string[] => [...f.obligations, ...f.team, ...f.support].map((r) => r.id);

export function removePayment(f: Form, id: string): Form {
  return {
    ...f,
    obligations: f.obligations.filter((o) => o.id !== id),
    team: f.team.filter((t) => t.id !== id),
    support: f.support.filter((s) => s.id !== id),
  };
}

const PURPOSE = "apoyo";
let keySeq = 0;
/** Clave de un pago propio que no repite ninguna del formulario. */
function freshKey(f: Form): string {
  const taken = new Set(f.obligations.map((o) => o.key));
  let key = `pay-${++keySeq}`;
  while (taken.has(key)) key = `pay-${++keySeq}`;
  return key;
}

/**
 * Guarda en el formulario la fila que armó «Nuevo pago»/«Editar pago»: según su tipo va a pagos propios, equipo o
 * apoyo. Editar conserva el sitio en la lista y la clave del pago; cambiar el tipo lo pasa a la lista nueva.
 * `contactName` es el nombre del contacto, que rotula un pago sin descripción.
 */
export function upsertPayment(f: Form, row: PaymentRow, contactName: string): Form {
  const amount = txt(row.amount_minor);
  const old = f.obligations.find((o) => o.id === row.id);
  const put = <T extends { id: string }>(list: T[], item: T, keep: boolean): T[] =>
    keep ? list.map((x) => (x.id === item.id ? item : x)) : [...list, item];
  const wasIn = (list: { id: string }[]) => list.some((x) => x.id === row.id);
  const cleared = removePayment(f, row.id);
  if (row.kind === "obligation") {
    const next: OblRow = {
      id: row.id,
      key: old?.key ?? freshKey(f),
      label: row.label?.trim() || contactName,
      due_day: String(row.due_day ?? ""),
      amount,
      currency: row.currency,
      destination_id: row.destination_id,
    };
    return { ...cleared, obligations: put(f.obligations, next, wasIn(f.obligations)) };
  }
  if (row.kind === "team") {
    const next: TeamRow = {
      id: row.id,
      beneficiary_id: row.beneficiary_id ?? "",
      project: row.project ?? "",
      amount,
      currency: row.currency,
      destination_id: row.destination_id,
    };
    return { ...cleared, team: put(f.team, next, wasIn(f.team)) };
  }
  const prior = f.support.find((s) => s.id === row.id);
  const next: SupRow = {
    id: row.id,
    beneficiary_id: row.beneficiary_id ?? "",
    hint_name: prior?.hint_name,
    purpose: row.purpose?.trim() || PURPOSE,
    amount,
    currency: row.currency,
    destination_id: row.destination_id,
  };
  return { ...cleared, support: put(f.support, next, wasIn(f.support)) };
}
