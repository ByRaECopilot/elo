// Modelo del formulario de "Cuéntame tu plan": texto tecleado (unidades) <-> MandateRules (unidades mínimas).
import type { MandateDraft, MandateRules, MandateView } from "../../api/types";
import { majorToMinor, minorToMajor } from "../../lib/format";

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
};

export const num = (s: string): number => Number(s.trim().replace(",", "."));
export const isPositive = (s: string) => s.trim() !== "" && Number.isFinite(num(s)) && num(s) > 0;
export const isPct = (s: string) => isPositive(s) && num(s) <= 100;
export const isDay = (s: string) => Number.isInteger(num(s)) && num(s) >= 1 && num(s) <= 28 && s.trim() !== "";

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
        destination_id: o.destination_id || known?.obligations.find((k) => k.key === o.key)?.destination_id || "",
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
      const ben = view.beneficiaries.find((b) => b.id === s.beneficiary_id);
      return {
        id,
        beneficiary_id: s.beneficiary_id ?? "",
        hint_name: s.beneficiary_name,
        purpose: s.purpose ?? "",
        amount: txt(s.pay_amount_minor),
        currency: s.pay_currency ?? "ARS",
        destination_id: s.destination_id || ben?.destinations[0]?.id || "",
      };
    }),
    capPct: pct(r.support_cap_income_bps),
    buffer: txt(r.buffer_target_minor),
    goalName: r.savings?.goal_name ?? "",
    goalTarget: txt(r.savings?.goal_target_minor),
    surplusPct: pct(r.savings?.surplus_bps),
    threshold: txt(r.approval_threshold_minor),
  };
  if (form.capPct) suggested.add("cap");
  if (form.buffer) suggested.add("buffer");
  if (form.goalName) suggested.add("savings");
  if (form.threshold.trim() !== "") suggested.add("threshold");
  return { form, suggested };
}

const MISSING: Record<string, string> = {
  obligations: "pagos propios",
  support: "apoyo",
  support_cap_income_bps: "tope de apoyo",
  buffer_target_minor: "reserva",
  savings: "ahorro",
  approval_threshold_minor: "umbral de OK",
};
export const missingLabels = (missing: string[]) => missing.map((m) => MISSING[m]).filter(Boolean);

/** ¿Está completo y es coherente para firmar? */
export function formIssues(f: Form): string[] {
  const out: string[] = [];
  if (!f.obligations.length && !f.support.length && !f.team.length) out.push("pagos o apoyo");
  if (f.obligations.some((o) => !o.label.trim() || !isDay(o.due_day) || !isPositive(o.amount) || !o.destination_id)) out.push("pagos");
  if (f.team.some((t) => !t.beneficiary_id || !t.project.trim() || !isPositive(t.amount) || !t.destination_id)) out.push("equipo");
  if (f.support.some((s) => !s.beneficiary_id || !s.purpose.trim() || !isPositive(s.amount) || !s.destination_id)) out.push("apoyo");
  if (!isPct(f.capPct)) out.push("tope de apoyo");
  if (!isPositive(f.buffer)) out.push("reserva");
  if (!f.goalName.trim() || !isPositive(f.goalTarget) || !isPct(f.surplusPct)) out.push("ahorro");
  if (!isPositive(f.threshold)) out.push("umbral de OK");
  return out;
}

/** Reglas a firmar: lo que no está en el formulario (orden, tope por movimiento…) se conserva del plan vigente. */
export function formToRules(f: Form, base: MandateRules | null, draftRules: MandateDraft["rules"] | null): MandateRules {
  const thresholdMinor = majorToMinor(num(f.threshold));
  return {
    base_currency: "USD",
    expected_monthly_income_minor: base?.expected_monthly_income_minor ?? draftRules?.expected_monthly_income_minor ?? 0,
    priority_order: base?.priority_order ?? ["obligations", "team", "support", "buffer", "savings"],
    obligations: f.obligations.map((o) => ({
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
    support: f.support.map((s) => ({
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
    per_move_cap_minor: base?.per_move_cap_minor ?? draftRules?.per_move_cap_minor ?? thresholdMinor,
    cut_schedule: base?.cut_schedule ?? draftRules?.cut_schedule ?? DEFAULT_CUTS,
    approval_window_minutes: base?.approval_window_minutes ?? draftRules?.approval_window_minutes ?? 15,
  };
}
