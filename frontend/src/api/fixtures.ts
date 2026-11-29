// Modo fixture (VITE_USE_FIXTURES=1): imita al backend v2 con los datos de Lucía (spec §2, functional.md §9-§11)
// a tasa USD→ARS 1.750 y USD→PEN 3,75. Misma forma que el contrato: la UI no distingue una de otra.
// Este es el ÚNICO módulo de datos de ejemplo: para retirarlo se borra este archivo y su import en `index.ts`.
//
// Parámetros de URL (solo en fixtures):
//   ?seed=collected  arranca con los dos cobros del guion (1.200 + 800) sin repartir
//   ?seed=cut        ... y con el corte ya hecho (Tomás pendiente de OK)
//   ?seed=approved   ... y Tomás aprobado
//   ?ai=off          POST /mandate/draft responde 503 LLM_UNAVAILABLE (formulario vacío)
//   ?ttl=20          segundos de vigencia del OK (default 900) para mostrar la caducidad
import { ApiError } from "./http";
import { looksLikeAccountNumber } from "../lib/orders";
import type { Api } from "./api";
import type {
  AppState,
  ApprovalDecision,
  Beneficiary,
  CollectionView,
  CutOutcome,
  CutRun,
  DemoPayer,
  Destination,
  ExpenseCategory,
  ExpenseCategoryTotal,
  ExpensesView,
  ExpenseView,
  BagRun,
  BagView,
  FxUsed,
  Intent,
  Mandate,
  MandateDraft,
  MandateRules,
  SavingAdvice,
  MandateView,
  Money,
  MonthInSimple,
  OrderReply,
  MonthLine,
  NextCut,
  PeriodView,
  PlannedMove,
  ShortfallNotice,
  YieldView,
} from "./types";

const params = new URLSearchParams(typeof location === "undefined" ? "" : location.search);
const TTL_S = Number(params.get("ttl")) > 0 ? Number(params.get("ttl")) : 900;
const AI_OFF = params.get("ai") === "off";
const TZ = "America/Lima";
const LIMA_OFFSET_H = 5; // Lima no cambia de hora: UTC-5 todo el año.

/* ---------- utilidades ---------- */

function display(minor: number, currency: string): string {
  const sym = currency === "PEN" ? "S/" : currency === "USDT" || currency === "USDC" ? "USD" : currency;
  const abs = Math.abs(minor);
  const int = Math.floor(abs / 100)
    .toString()
    .replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  const dec = String(abs % 100).padStart(2, "0");
  return `${minor < 0 ? "-" : ""}${sym} ${int},${dec}`;
}
const money = (minor: number, currency: string): Money => ({ amount_minor: minor, currency, display: display(minor, currency) });
const usd = (minor: number) => money(minor, "USD");
/** USDT con 6 decimales de `amount_minor`; `display` en USD con 2 (la persona no ve cripto). */
const usdt = (cents: number): Money => ({ amount_minor: cents * 10000, currency: "USDT", display: display(cents, "USD") });

const iso = (ms: number) => new Date(ms).toISOString();
const THRESHOLD_COOLDOWN_MS = 24 * 3600 * 1000;

function localLabel(ms: number): string {
  const parts = new Intl.DateTimeFormat("es", {
    timeZone: TZ,
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(new Date(ms));
  const get = (t: string) => (parts.find((p) => p.type === t)?.value ?? "").replace(".", "");
  return `${get("weekday")} ${get("day")}-${get("month")} ${get("hour")}:${get("minute")}`;
}
const hhmm = (ms: number) =>
  new Intl.DateTimeFormat("es", { timeZone: TZ, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(ms));

function joinEs(items: string[]): string {
  return items.length <= 1 ? items.join("") : `${items.slice(0, -1).join(", ")} y ${items[items.length - 1]}`;
}

function limaMonth(ms: number): string {
  const d = new Date(ms - LIMA_OFFSET_H * 3600_000);
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
}
function monthName(month: string): string {
  const [y, m] = month.split("-").map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString("es", { month: "long" });
}

const MONTHS_ES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
const DAY_MS = 86_400_000;

/** Día local de Lima como `YYYY-MM-DD` (los cobros esperados y los vencimientos viajan así). */
function limaDay(ms: number): string {
  return new Date(ms - LIMA_OFFSET_H * 3600_000).toISOString().slice(0, 10);
}
/** «el 5» dentro del mes en curso; «el 5 de diciembre» si cae en otro. */
function whenEs(day: string, today: string): string {
  const [, m, d] = day.split("-").map(Number);
  return day.slice(0, 7) === today.slice(0, 7) ? `el ${d}` : `el ${d} de ${MONTHS_ES[m - 1]}`;
}

/** Próximo corte del calendario de Lucía: el 15 y fin de mes, 18:00 hora de Lima. */
function nextScheduledCut(nowMs: number): number {
  const l = new Date(nowMs - LIMA_OFFSET_H * 3600_000);
  const y = l.getUTCFullYear();
  const m = l.getUTCMonth();
  const at = (yy: number, mm: number, dd: number) => Date.UTC(yy, mm, dd, 18 + LIMA_OFFSET_H, 0, 0);
  const lastDay = (yy: number, mm: number) => new Date(Date.UTC(yy, mm + 1, 0)).getUTCDate();
  const candidates = [at(y, m, 15), at(y, m, lastDay(y, m)), at(y, m + 1, 15)];
  return candidates.find((c) => c > nowMs) ?? candidates[2];
}

function delay(ms: number, signal?: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    const t = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => {
      clearTimeout(t);
      reject(new DOMException("Aborted", "AbortError"));
    });
  });
}
/* Bolsa para Elo (fixtures): lo mismo que la demo del servidor, en memoria. Bolsa de ejemplo: USD 100, perfil moderado. */
const BAG_PROFILES: BagView["profiles"] = [
  { key: "conservative", title: "Conservador", min_gain_points: "1", min_gain_other_currency_points: null,
    summary: "Solo entre alcancías en dólares y solo si la mejora es de 1 punto o más. Mueve poco y no cambia de moneda." },
  { key: "moderate", title: "Moderado", min_gain_points: "0.5", min_gain_other_currency_points: null,
    summary: "Solo entre alcancías en dólares; mueve con una mejora de 0,50 puntos o más. No cambia de moneda." },
  { key: "aggressive", title: "Arriesgado", min_gain_points: "0.25", min_gain_other_currency_points: "5",
    summary: "En dólares mueve desde 0,25 puntos. Puede ir a otra moneda solo si la mejora es de 5 puntos o más, y entonces te avisa del riesgo de tipo de cambio." },
];
const BAG_RISK = "Es rendimiento variable de un protocolo externo; puede bajar o perderse.";
const BAG_NIGHT_TEXT =
  "Esta noche moví USD 100,00 de «Viaje a Rosario» (USDC, 2,32 %) a «Fondo flexible» (USDT, 3,33 %): por tu perfil moderado, la mejora de 1,01 puntos lo justificaba. Rendiría ~USD 0,08 más al mes (estimado; la tasa es variable y puede bajar). belo te muestra el costo del cambio antes de confirmar. " + BAG_RISK;
const bagState: { view: BagView } = {
  view: {
    has_plan: true, configured: false, bag: null, mode: "simulated", paused: false, agent_paused: false,
    global_kill_switch: false, location: null, timezone: "America/Lima", next_run: null, profiles: BAG_PROFILES,
    risk_line: BAG_RISK, last: null, runs: [],
  },
};
const bagMoney = (minor: number) => ({ amount_minor: minor, currency: "USD", display: `USD ${(minor / 100).toFixed(2).replace(".", ",")}` });

const latency = () => delay(90 + Math.random() * 120);

/* ---------- datos sembrados ---------- */

const VERIFIED = { status: "verified" as const, status_since: iso(Date.now() - 86400_000), failed_attempts_24h: 0, max_failed_attempts: 3, held_reason: null };
const NOT_REQUIRED = { ...VERIFIED, status: "not_required" as const };

const D = (
  id: string,
  kind: Destination["kind"],
  label: string,
  masked: string,
  provenance: Destination["provenance"],
  beneficiary_id: string | null = null,
  verification: Destination["verification"] = NOT_REQUIRED,
): Destination => ({ id, beneficiary_id, kind, label, masked_address: masked, provenance, replaces_destination_id: null, verification });

const dRent = D("d-rent", "biller", "Alquiler · Lima", "Alquiler ****", "user_registered");
const dPhone = D("d-phone", "biller", "Celular e internet", "Celular ****", "user_registered");
const dGra = D("d-gra", "bank_account", "Graciela · Rosario", "CBU ****1234", "user_registered", "b-gra", VERIFIED);
const dTom = D("d-tom", "bank_account", "Tomás · Rosario", "CBU ****5678", "user_registered", "b-tom", VERIFIED);
const dArjun = D("d-arj", "belo_tag", "Arjun · belo", "usuario ****igns", "user_registered", "b-arj", VERIFIED);
const dGoal = D("d-goal", "own_goal", "Viaje a Rosario", "Meta propia", "system");

const BENEFICIARIES: Beneficiary[] = [
  { id: "b-gra", display_name: "Graciela", relationship: "mamá", telegram_linked: false, destinations: [dGra] },
  { id: "b-tom", display_name: "Tomás", relationship: "hermano", telegram_linked: false, destinations: [dTom] },
  { id: "b-arj", display_name: "Arjun", relationship: "colaborador", telegram_linked: false, destinations: [dArjun] },
];

const TEAM_PROJECT = "Proyecto con agencia";

/** Alcancía simulada de Lucía que Elo propone (la de su meta, como en el backend): estimado = monto × tasa anual / 12. */
const DEMO_VAULT = { name: "Viaje a Rosario", currency: "USDC", rate_text: "2,32 %", rate_pct: "2.32" };
const ADVICE_CAVEAT = "estimado; la tasa es variable y puede bajar";

function savingAdviceFor(debitMinor: number): SavingAdvice | null {
  if (debitMinor <= 0) return null;
  const estimate = Math.floor((debitMinor * 232 * 2 + 120_000) / (2 * 120_000));
  const text =
    `Te propongo poner ${usd(debitMinor).display} en tu alcancía «${DEMO_VAULT.name}» (${DEMO_VAULT.currency}, ${DEMO_VAULT.rate_text} anual): ` +
    `es la de tu meta y está en dólares, como tu ahorro. Rendiría ~${usd(estimate).display} al mes (${ADVICE_CAVEAT}). ` +
    `«Fondo flexible» rinde más (USDT, 3,33 %), pero no es la de tu meta: si prefieres rendimiento, cámbialo tú. Elo propone; no mueve dinero.`;
  return {
    kind: "goal",
    text,
    amount: usd(debitMinor),
    vault: { name: DEMO_VAULT.name, currency: DEMO_VAULT.currency, rate_pct: DEMO_VAULT.rate_pct },
    monthly_estimate: usd(estimate),
    data_source: "simulated",
  };
}

const RULES: MandateRules = {
  base_currency: "USD",
  expected_monthly_income_minor: 200000,
  priority_order: ["obligations", "team", "support", "buffer", "savings"],
  obligations: [
    { key: "rent", label: "Alquiler", destination_id: "d-rent", pay_amount_minor: 180000, pay_currency: "PEN", due_day: 5 },
    {
      key: "phone_internet",
      label: "Celular e internet",
      destination_id: "d-phone",
      pay_amount_minor: 15000,
      pay_currency: "PEN",
      due_day: 10,
    },
  ],
  support: [
    { beneficiary_id: "b-gra", destination_id: "d-gra", purpose: "luz y gas", pay_amount_minor: 9000000, pay_currency: "ARS" },
    {
      beneficiary_id: "b-tom",
      destination_id: "d-tom",
      purpose: "cuota de la facultad",
      pay_amount_minor: 20000000,
      pay_currency: "ARS",
    },
  ],
  team: [{ beneficiary_id: "b-arj", destination_id: "d-arj", project: TEAM_PROJECT, pay_amount_minor: 25000, pay_currency: "USD" }],
  support_cap_income_bps: 1500,
  buffer_target_minor: 30000,
  savings: { goal_name: "Viaje a Rosario", goal_target_minor: 120000, surplus_bps: 3000, target_asset: "USDT" },
  approval_threshold_minor: 10000,
  per_move_cap_minor: 25000,
  cut_schedule: {
    rules: [
      { kind: "monthly_day", day: 15, time: "18:00" },
      { kind: "month_end", time: "18:00" },
    ],
  },
  approval_window_minutes: 15,
};

const GOAL_BASE = 54000;
const YIELD_BPS = 30;
const YIELD_LABEL = "Rendimiento generado este mes · variable, puede bajar · simulado";

const PAYERS: Record<DemoPayer, { label: string; amount: number }> = {
  us_client: { label: "Cliente de EE. UU.", amount: 120000 },
  freelance_project: { label: "Proyecto freelance", amount: 80000 },
  agency_project: { label: "Proyecto con agencia de EE. UU.", amount: 80000 },
};

const fxPen: FxUsed = { rate: "3.75", pair_code: "USD/PEN", source: "simulated_fixed", fetched_at: null };
const fxArs = (): FxUsed => ({ rate: "1750", pair_code: "USDT/ARS", source: "belo_public_api", fetched_at: iso(Date.now()) });

/* ---------- planificador de ejemplo (el real es del backend) ---------- */

type Item = {
  id: string;
  kind: Intent["kind"];
  label: string;
  pay: Money;
  debit: Money;
  fx: FxUsed | null;
  beneficiary: Intent["beneficiary"];
  destination: Destination;
  purpose: string | null;
  needsApproval: boolean;
  blocked: boolean;
  team?: boolean;
  /** Débito que el plan pide para el movimiento antes de recortar (centavos de USD). */
  required: number;
};
type Plan = { items: Item[]; buffer: number; bufferRequired: number; trimmed: boolean };

const OWN = [
  { id: "int-rent", label: "Alquiler", pay: 180000, debit: 48000, dest: dRent },
  { id: "int-phone", label: "Celular e internet", pay: 15000, debit: 4000, dest: dPhone },
];
const SUPPORT = [
  { id: "int-gra", who: "Graciela", ben: "b-gra", purpose: "luz y gas", pay: 9000000, debit: 5143, dest: dGra },
  { id: "int-tom", who: "Tomás", ben: "b-tom", purpose: "cuota de la facultad", pay: 20000000, debit: 11429, dest: dTom },
];

const TEAM_PAY = { id: "int-arj", who: "Arjun", ben: "b-arj", purpose: "proyecto", pay: 25000, debit: 25000, dest: dArjun };

/** `teamDue`: el cobro del proyecto entró en este corte, así que se le paga a Arjun antes del apoyo. */
function planFor(baseMinor: number, monthBase: number, teamDue = false): Plan {
  const items: Item[] = [];
  let remaining = baseMinor;
  for (const o of OWN) {
    const blocked = remaining < o.debit;
    if (!blocked) remaining -= o.debit;
    items.push({
      id: o.id,
      kind: "own_payment",
      label: o.label,
      pay: money(o.pay, "PEN"),
      debit: usd(o.debit),
      fx: fxPen,
      beneficiary: null,
      destination: o.dest,
      purpose: o.label,
      needsApproval: false,
      blocked,
      required: o.debit,
    });
  }
  if (teamDue) {
    const t = TEAM_PAY;
    remaining -= t.debit;
    items.push({
      id: t.id,
      kind: "support_transfer",
      label: `Equipo (${t.purpose})`,
      pay: usd(t.pay),
      debit: usd(t.debit),
      fx: null,
      beneficiary: { id: t.ben, display_name: t.who },
      destination: t.dest,
      purpose: t.purpose,
      needsApproval: t.debit > RULES.approval_threshold_minor,
      blocked: false,
      team: true,
      required: t.debit,
    });
  }
  const cap = Math.floor((monthBase * RULES.support_cap_income_bps) / 10000);
  const wanted = SUPPORT.reduce((s, x) => s + x.debit, 0);
  const available = Math.min(cap, remaining);
  const trimmed = available < wanted;
  for (const s of SUPPORT) {
    const k = trimmed ? available / wanted : 1;
    const debit = Math.floor(s.debit * k);
    const pay = Math.floor(s.pay * k);
    remaining -= debit;
    items.push({
      id: s.id,
      kind: "support_transfer",
      label: `Apoyo a ${s.who}`,
      pay: money(pay, "ARS"),
      debit: usd(debit),
      fx: fxArs(),
      beneficiary: { id: s.ben, display_name: s.who },
      destination: s.dest,
      purpose: s.purpose,
      needsApproval: debit > RULES.approval_threshold_minor,
      blocked: false,
      required: s.debit,
    });
  }
  const buffer = Math.max(0, Math.min(RULES.buffer_target_minor, remaining));
  remaining -= buffer;
  const saved = Math.floor((remaining * RULES.savings.surplus_bps) / 10000);
  items.push({
    id: "int-sav",
    kind: "savings_conversion",
    label: `Ahorro · ${RULES.savings.goal_name}`,
    pay: usdt(saved),
    debit: usd(saved),
    fx: { rate: "1", pair_code: null, source: "simulated_fixed", fetched_at: null },
    beneficiary: null,
    destination: dGoal,
    purpose: RULES.savings.goal_name,
    needsApproval: false,
    blocked: saved <= 0,
    required: saved,
  });
  return { items, buffer, bufferRequired: RULES.buffer_target_minor, trimmed };
}

/* ---------- gastos (compras con la tarjeta) ---------- */

const CATEGORY_LABELS: Record<ExpenseCategory, string> = {
  food: "Comida",
  transport: "Transporte",
  housing: "Hogar",
  services: "Servicios",
  health: "Salud",
  leisure: "Ocio",
  shopping: "Compras",
  education: "Educación",
  other: "Otros",
};
const CATEGORY_KEYS = Object.keys(CATEGORY_LABELS) as ExpenseCategory[];
/** Lo que va mostrando «Simular compra con la tarjeta»; la tercera no se reconoce y Elo pregunta. */
const CARD_PURCHASES: { merchant: string; pen: number; category: ExpenseCategory; doubtful: boolean }[] = [
  { merchant: "Taxi", pen: 2_500, category: "transport", doubtful: false },
  { merchant: "Supermercado", pen: 14_000, category: "food", doubtful: false },
  { merchant: "Inversiones Delta S.A.C.", pen: 6_000, category: "other", doubtful: true },
];
const PEN_PER_USD = 3.75;

function byCategory(list: ExpenseView[]): ExpenseCategoryTotal[] {
  const acc = new Map<ExpenseCategory, { usd: number; pen: number; count: number }>();
  for (const e of list) {
    const a = acc.get(e.category) ?? { usd: 0, pen: 0, count: 0 };
    a.usd += e.usd.amount_minor;
    a.pen += e.amount.amount_minor;
    a.count += 1;
    acc.set(e.category, a);
  }
  return [...acc.entries()]
    .map(([category, a]) => ({
      category,
      label: CATEGORY_LABELS[category],
      count: a.count,
      amount: usd(a.usd),
      original: [money(a.pen, "PEN")],
    }))
    .sort((x, y) => y.amount.amount_minor - x.amount.amount_minor);
}

/* ---------- motor de fixtures ---------- */

type Rec = { intent: Intent; expiresMs?: number };
type Col = CollectionView & { split: boolean };

class Engine {
  version = 1;
  rules: MandateRules = structuredClone(RULES);
  source: Mandate["source"] = "preset";
  /** Cuándo la persona fijó el umbral vigente (el plan de partida no cuenta); el servidor real aplica la misma espera. */
  thresholdSetAt: number | null = null;
  signedAt = iso(Date.now());
  paused = false;
  cols: Col[] = [];
  cuts: (CutRun & { bufferMinor: number })[] = [];
  recs: Rec[] = [];
  demoCutAt: number | null = null;
  lastCutAt: string | null = null;
  seen = new Map<string, string>();
  seq = 0;
  expenses: ExpenseView[] = [];
  cardN = 0;
  /** Día `YYYY-MM-DD` del cobro esperado; null = sin fechas de cobro esperadas (la demo arranca así). */
  expectedOn: string | null = null;

  constructor() {
    const seed = params.get("seed");
    if (seed) this.seed(seed);
  }

  reset() {
    this.cols = [];
    this.cuts = [];
    this.recs = [];
    this.expenses = [];
    this.cardN = 0;
    this.expectedOn = null;
    this.demoCutAt = null;
    this.lastCutAt = null;
    this.seen = new Map();
    this.rules = structuredClone(RULES);
    this.version = 1;
    this.paused = false;
    this.source = "preset";
    this.signedAt = iso(Date.now());
  }

  private seed(kind: string) {
    this.collect("us_client", undefined);
    this.collect("freelance_project", undefined);
    if (kind === "cut" || kind === "approved") this.runCut("demo", Date.now());
    const open = this.recs.find((r) => r.intent.status === "pending_approval")?.intent.approval?.id;
    if (kind === "approved" && open) this.decide(open, "approve", true);
  }

  /* --- cobros --- */

  collect(payer: DemoPayer, amount?: number): Col {
    const now = Date.now();
    const col: Col = {
      movement_id: `mov-${++this.seq}`,
      amount: usd(amount ?? PAYERS[payer].amount),
      payer_label: PAYERS[payer].label,
      occurred_at: iso(now),
      occurred_local: localLabel(now),
      split: false,
    };
    this.cols.push(col);
    return col;
  }

  pending = () => this.cols.filter((c) => !c.split);
  pendingSum = () => this.pending().reduce((s, c) => s + c.amount.amount_minor, 0);

  /* --- gastos --- */

  cardPurchase(): ExpenseView {
    if (this.cols.length === 0)
      throw new ApiError(409, "CARD_DECLINED", "La tarjeta simulada no tiene saldo: simula primero un cobro.");
    const p = CARD_PURCHASES[this.cardN++ % CARD_PURCHASES.length];
    const now = Date.now();
    const e: ExpenseView = {
      id: `exp-${++this.seq}`,
      merchant: p.merchant,
      amount: money(p.pen, "PEN"),
      usd: usd(Math.ceil(p.pen / PEN_PER_USD)),
      fx: { rate: String(PEN_PER_USD), source: "simulated_fixed" },
      occurred_at: iso(now),
      occurred_local: localLabel(now),
      category: p.category,
      category_label: CATEGORY_LABELS[p.category],
      categorized_by: "rules",
      doubtful: p.doubtful,
      note: null,
    };
    this.expenses.unshift(e);
    return e;
  }

  labelExpense(id: string, body: { category?: ExpenseCategory; note?: string | null }): ExpenseView {
    const e = this.expenses.find((x) => x.id === id);
    if (!e) throw new ApiError(404, "NOT_FOUND", "No encontrado.");
    if (body.category !== undefined) {
      if (!CATEGORY_KEYS.includes(body.category)) throw new ApiError(422, "VALIDATION_ERROR", "Esa categoría no existe.");
      e.category = body.category;
      e.category_label = CATEGORY_LABELS[body.category];
      e.categorized_by = "user";
      e.doubtful = false;
    }
    if (body.note !== undefined) e.note = body.note?.trim().slice(0, 60) || null;
    return structuredClone(e);
  }

  expensesView(): ExpensesView {
    return {
      month: limaMonth(Date.now()),
      expenses: structuredClone(this.expenses),
      total: usd(this.spent()),
      by_category: byCategory(this.expenses),
      categories: CATEGORY_KEYS.map((key) => ({ key, label: CATEGORY_LABELS[key] })),
    };
  }

  spent = () => this.expenses.reduce((s, e) => s + e.usd.amount_minor, 0);

  /* --- el corte --- */

  tick() {
    if (this.demoCutAt !== null && Date.now() >= this.demoCutAt) {
      const at = this.demoCutAt;
      this.demoCutAt = null;
      this.runCut("demo", at);
    }
  }

  nextCut(): NextCut {
    const now = Date.now();
    const demo = this.demoCutAt !== null;
    const at = demo ? this.demoCutAt! : nextScheduledCut(now);
    return {
      scheduled_for: iso(at),
      scheduled_local: localLabel(at),
      trigger: demo ? "demo" : "schedule",
      seconds_left: Math.max(0, Math.round((at - now) / 1000)),
    };
  }

  private cutBrief(outcome: CutOutcome, at: number, base: number, text: string, pending: number) {
    return {
      id: `cut-${++this.seq}`,
      scheduled_for: iso(at),
      scheduled_local: localLabel(at),
      trigger: "demo" as const,
      recorded_at: iso(Date.now()),
      outcome,
      base: usd(base),
      plan_id: outcome === "planned" ? `plan-${this.seq}` : null,
      pending_approvals: pending,
      explanation: text,
    };
  }

  runCut(trigger: "demo" | "schedule", at: number): CutRun {
    const when = localLabel(at);
    const pendingCols = this.pending();
    const base = this.pendingSum();
    const common = {
      started_at: iso(at),
      error_code: null,
      collections: pendingCols.map(({ split: _s, ...c }) => c),
      choice: null,
      intents: [] as Intent[],
    };
    const bare = (outcome: CutOutcome, text: string): CutRun & { bufferMinor: number } => ({
      ...this.cutBrief(outcome, at, 0, text, 0),
      trigger,
      ...common,
      collections: [],
      buffer_reserved: usd(0),
      bufferMinor: 0,
    });
    let cut: CutRun & { bufferMinor: number };
    if (this.paused) cut = bare("paused", `Corte del ${when}: tu asistente estaba en pausa. No moví nada; lo cobrado pasa al próximo corte.`);
    else if (base === 0) cut = bare("no_income", `Corte del ${when}: no entraron cobros en este período. No moví nada.`);
    else {
      const monthBase =
        this.cuts.filter((c) => c.outcome === "planned").reduce((s, c) => s + c.base.amount_minor, 0) + base;
      const plan = planFor(base, Math.max(monthBase, this.rules.expected_monthly_income_minor), this.teamDue(pendingCols));
      const cutId = `cut-${++this.seq}`;
      const intents = plan.items.map((it) => this.buildIntent(it, cutId, at));
      this.recs.push(...intents.map((i) => ({ intent: i, expiresMs: i.status === "pending_approval" ? at + TTL_S * 1000 : undefined })));
      const sumDebit = (k: Intent["kind"]) =>
        intents.filter((i) => i.kind === k && !i.team && i.status !== "blocked").reduce((s, i) => s + i.debit.amount_minor, 0);
      const teamSum = intents.filter((i) => i.team && i.status !== "blocked").reduce((s, i) => s + i.debit.amount_minor, 0);
      const pend = intents.filter((i) => i.status === "pending_approval");
      const pendText = pend.map((i) => `${i.pay.display} a ${i.beneficiary?.display_name}`).join(" y ");
      let text =
        `Corte del ${when}: repartí ${usd(base).display} que cobraste en el período. Pagos propios ${usd(sumDebit("own_payment")).display}, ` +
        `${teamSum > 0 ? `tu equipo ${usd(teamSum).display}, ` : ""}apoyo ${usd(sumDebit("support_transfer")).display}, reserva ${usd(plan.buffer).display}, ahorro ${usd(sumDebit("savings_conversion")).display}.`;
      if (pend.length) text += ` Necesita tu OK: ${pendText}.`;
      if (plan.trimmed) text += " No alcanzó para todo el apoyo: envié menos, en la misma proporción para cada uno, para no pasar tu tope de apoyo del mes.";
      cut = {
        ...this.cutBrief("planned", at, base, text, pend.length),
        id: cutId,
        trigger,
        ...common,
        buffer_reserved: usd(plan.buffer),
        bufferMinor: plan.buffer,
        choice: {
          option_key: plan.trimmed ? "support_prorata" : "as_mandated",
          chosen_by: plan.trimmed ? "safe_default" : "single_option",
          reason_code: plan.trimmed ? "SUPPORT_TRIMMED" : "AS_MANDATED",
          trim_reason: plan.trimmed ? "support_cap" : null,
        },
        intents,
      };
      pendingCols.forEach((c) => (c.split = true));
      this.lastCutAt = cut.scheduled_for;
    }
    this.cuts.push(cut);
    return cut;
  }

  private teamDue = (cols: Col[]) => cols.some((c) => (c.payer_label ?? "").toLowerCase().includes(TEAM_PROJECT.toLowerCase()));

  private buildIntent(it: Item, cutId: string, at: number): Intent {
    const state: Intent["status"] = it.blocked ? "blocked" : it.needsApproval ? "pending_approval" : "executed";
    const text = this.phrase(it, state);
    const verdictCode = it.blocked ? "INSUFFICIENT_AFTER_OBLIGATIONS" : it.needsApproval ? "NEEDS_APPROVAL_ABOVE_THRESHOLD" : "WITHIN_MANDATE";
    const base: Intent = {
      id: `${it.id}-${cutId}`,
      cut_run_id: cutId,
      plan_id: `plan-${this.seq}`,
      kind: it.kind,
      team: it.team ?? false,
      status: state,
      obligation_month: it.kind === "own_payment" ? limaMonth(at) : null,
      pay: it.pay,
      debit: it.debit,
      fx: it.fx,
      beneficiary: it.beneficiary,
      destination: it.destination,
      purpose: it.purpose,
      verdict: {
        outcome: it.blocked ? "blocked" : it.needsApproval ? "needs_approval" : "auto",
        primary_code: verdictCode,
        codes: [verdictCode],
        evaluated_at: iso(at),
      },
      approval: it.needsApproval
        ? {
            id: `apr-${cutId}`,
            expires_at: iso(at + TTL_S * 1000),
            expires_local: hhmm(at + TTL_S * 1000),
            seconds_left: TTL_S,
            window_minutes: Math.round(TTL_S / 60),
            decision: null,
            decided_via: null,
          }
        : null,
      execution: null,
      explanation: { text, template_id: this.templateOf(it, state), rewritten_by_llm: false },
      created_at: iso(at),
    };
    return state === "executed" ? this.executed(base) : base;
  }

  private templateOf(it: Item, state: Intent["status"]) {
    if (state === "blocked") return "any.blocked";
    if (state === "pending_approval") return it.team ? "team.pending_approval" : "support.pending_approval";
    if (it.team) return "team.executed";
    return it.kind === "own_payment" ? "own_payment.executed" : it.kind === "support_transfer" ? "support.executed" : "savings.executed";
  }

  private phrase(it: Item, state: Intent["status"]): string {
    const who = it.beneficiary?.display_name ?? "";
    if (state === "blocked") return `No pude enviar ${it.pay.display} (${it.debit.display}): no alcanzó después de tus pagos. No moví nada.`;
    if (it.kind === "own_payment")
      return `Pagué tu ${it.label.toLowerCase()}: ${it.pay.display} (${it.debit.display}) con tu tarjeta virtual. Es tu pago propio y va antes que cualquier apoyo.`;
    if (it.kind === "savings_conversion")
      return `Aparté ${it.debit.display} en tu meta ${RULES.savings.goal_name}: el 30 % de lo que sobró. Quedan en dólares digitales con rendimiento variable: puede bajar y no está garantizado. ${savingAdviceFor(it.debit.amount_minor)?.text ?? ""}`.trim();
    if (it.team && state === "pending_approval")
      return `Preparé ${it.pay.display} para ${who} (${it.purpose}). Supera tu umbral de USD 100,00: necesita tu OK. Queda reservado.`;
    if (it.team)
      return `Pagué ${it.pay.display} a ${who} por el proyecto. Lo pagué por belo, sin pasar por una transferencia bancaria.`;
    if (state === "pending_approval")
      return `Preparé ${it.pay.display} (${it.debit.display}) para ${who} (${it.purpose}). Supera tu umbral de USD 100,00: queda reservado y necesito tu OK.`;
    return `Envié ${it.pay.display} (${it.debit.display}) a ${who} para ${it.purpose}. Está bajo tu umbral de USD 100,00: lo hice sola.`;
  }

  private executed(i: Intent): Intent {
    const token = i.kind === "own_payment" ? "PERt" : i.kind === "support_transfer" && !i.team ? "ARGt" : "USDT";
    return {
      ...i,
      status: "executed",
      execution: {
        outcome: "succeeded",
        provider_ref: `SIM-${i.id.toUpperCase()}`,
        recorded_at: iso(Date.now()),
        rail: { token, network: "arbitrum", simulated: true, quote: i.fx },
      },
    };
  }

  /* --- vistas (caducidad al leer) --- */

  view(r: Rec): Intent {
    const i = structuredClone(r.intent);
    if (i.status === "pending_approval" && r.expiresMs) {
      const left = Math.round((r.expiresMs - Date.now()) / 1000);
      if (left <= 0) {
        i.status = "expired";
        i.approval = { ...i.approval!, decision: "expired", decided_via: "system", seconds_left: 0 };
        i.explanation = {
          text: `No envié ${i.pay.display} a ${i.beneficiary?.display_name}: pasaron ${i.approval.window_minutes} min sin tu OK. La reserva quedó libre.`,
          template_id: "any.expired",
          rewritten_by_llm: false,
        };
      } else i.approval = { ...i.approval!, seconds_left: left };
    }
    return i;
  }
  views = () => this.recs.map((r) => this.view(r));

  /* --- acciones --- */

  decide(approvalId: string, decision: ApprovalDecision, silent = false): Intent {
    const r = this.recs.find((x) => x.intent.approval?.id === approvalId);
    if (!r) throw new ApiError(404, "NOT_FOUND", "No encuentro esa aprobación.");
    const v = this.view(r);
    if (v.status === "expired") {
      r.intent = v;
      throw new ApiError(409, "APPROVAL_EXPIRED", "El OK caducó.");
    }
    if (r.intent.status !== "pending_approval") throw new ApiError(409, "APPROVAL_ALREADY_DECIDED", "Ya respondiste.");
    if (this.paused && decision === "approve" && !silent) throw new ApiError(409, "AGENT_PAUSED", "El asistente está en pausa.");
    const i = r.intent;
    if (decision === "approve") {
      r.intent = this.executed({
        ...i,
        approval: { ...i.approval!, decision: "approved", decided_via: "web", seconds_left: 0 },
        explanation: {
          text: i.order
            ? `Pagué ${i.pay.display} a ${i.beneficiary?.display_name}${i.purpose ? ` para ${i.purpose}` : ""}, como pediste y aprobaste tú.`
            : `Envié ${i.pay.display} (${i.debit.display}) a ${i.beneficiary?.display_name} para ${i.purpose}, con tu OK.`,
          template_id: i.order ? "order.executed" : "support.executed",
          rewritten_by_llm: false,
        },
      });
    } else {
      r.intent = {
        ...i,
        status: "rejected",
        approval: { ...i.approval!, decision: "rejected", decided_via: "web", seconds_left: 0 },
        explanation: {
          text: `No envié ${i.pay.display} a ${i.beneficiary?.display_name}: elegiste «No enviar». La reserva quedó libre.`,
          template_id: "any.rejected",
          rewritten_by_llm: false,
        },
      };
    }
    const cut = this.cuts.find((c) => c.id === i.cut_run_id);
    if (cut) cut.pending_approvals = Math.max(0, cut.pending_approvals - 1);
    return this.view(r);
  }

  /** «Pídele algo a Elo»: lee la orden con reglas simples (el servidor real usa el modelo y el mismo ancla al texto). */
  placeOrder(text: string): OrderReply {
    const t = text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
    const ask = (message: string): OrderReply => ({ kind: "asked", message, register: false, intent: null });
    if (looksLikeAccountNumber(text))
      return {
        kind: "new_account",
        message: "Para pagar a una cuenta nueva, primero regístrala con su palabra secreta. Lo haces en tu plan, en «Cuentas».",
        register: true,
        intent: null,
      };
    const ben = BENEFICIARIES.find((b) => [b.display_name, b.relationship].some((n) => t.includes(n.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase())));
    if (!ben)
      return {
        kind: "new_account",
        message: "Para pagar a una cuenta nueva, primero regístrala con su palabra secreta. Lo haces en tu plan, en «Cuentas».",
        register: true,
        intent: null,
      };
    const amount = /(\d[\d.]*)\s*(mil)?/.exec(t);
    if (!amount) return ask(`No encontré el monto en tu orden. ¿Cuánto le pago a «${ben.destinations[0].label}»? Escríbelo completo.`);
    const units = Number(amount[1].replace(/\./g, "")) * (amount[2] ? 1000 : 1);
    const currency = /dolar|usd/.test(t) ? "USD" : /peso|ars/.test(t) ? "ARS" : /sol|soles|pen/.test(t) ? "PEN" : null;
    if (!currency) return ask("¿En qué moneda: dólares, soles o pesos argentinos? Repite la orden diciéndolo.");
    const pay = units * 100;
    const debit = currency === "USD" ? pay : currency === "ARS" ? Math.ceil(pay / 1750) : Math.ceil(pay / 3.75);
    const at = Date.now();
    const n = ++this.seq;
    const noCap = !this.cuts.some((c) => c.outcome === "planned");   // sin cobro repartido el tope de apoyo del mes vale 0
    const blocked = noCap || debit > 25000;
    const dest = ben.destinations[0];
    const purpose = /para ([a-zñ ]{3,40})$/.exec(t)?.[1]?.trim() ?? null;
    const what = `${money(pay, currency).display}${currency === "USD" ? "" : ` (${usd(debit).display})`} a ${ben.display_name}${purpose ? ` para ${purpose}` : ""}`;
    const intent: Intent = {
      id: `ord-${n}`,
      cut_run_id: `order-${n}`,
      plan_id: `plan-order-${n}`,
      kind: "support_transfer",
      team: false,
      order: true,
      status: blocked ? "blocked" : "pending_approval",
      obligation_month: null,
      pay: money(pay, currency),
      debit: usd(debit),
      fx: null,
      beneficiary: { id: ben.id, display_name: ben.display_name },
      destination: dest,
      purpose,
      verdict: {
        outcome: blocked ? "blocked" : "needs_approval",
        primary_code: blocked ? (noCap ? "OVER_MONTHLY_SUPPORT_CAP" : "OVER_PER_MOVE_CAP") : "NEEDS_APPROVAL_ORDER",
        codes: [blocked ? (noCap ? "OVER_MONTHLY_SUPPORT_CAP" : "OVER_PER_MOVE_CAP") : "NEEDS_APPROVAL_ORDER"],
        evaluated_at: iso(at),
      },
      approval: blocked
        ? null
        : {
            id: `apr-ord-${n}`,
            expires_at: iso(at + TTL_S * 1000),
            expires_local: hhmm(at + TTL_S * 1000),
            seconds_left: TTL_S,
            window_minutes: Math.round(TTL_S / 60),
            decision: null,
            decided_via: null,
          },
      execution: null,
      explanation: {
        text: blocked
          ? `Frené ${what}: ${noCap ? "Tu tope de apoyo del mes es 0: necesitas un cobro primero." : "Supera tu tope por movimiento (USD 250,00)."}`
          : `Armé el pago que pediste: ${what}. Nada sale sin tu OK; si no respondes antes de las ${hhmm(at + TTL_S * 1000)}, no se envía.`,
        template_id: blocked ? "any.blocked" : "order.pending_approval",
        rewritten_by_llm: false,
      },
      created_at: iso(at),
    };
    this.recs.push({ intent, expiresMs: blocked ? undefined : at + TTL_S * 1000 });
    return { kind: blocked ? "blocked" : "approval", message: intent.explanation.text, register: false, intent: this.view({ intent }) };
  }

  /* --- agregados --- */

  private goalAmount(vs: Intent[]) {
    return GOAL_BASE + vs.filter((i) => i.kind === "savings_conversion" && i.status === "executed").reduce((s, i) => s + i.debit.amount_minor, 0);
  }

  private yieldView(vs: Intent[]): YieldView {
    const minor = Math.floor((this.goalAmount(vs) * YIELD_BPS) / 10000);
    return { amount: usdt(minor), month: limaMonth(Date.now()), simulated: true, as_of: iso(Date.now()), label: YIELD_LABEL };
  }

  private sumDebit = (vs: Intent[], pred: (i: Intent) => boolean) => vs.filter(pred).reduce((s, i) => s + i.debit.amount_minor, 0);

  state(): AppState {
    this.tick();
    const vs = this.views();
    const ran = this.cuts.some((c) => c.outcome === "planned");
    const collectedAll = this.cols.reduce((s, c) => s + c.amount.amount_minor, 0);
    const executedDebit = this.sumDebit(vs, (i) => i.status === "executed");
    const reserved = this.sumDebit(vs, (i) => i.status === "pending_approval");
    const spendable = collectedAll - executedDebit;
    const buffer = ran ? this.cuts.filter((c) => c.outcome === "planned").slice(-1)[0].bufferMinor : 0;
    const goalAmount = this.goalAmount(vs);
    const plannedBase = this.cuts.filter((c) => c.outcome === "planned").reduce((s, c) => s + c.base.amount_minor, 0);
    const capBase = plannedBase > 0 ? plannedBase : this.rules.expected_monthly_income_minor;
    const latest = this.cuts[this.cuts.length - 1] ?? null;
    return {
      space_id: "space-fixture",
      provider: "simulated",
      data_source: "simulated",
      proposal_mode: false,
      persona: { display_name: "Lucía Ferreyra", city: "Lima", home_country: "Argentina" },
      simulated: true,
      paused: this.paused,
      global_kill_switch: false,
      timezone: TZ,
      balances: {
        spendable: usd(spendable),
        reserved: usd(reserved),
        buffer: usd(buffer),
        free: ran ? usd(Math.max(0, spendable - reserved - buffer)) : null,
        goal: {
          name: this.rules.savings.goal_name,
          amount: usdt(goalAmount),
          target: usdt(this.rules.savings.goal_target_minor),
          progress_bps: Math.round((goalAmount / this.rules.savings.goal_target_minor) * 10000),
          yield_month: this.yieldView(vs),
        },
      },
      month: {
        month: limaMonth(Date.now()),
        collected: usd(collectedAll),
        support_committed: usd(this.sumDebit(vs, (i) => i.kind === "support_transfer" && !i.team && ["executed", "pending_approval"].includes(i.status))),
        support_cap: usd(Math.floor((capBase * this.rules.support_cap_income_bps) / 10000)),
        saved: usd(this.sumDebit(vs, (i) => i.kind === "savings_conversion" && i.status === "executed")),
      },
      period: { collected: usd(this.pendingSum()), collections_count: this.pending().length, next_cut: this.rules.cut_schedule.rules.length ? this.nextCut() : null },
      pending_approvals: vs.filter((i) => i.status === "pending_approval").length,
      latest_cut: latest ? this.brief(latest) : null,
      quote: {
        pair_code: "USDT/ARS",
        bid: "1750",
        ask: "1762",
        spread: "12",
        fetched_at: iso(Date.now()),
        stale: false,
        source: "belo_public_api",
      },
      sim_rates: [{ pair: "USD/PEN", rate: "3.75" }],
      llm_status: AI_OFF ? "disabled" : "ok",
      mandate_version: this.version,
      telegram: { mode: "off", bot_username: null, owner_linked: false },
      capabilities: ["read_balances", "read_transactions", "read_vaults", "read_vault_yields", "swap", "transfer", "move_between_vaults"],
      capabilities_on_connect: [],
      onboarding: { completed: true, steps_done: 6, steps_total: 6, next_step: null },
    };
  }

  private brief(c: CutRun) {
    const { started_at: _a, error_code: _e, collections: _c, buffer_reserved: _b, choice: _ch, intents: _i, ...brief } = c;
    return { ...brief, pending_approvals: this.views().filter((i) => i.cut_run_id === c.id && i.status === "pending_approval").length };
  }

  cutDetail(id: string): CutRun {
    this.tick();
    const c = this.cuts.find((x) => x.id === id);
    if (!c) throw new ApiError(404, "NOT_FOUND", "No encuentro ese corte.");
    const live = this.views().filter((i) => i.cut_run_id === id);
    return { ...structuredClone(c), pending_approvals: live.filter((i) => i.status === "pending_approval").length, intents: live };
  }

  period(): PeriodView {
    this.tick();
    const vs = this.views();
    const base = this.pendingSum();
    let preview: PeriodView["preview"] = null;
    if (base > 0) {
      const plannedBase = this.cuts.filter((c) => c.outcome === "planned").reduce((s, c) => s + c.base.amount_minor, 0);
      const plan = planFor(base, Math.max(plannedBase + base, this.rules.expected_monthly_income_minor), this.teamDue(this.pending()));
      const moves: PlannedMove[] = plan.items.map((it) => ({
        move_key: it.id,
        kind: it.kind,
        label: it.label,
        pay: it.pay,
        debit: it.debit,
        fx: it.fx,
        beneficiary_id: it.beneficiary?.id ?? null,
        destination_id: it.destination.id,
        purpose: it.purpose,
        team: it.team ?? false,
        required: usd(it.required),
      }));
      preview = {
        option_key: plan.trimmed ? "support_prorata" : "as_mandated",
        moves,
        buffer_reserved: usd(plan.buffer),
        buffer_required: usd(plan.bufferRequired),
        trimmed: plan.trimmed,
      };
    }
    return {
      last_cut_at: this.lastCutAt,
      period_start: this.lastCutAt ?? this.signedAt,
      collections: this.pending().map(({ split: _s, ...c }) => c),
      collected: usd(base),
      next_cut: this.rules.cut_schedule.rules.length ? this.nextCut() : null,
      preview,
      shortfall: this.shortfall(),
      month_progress: {
        month: limaMonth(Date.now()),
        collected_month: usd(this.cols.reduce((s, c) => s + c.amount.amount_minor, 0)),
        expected_month: usd(this.rules.expected_monthly_income_minor),
        obligations_covered: vs.filter((i) => i.kind === "own_payment" && i.status === "executed").length,
        obligations_total: this.rules.obligations.length,
      },
    };
  }

  /** Próximo vencimiento de cada pago propio sin cubrir este mes: `YYYY-MM-DD`, USD (con el redondeo hacia arriba del backend). */
  private duePayments(): { key: string; label: string; due_on: string; minor: number }[] {
    const today = limaDay(Date.now());
    const month = limaMonth(Date.now());
    const paid = new Set(this.views().filter((i) => i.kind === "own_payment" && i.status === "executed").map((i) => i.destination?.id));
    const out: { key: string; label: string; due_on: string; minor: number }[] = [];
    for (const o of this.rules.obligations) {
      let [y, m] = month.split("-").map(Number);
      let due = `${y}-${String(m).padStart(2, "0")}-${String(o.due_day).padStart(2, "0")}`;
      if (due < today || (due.slice(0, 7) === month && paid.has(o.destination_id))) {
        [y, m] = m === 12 ? [y + 1, 1] : [y, m + 1];
        due = `${y}-${String(m).padStart(2, "0")}-${String(o.due_day).padStart(2, "0")}`;
      }
      const minor = o.pay_currency === "PEN" ? Math.ceil(o.pay_amount_minor / PEN_PER_USD) : o.pay_amount_minor;
      out.push({ key: o.key, label: o.label, due_on: due, minor });
    }
    return out.sort((a, b) => a.due_on.localeCompare(b.due_on));
  }

  /** «Simular cobro atrasado»: el cobro esperado llega 3 días después del próximo pago. */
  lateCollection(): { label: string; expected_on: string } {
    const first = this.duePayments()[0];
    if (!first) throw new ApiError(409, "NO_PAYMENT_AHEAD", "No hay un pago próximo al que atrasarle el cobro.");
    this.expectedOn = limaDay(Date.parse(`${first.due_on}T12:00:00Z`) + 3 * DAY_MS + LIMA_OFFSET_H * 3600_000);
    return { label: "Cliente de EE. UU.", expected_on: this.expectedOn };
  }

  /** Mismo cálculo que el backend: lo libre (saldo menos lo reservado y la reserva objetivo) frente a los pagos que vencen antes del cobro. */
  shortfall(): ShortfallNotice[] {
    if (!this.expectedOn) return [];
    const today = limaDay(Date.now());
    if (this.expectedOn < today) return [];
    const b = this.state().balances;
    if (!b.spendable) return [];
    const held = Math.max(0, b.spendable.amount_minor - b.reserved.amount_minor);
    const target = this.rules.buffer_target_minor;
    const free = Math.max(0, held - target);
    const reserve = Math.min(target, held);
    const out: ShortfallNotice[] = [];
    let need = 0;
    let gapBefore = 0;
    for (const p of this.duePayments().filter((x) => x.due_on >= today && x.due_on < this.expectedOn!)) {
      need += p.minor;
      const gap = Math.max(0, need - free);
      if (gap > gapBefore) {
        const missing = gap - gapBefore;
        const own = `tu ${p.label.charAt(0).toLowerCase()}${p.label.slice(1)}`;
        const day = Number(p.due_on.slice(8));
        const due = whenEs(p.due_on, today);
        const got = whenEs(this.expectedOn, today);
        const options: ShortfallNotice["options"] = [];
        if (gap <= reserve)
          options.push({
            key: "use_reserve",
            title: "Usar tu reserva para cubrirlo",
            detail: `Tu reserva tiene ${usd(reserve).display} y alcanza. Elo propondría pagar ${own} con ella y la repondría con tu próximo cobro, según tu plan. Nada se mueve sin tu OK.`,
            draft: null,
          });
        options.push(
          {
            key: "ask_client_advance",
            title: "Pedirle al cliente que adelante el pago",
            detail: `Si el cobro llega antes de ${due}, ${own} queda cubierto. Te dejo el mensaje listo; Elo no lo envía por ti.`,
            draft: `Hola, ¿cómo estás? ¿Podrías adelantar el pago pendiente para que me llegue antes de ${due}? Tengo un pago con esa fecha. ¡Gracias!`,
          },
          {
            key: "move_cut",
            title: "Mover la fecha del corte",
            detail: `Si tu corte cae ${got}, cuando ya entró el cobro, Elo reparte con ese dinero y paga ${own}, aunque unos días después de su fecha. La fecha se cambia en tu plan, con tu firma. Nada se mueve sin tu OK.`,
            draft: null,
          },
        );
        out.push({
          key: `${p.key}:${p.due_on}:${this.expectedOn}`,
          obligation_key: p.key,
          label: p.label,
          due_on: p.due_on,
          collection_on: this.expectedOn,
          collection_label: "Cliente de EE. UU.",
          payment: usd(p.minor),
          shortfall: usd(missing),
          headline: `Ojo: te faltarían ${usd(missing).display} para ${own} del día ${day}`,
          detail: `${own.charAt(0).toUpperCase()}${own.slice(1)} vence ${due} y tu cobro esperado llega ${got}: te faltarían ${usd(missing).display}.`,
          proposal_mode: false,
          options,
        });
      }
      gapBefore = gap;
    }
    return out;
  }

  summary(): MonthInSimple {
    this.tick();
    const vs = this.views();
    const month = limaMonth(Date.now());
    const came = this.cols.reduce((s, c) => s + c.amount.amount_minor, 0);
    const own = this.sumDebit(vs, (i) => i.kind === "own_payment" && i.status === "executed");
    const support = this.sumDebit(vs, (i) => i.kind === "support_transfer" && !i.team && i.status === "executed");
    const team = this.sumDebit(vs, (i) => !!i.team && i.status === "executed");
    const saved = this.sumDebit(vs, (i) => i.kind === "savings_conversion" && i.status === "executed");
    const buffer = this.cuts.filter((c) => c.outcome === "planned").reduce((s, c) => s + c.bufferMinor, 0);
    const pendingOk = this.sumDebit(vs, (i) => ["pending_approval", "queued", "unknown"].includes(i.status));
    const toSplit = this.pendingSum();
    const spent = this.spent();
    const spentCats = byCategory(this.expenses);
    const free = came - own - team - support - saved - buffer - spent - pendingOk - toSplit;
    const freeLabel = free < 0 ? "Usaste de lo que ya tenías" : "Libre";
    const lines: MonthLine[] = [
      { key: "came_in", label: "Entró", sign: "+", amount: usd(came) },
      { key: "own_payments", label: "Tus pagos", sign: "-", amount: usd(own) },
      ...(team > 0 ? [{ key: "team" as const, label: "Tu equipo", sign: "-" as const, amount: usd(team) }] : []),
      { key: "support", label: "Apoyo", sign: "-", amount: usd(support) },
      { key: "saved", label: "Guardado", sign: "-", amount: usd(saved) },
      { key: "buffer", label: "Reserva", sign: "-", amount: usd(buffer) },
    ];
    if (spent > 0) lines.push({ key: "expenses", label: "Gastos", sign: "-", amount: usd(spent) });
    if (pendingOk > 0) lines.push({ key: "pending_ok", label: "Esperan tu OK", sign: "-", amount: usd(pendingOk) });
    if (toSplit > 0) lines.push({ key: "to_split", label: "Falta repartir", sign: "-", amount: usd(toSplit) });
    const doneSupport = vs.filter((i) => i.kind === "support_transfer" && !i.team && i.status === "executed");
    const doneTeam = vs.filter((i) => i.team && i.status === "executed");
    const purposes = doneSupport.map((i) => (i.beneficiary?.display_name === "Graciela" ? "la luz y el gas de Graciela" : "la cuota de la facultad de Tomás"));
    const text =
      `En ${monthName(month)} entraron ${usd(came).display}. Pagaste ${usd(own).display} de lo tuyo, ${team > 0 ? `pagaste ${usd(team).display} a tu equipo, ` : ""}apoyaste con ${usd(support).display}` +
      `${purposes.length ? ` (${purposes.join(" y ")})` : ""}, guardaste ${usd(saved).display} y dejaste ${usd(buffer).display} de reserva.` +
      `${spent > 0 ? ` Pagaste ${usd(spent).display} con belo (${joinEs(spentCats.map((c) => `${c.label} ${c.amount.display}`))}).` : ""}` +
      `${pendingOk > 0 ? ` Esperan tu OK: ${usd(pendingOk).display}.` : ""}${toSplit > 0 ? ` Falta repartir: ${usd(toSplit).display}.` : ""} ${freeLabel}: ${usd(free).display}.`;
    return {
      month,
      came_in: usd(came),
      own_payments: usd(own),
      team: usd(team),
      support: usd(support),
      saved: usd(saved),
      buffer: usd(buffer),
      expenses: usd(spent),
      expenses_by_category: spentCats,
      pending_ok: usd(pendingOk),
      to_split: usd(toSplit),
      free: usd(free),
      free_label: freeLabel,
      proposed: usd(0),
      data_source: "simulated",
      proposal_mode: false,
      lines,
      yield: this.yieldView(vs),
      saving_advice: savingAdviceFor(saved),
      support_by_purpose: doneSupport.map((i) => ({ purpose: i.purpose ?? "", beneficiary: i.beneficiary?.display_name ?? "", pay: i.pay, debit: i.debit })),
      team_payments: doneTeam.map((i) => ({ purpose: i.purpose ?? "", beneficiary: i.beneficiary?.display_name ?? "", pay: i.pay, debit: i.debit })),
      text,
    };
  }

  mandateView(): MandateView {
    return {
      mandate: {
        version: this.version,
        rules: structuredClone(this.rules),
        source: this.source,
        signed_at: this.signedAt,
        rules_plain: [],
      },
      beneficiaries: structuredClone(BENEFICIARIES),
      own_destinations: [dRent, dPhone, dGoal],
      timezone: TZ,
      latest_draft: null,
      threshold_change_available_at: this.thresholdSetAt === null ? null : iso(this.thresholdSetAt + THRESHOLD_COOLDOWN_MS),
    };
  }
}

const engine = new Engine();

export const fixtureApi: Api = {
  mode: "fixtures",
  async bootSession() {
    await latency();
  },
  // Los fixtures no tienen cuentas: siempre es la demo de Lucía.
  sessionKind: () => "demo",
  async enterDemo() {},
  async loginWithFirebase() {},
  async logout() {},
  // La demo de Lucía ya viene con sus cuentas: no se registran otras.
  async ownerInvite() {
    throw new ApiError(409, "TELEGRAM_DISABLED", "Telegram no está activo en la demo sin servidor.");
  },
  async telegramDisconnect() {},
  async beloSummary() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async beloAccount() {
    return { status: "unavailable" as const, email: null, belotag: null };
  },
  async beloConnect() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async beloPaste() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async beloContacts() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async beloContact() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async beloDepositAddresses() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async beloTransaction() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async beloDisconnect() {},
  async beloWriteStatus() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async beloWriteConnect() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async beloWritePaste() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async beloWriteRevoke() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async vaultMoves() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async vaultMoveVaults() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async vaultMovePin() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async vaultMovePropose() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async vaultMoveDecide() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async vaultMoveCode() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async vaultMove() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async createBeneficiary() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async createDestination() {
    throw new ApiError(404, "NOT_FOUND", "No disponible en la demo.");
  },
  async resetSession() {
    await latency();
    engine.reset();
  },
  async getState() {
    await latency();
    return engine.state();
  },
  async getPeriod() {
    await latency();
    return engine.period();
  },
  async getFeed() {
    await latency();
    engine.tick();
    return engine.views().reverse();
  },
  async getCut(id) {
    await latency();
    return engine.cutDetail(id);
  },
  async getMandate() {
    await latency();
    return engine.mandateView();
  },
  async getSummary() {
    await latency();
    return engine.summary();
  },
  async getExpenses() {
    await latency();
    return engine.expensesView();
  },
  async labelExpense(id, body) {
    await latency();
    return engine.labelExpense(id, body);
  },
  async demoCardPurchase() {
    await delay(250 + Math.random() * 150);
    return { expenses: [structuredClone(engine.cardPurchase())] };
  },
  async demoCollection({ payer, amount_minor, client_request_id }) {
    await delay(250 + Math.random() * 150);
    const seenId = engine.seen.get(client_request_id);
    const col = seenId ? (engine.cols.find((c) => c.movement_id === seenId) ?? engine.collect(payer, amount_minor)) : engine.collect(payer, amount_minor);
    engine.seen.set(client_request_id, col.movement_id);
    const { split: _s, ...view } = col;
    return { movement_external_id: `ext-${col.movement_id}`, collection: view, period: engine.period() };
  },
  async demoLateCollection() {
    await delay(250);
    const expected_collection = engine.lateCollection();
    return { expected_collection, period: engine.period() };
  },
  async demoCut(inSeconds = 120) {
    await delay(200);
    if (inSeconds < 10 || inSeconds > 3600)
      throw new ApiError(422, "VALIDATION_ERROR", "Los segundos van de 10 a 3600.", [{ path: "in_seconds", code: "out_of_range" }]);
    const entered = engine.pending().length === 0 ? engine.collect("us_client", undefined) : null;
    engine.demoCutAt = Date.now() + inSeconds * 1000;
    if (!entered) return { next_cut: engine.nextCut() };
    const { split: _s, ...collection } = entered;
    return { next_cut: engine.nextCut(), collection };
  },
  async runCutNow() {
    throw new ApiError(403, "NOT_OWNER", "Repartir ahora es solo para tu cuenta real.");
  },
  async getAssistant() {
    return { active: false, available: false, plan_total: null, accept_text: null };
  },
  async setAssistant() {
    throw new ApiError(409, "ASSISTANT_UNAVAILABLE", "Las transferencias no están habilitadas para tu cuenta.");
  },
  async placeOrder(text) {
    await delay(900);
    return engine.placeOrder(text);
  },
  async decide(approvalId, decision, _acceptance) {
    await delay(700);
    return engine.decide(approvalId, decision);
  },
  async setPaused(paused) {
    await latency();
    engine.paused = paused;
    return engine.state();
  },
  async draftMandate(_text, signal) {
    await delay(1100, signal);
    if (AI_OFF) throw new ApiError(503, "LLM_UNAVAILABLE", "El modelo no está disponible.");
    const r = structuredClone(RULES);
    const draft: MandateDraft = {
      rules: {
        expected_monthly_income_minor: r.expected_monthly_income_minor,
        obligations: r.obligations.map((o) => ({ ...o, destination_id: "" })),
        support: r.support.map((s) => ({ ...s, destination_id: "" })),
        support_cap_income_bps: r.support_cap_income_bps,
        buffer_target_minor: r.buffer_target_minor,
        savings: r.savings,
        approval_threshold_minor: r.approval_threshold_minor,
        cut_schedule: r.cut_schedule,
        approval_window_minutes: r.approval_window_minutes,
      },
      missing: [],
      warnings: ["Dijiste «mi hermano»: tienes a Tomás registrado. ¿Es él?"],
    };
    return draft;
  },
  async getBag() {
    await latency();
    return bagState.view;
  },
  async saveBag(rule) {
    await latency();
    bagState.view = {
      ...bagState.view,
      configured: true,
      bag: { amount: bagMoney(rule.amount_minor), amount_minor: rule.amount_minor, profile: rule.profile, frequency: rule.frequency,
             run_at: rule.run_at, start_vault: rule.start_vault ?? null },
    };
    return bagState.view;
  },
  async removeBag() {
    await latency();
    bagState.view = { ...bagState.view, configured: false, bag: null };
    return bagState.view;
  },
  async setBagPaused(paused) {
    await latency();
    bagState.view = { ...bagState.view, paused };
    return bagState.view;
  },
  async demoBagNight() {
    await latency();
    const first = bagState.view.runs.length === 0;
    const run: BagRun = {
      id: `bag-${bagState.view.runs.length + 1}`, night: "2026-11-28", ran_at: iso(Date.now()), profile: "moderate", simulated: true,
      mode: first ? "executed" : "none", reason: first ? "move" : "best_here",
      text: first ? BAG_NIGHT_TEXT : "Esta noche no moví nada: tu bolsa ya está en «Fondo flexible», la que mejor rinde para tu perfil moderado.",
      amount: first ? bagMoney(10_000) : null,
      from: first ? { name: "Viaje a Rosario", currency: "USDC", rate_pct: "2.32" } : { name: "Fondo flexible", currency: "USDT", rate_pct: "3.33" },
      to: first ? { name: "Fondo flexible", currency: "USDT", rate_pct: "3.33" } : null,
      gain_points: first ? "1.01" : null, extra_monthly: first ? bagMoney(8) : null, fx_risk: false, awaiting_code: false,
      status: null, reported: false,
    };
    const rule = bagState.view.bag ?? { amount: bagMoney(10_000), amount_minor: 10_000, profile: "moderate" as const,
                                         frequency: "daily" as const, run_at: "03:00", start_vault: null };
    bagState.view = { ...bagState.view, configured: true, bag: rule, location: "Fondo flexible", last: run,
                      runs: [run, ...bagState.view.runs] };
    return { run, report: first ? run.text : null, sent_to_telegram: false, bag: bagState.view };
  },
  // Las fixtures son la demo de Lucía: ya tiene plan firmado, así que el onboarding está completo y no se reabre.
  async getOnboarding() {
    const keys = ["belo", "income_goal", "contacts", "payments", "approval_threshold", "sign"] as const;
    return {
      revision: 0, mandate_version: engine.version, completed: true, intro_seen: true, belo_connected: false, belo_state: "unavailable" as const,
      steps_done: 6, steps_total: 6,
      next_step: null, steps: keys.map((key) => ({ key, done: true })),
      draft: { belo_skipped: false, income_goal_minor: null, approval_threshold_minor: null, payments: [], cut_plan: "twice_monthly" },
      rules_preview: null, issues: [], can_sign: false,
    };
  },
  async saveOnboarding() {
    throw new ApiError(409, "ONBOARDING_COMPLETED", "Tu plan ya está firmado. Cámbialo desde Plan.");
  },
  async saveMandate({ base_version, rules }) {
    await delay(600);
    if (base_version !== engine.version) throw new ApiError(409, "MANDATE_VERSION_CONFLICT", "Tu plan cambió mientras lo editabas.");
    const changed = rules.approval_threshold_minor !== engine.rules.approval_threshold_minor;
    const lockedUntil = engine.thresholdSetAt === null ? 0 : engine.thresholdSetAt + THRESHOLD_COOLDOWN_MS;
    if (changed && Date.now() < lockedUntil)
      throw new ApiError(409, "THRESHOLD_COOLDOWN", "Tu tope solo se puede cambiar una vez cada 24 horas.", [
        { path: "approval_threshold_minor", code: "THRESHOLD_COOLDOWN", available_at: iso(lockedUntil) },
      ]);
    if (engine.thresholdSetAt === null || changed) engine.thresholdSetAt = Date.now();
    engine.version += 1;
    engine.rules = structuredClone(rules);
    engine.source = "form";
    engine.signedAt = iso(Date.now());
    return engine.mandateView().mandate as Mandate;
  },
};
