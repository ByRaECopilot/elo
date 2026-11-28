// Modelo del formulario de "Cuéntame tu plan": texto tecleado (unidades) <-> MandateRules (unidades mínimas).
import type { MandateDraft, MandateRules, MandateView } from "../../api/types";
import { majorToMinor, minorToMajor } from "../../lib/format.ts";
import { matchBeneficiary, matchBiller } from "./matching.ts";
import { isDay, isPct, isPositive, num } from "./numbers.ts";
import { signIssues, signableObligations, signableSupport } from "./signing.ts";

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

export { num, isPositive, isPct, isDay };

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

/** Lo que falta para firmar, con el campo al que lleva cada cosa. */
export const formIssues = signIssues;

/** Reglas a firmar: lo que no está en el formulario (orden, tope por movimiento…) se conserva del plan vigente. */
export function formToRules(f: Form, base: MandateRules | null, draftRules: MandateDraft["rules"] | null): MandateRules {
  const thresholdMinor = majorToMinor(num(f.threshold));
  return {
    base_currency: "USD",
    expected_monthly_income_minor: base?.expected_monthly_income_minor ?? draftRules?.expected_monthly_income_minor ?? 0,
    priority_order: base?.priority_order ?? ["obligations", "team", "support", "buffer", "savings"],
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
    per_move_cap_minor: base?.per_move_cap_minor ?? draftRules?.per_move_cap_minor ?? thresholdMinor,
    cut_schedule: base?.cut_schedule ?? draftRules?.cut_schedule ?? DEFAULT_CUTS,
    approval_window_minutes: base?.approval_window_minutes ?? draftRules?.approval_window_minutes ?? 15,
  };
}
