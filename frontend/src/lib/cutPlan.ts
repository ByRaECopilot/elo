// «¿Cuándo reparto?» (paso Tope y firma): la persona elige la frecuencia de los cortes y la hora (la misma para todos).
// Sin React: se prueba con node:test. Forma = `cut_plan` + `cut_time` del borrador del onboarding (contrato OnboardingDraft).
import type { CutPlan, CutRule, CutSchedule } from "../api/types";
import { describeCuts } from "./format.ts";

export const DEFAULT_CUT_PLAN: CutPlan = "twice_monthly";
/** Hora de los cortes mientras la persona no elija otra. */
export const DEFAULT_CUT_TIME = "18:00";
export const DEFAULT_MONTHLY_DAY = 5;

export type CutChoice = "twice_monthly" | "month_end" | "monthly_day";

export const CUT_CHOICES: { key: CutChoice; label: string }[] = [
  { key: "twice_monthly", label: "Dos veces al mes · 15 y fin de mes" },
  { key: "month_end", label: "Una vez al mes · fin de mes" },
  { key: "monthly_day", label: "Una vez al mes · el día…" },
];

/** Las horas que ofrece el selector: 00:00 … 23:00. */
export const CUT_HOURS: string[] = Array.from({ length: 24 }, (_, h) => `${String(h).padStart(2, "0")}:00`);

/** «HH:MM» válido (00:00–23:59), el mismo formato que valida el servidor. */
export const isValidTime = (t: string): boolean => /^([01]\d|2[0-3]):[0-5]\d$/.test(t);

/** La hora a usar: la elegida si es válida; si no, 18:00 (borradores viejos sin hora). */
export const timeOf = (t: string | null | undefined): string => (t != null && isValidTime(t) ? t : DEFAULT_CUT_TIME);

export const cutExplain = (time: string | null | undefined): string =>
  `Cuando llegue ese día, a las ${timeOf(time)}, haré solo los pagos de tu plan si lo cobrado alcanza. ` +
  "Si no alcanza, pago primero lo más importante, recorto el apoyo y te aviso qué faltó. Lo que supere tu tope espera tu OK.";

export const choiceOf = (plan: CutPlan | undefined): CutChoice =>
  plan === undefined ? "twice_monthly" : typeof plan === "string" ? plan : "monthly_day";

export const dayOf = (plan: CutPlan | undefined): number | null => (plan !== undefined && typeof plan === "object" ? plan.monthly_day : null);

/** El plan que corresponde a una opción; para «el día…» conserva el día ya elegido o propone uno. */
export const planOf = (choice: CutChoice, day: number | null): CutPlan =>
  choice === "monthly_day" ? { monthly_day: day ?? DEFAULT_MONTHLY_DAY } : choice;

export const isValidDay = (n: number): boolean => Number.isInteger(n) && n >= 1 && n <= 28;

/** Línea del resumen «Tu plan»: «Cortes: 15 y fin de mes · 18:00». */
export function cutPlanSummary(plan: CutPlan | undefined, time?: string | null): string {
  const t = timeOf(time);
  if (plan === undefined || plan === "twice_monthly") return `Cortes: 15 y fin de mes · ${t}`;
  if (plan === "month_end") return `Cortes: fin de mes · ${t}`;
  return `Cortes: día ${plan.monthly_day} · ${t}`;
}

/* ---------------- Editor del plan firmado: reglas de corte (`cut_schedule`) <-> opción elegida ---------------- */

/** Lo elegido en el editor: una de las tres opciones, o «personalizado» (cortes de un plan viejo/demo, que se conservan tal cual). */
export type CutSelection = {
  choice: CutChoice | "custom";
  /** Día de «el día…»; si no es la opción activa, el último elegido o el de partida. */
  day: number;
  /** Hora «HH:MM» de todos los cortes de las tres opciones; en «personalizado» es la de partida si pasan a otra opción. */
  time: string;
  /** Los cortes originales cuando no encajan en las tres opciones; null si encajan. */
  custom: CutSchedule | null;
};

const isMonthEnd = (r: CutRule, time: string) => r.kind === "month_end" && r.time === time;
const monthlyDay = (r: CutRule, time: string): number | null => (r.kind === "monthly_day" && r.time === time ? r.day : null);

/** La opción que corresponde a unas reglas; lo que no encaja en ninguna queda «personalizado». Sin reglas: dos veces al mes. */
export function selectionOfSchedule(schedule: CutSchedule | null | undefined): CutSelection {
  const base: CutSelection = { choice: "twice_monthly", day: DEFAULT_MONTHLY_DAY, time: DEFAULT_CUT_TIME, custom: null };
  if (!schedule) return base;
  const { rules } = schedule;
  const time = rules.length > 0 && isValidTime(rules[0].time) ? rules[0].time : DEFAULT_CUT_TIME;
  const fit = { ...base, time };
  if (rules.length === 2 && rules.some((r) => monthlyDay(r, time) === 15) && rules.some((r) => isMonthEnd(r, time))) return fit;
  if (rules.length === 1 && isMonthEnd(rules[0], time)) return { ...fit, choice: "month_end" };
  const day = rules.length === 1 ? monthlyDay(rules[0], time) : null;
  if (day !== null && isValidDay(day)) return { ...fit, choice: "monthly_day", day };
  return { ...base, choice: "custom", custom: schedule };
}

/** Las reglas a firmar para lo elegido (la misma hora en todas); «personalizado» devuelve los cortes originales sin tocar. */
export function scheduleOfSelection(sel: CutSelection): CutSchedule {
  if (sel.choice === "custom" && sel.custom) return sel.custom;
  const time = timeOf(sel.time);
  const monthEnd: CutRule = { kind: "month_end", time };
  if (sel.choice === "month_end") return { rules: [monthEnd] };
  if (sel.choice === "monthly_day") return { rules: [{ kind: "monthly_day", day: sel.day, time }] };
  return { rules: [{ kind: "monthly_day", day: 15, time }, monthEnd] };
}

/** Rótulo de la opción «personalizado»: «Personalizado: el 10 y a fin de mes, 18:00». */
export const customLabel = (sel: CutSelection): string => `Personalizado: ${describeCuts(sel.custom?.rules ?? [])}`;
