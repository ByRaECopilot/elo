// Tipos del contrato de la API (snake_case, sin capa de mapeo).
// Si un campo no está aquí, se pide en el contrato primero: nadie inventa un campo.

/* 3.1 Comunes */
export type Money = { amount_minor: number; currency: string; display: string };
export type Quote = {
  pair_code: string;
  bid: string;
  ask: string;
  spread: string | null;
  fetched_at: string;
  stale: boolean;
};
export type PolicyCode = string;

/* 3.2 Mandato */
export type Bucket = "obligations" | "team" | "support" | "buffer" | "savings";
export type CutRule =
  | { kind: "weekly"; weekday: number; time: string }
  | { kind: "monthly_day"; day: number; time: string }
  | { kind: "month_end"; time: string };
export type CutSchedule = { rules: CutRule[] };
export type MandateRules = {
  base_currency: "USD";
  expected_monthly_income_minor: number;
  priority_order: Bucket[];
  obligations: {
    key: string;
    label: string;
    destination_id: string;
    pay_amount_minor: number;
    pay_currency: "PEN" | "ARS" | "USD";
    due_day: number;
  }[];
  support: {
    beneficiary_id: string;
    destination_id: string;
    purpose: string;
    pay_amount_minor: number;
    pay_currency: "ARS" | "PEN" | "USD";
  }[];
  /** Pagos a colaboradores: salen cuando entra el cobro del proyecto (el texto `project` aparece en el pagador). */
  team?: {
    beneficiary_id: string;
    destination_id: string;
    project: string;
    pay_amount_minor: number;
    pay_currency: "USD" | "PEN" | "ARS";
  }[];
  support_cap_income_bps: number;
  buffer_target_minor: number;
  savings: { goal_name: string; goal_target_minor: number; surplus_bps: number; target_asset: "USDT" | "USDC" };
  approval_threshold_minor: number;
  per_move_cap_minor: number;
  cut_schedule: CutSchedule;
  approval_window_minutes: number;
};
export type Mandate = {
  version: number;
  rules: MandateRules;
  source: "preset" | "form";
  signed_at: string;
  rules_plain: string[];
};
/** Lo que el modelo sí pudo leer: cualquier monto, moneda, día o propósito puede faltar, y el nombre de la persona viaja como texto. */
export type DraftRules = Partial<Omit<MandateRules, "obligations" | "support">> & {
  obligations?: (Partial<MandateRules["obligations"][number]> & { label: string })[];
  support?: (Partial<MandateRules["support"][number]> & { beneficiary_name?: string })[];
};
export type MandateDraft = { rules: DraftRules; missing: string[]; warnings: string[] };
export type StoredDraft = { id: string; channel: "telegram"; created_at: string; draft: MandateDraft };
export type MandateView = {
  mandate: Mandate | null;
  beneficiaries: Beneficiary[];
  own_destinations: Destination[];
  timezone: string;
  latest_draft: StoredDraft | null;
};

/* 3.3 Cortes y cobros */
export type NextCut = {
  scheduled_for: string;
  scheduled_local: string;
  trigger: "schedule" | "demo";
  seconds_left: number;
};
export type CollectionView = {
  movement_id: string;
  /** Id del movimiento en belo (solo cobros reales): abre su detalle y estado actual. */
  belo_ref?: string;
  amount: Money;
  payer_label: string | null;
  occurred_at: string;
  occurred_local: string;
};
/** Una salida que Elo propone ante un faltante. Solo texto: ninguna mueve dinero ni se ejecuta sin tu OK. */
export type ShortfallOption = {
  key: "use_reserve" | "ask_client_advance" | "move_cut";
  title: string;
  detail: string;
  /** Mensaje listo para copiar (solo «pedirle al cliente que adelante el pago»); Elo no lo envía. */
  draft: string | null;
};
/** Un pago que vence antes del próximo cobro esperado y que lo libre no alcanza a cubrir. */
export type ShortfallNotice = {
  key: string;
  obligation_key: string;
  label: string;
  /** Fechas `YYYY-MM-DD` del día local de la persona. */
  due_on: string;
  collection_on: string;
  collection_label: string;
  payment: Money;
  shortfall: Money;
  /** «Ojo: te faltarían USD 480,00 para tu alquiler del día 5». */
  headline: string;
  detail: string;
  /** Con datos reales de belo el aviso solo propone. */
  proposal_mode: boolean;
  options: ShortfallOption[];
};
export type PeriodView = {
  last_cut_at: string | null;
  /** Inicio del período: el último corte; sin cortes, el inicio del mes o la firma del plan (lo posterior). */
  period_start: string;
  collections: CollectionView[];
  collected: Money;
  next_cut: NextCut | null;
  preview: { option_key: string; moves: PlannedMove[]; buffer_reserved: Money; trimmed: boolean } | null;
  /** Vacío mientras no haya fechas de cobro esperadas o lo libre alcance: Elo no supone nada. */
  shortfall: ShortfallNotice[];
  month_progress: {
    month: string;
    collected_month: Money;
    expected_month: Money;
    obligations_covered: number;
    obligations_total: number;
  };
};
export type CutOutcome = "planned" | "no_income" | "no_mandate" | "paused" | "error";
export type CutRunBrief = {
  id: string;
  scheduled_for: string;
  scheduled_local: string;
  trigger: "schedule" | "demo";
  recorded_at: string;
  outcome: CutOutcome;
  base: Money;
  plan_id: string | null;
  pending_approvals: number;
  explanation: string;
};
export type CutRun = CutRunBrief & {
  started_at: string;
  error_code: string | null;
  collections: CollectionView[];
  buffer_reserved: Money;
  choice: {
    option_key: string;
    chosen_by: "single_option" | "safe_default";
    reason_code: "AS_MANDATED" | "SUPPORT_TRIMMED";
    trim_reason: "support_cap" | "not_enough" | null;
  } | null;
  intents: Intent[];
};

/* 3.4 Beneficiarios y destinos */
export type DestinationKind = "phone" | "belo_tag" | "bank_account" | "biller" | "own_goal";
export type VerificationStatus = "not_required" | "pending_verification" | "verified" | "held";
export type Destination = {
  id: string;
  beneficiary_id: string | null;
  kind: DestinationKind;
  label: string;
  masked_address: string;
  provenance: "user_registered" | "system";
  replaces_destination_id: string | null;
  verification: {
    status: VerificationStatus;
    status_since: string;
    failed_attempts_24h: number;
    max_failed_attempts: number;
    held_reason: "too_many_attempts" | null;
  };
};
export type Beneficiary = {
  id: string;
  display_name: string;
  relationship: string;
  telegram_linked: boolean;
  destinations: Destination[];
};

/* 3.5 Intenciones */
export type IntentStatus =
  | "queued"
  | "executing"
  | "pending_approval"
  | "executed"
  | "failed"
  | "unknown"
  | "blocked"
  | "rejected"
  | "expired"
  /** Línea de un corte sobre datos reales de belo: Elo propone y todavía no mueve dinero en tu belo. */
  | "proposed";
export type IntentKind = "own_payment" | "support_transfer" | "savings_conversion";
export type FxUsed = {
  rate: string;
  pair_code: string | null;
  source: "belo_public_api" | "belo_public_api_fallback" | "static_fallback" | "simulated_fixed";
  fetched_at: string | null;
};
export type PlannedMove = {
  move_key: string;
  kind: IntentKind;
  label: string;
  pay: Money;
  debit: Money;
  fx: FxUsed | null;
  beneficiary_id: string | null;
  destination_id: string | null;
  purpose: string | null;
  /** Pago a un colaborador (propósito «proyecto»). */
  team?: boolean;
};
export type Rail = {
  token: "ARGt" | "PERt" | "USDT" | "USDC";
  network: "arbitrum";
  simulated: boolean;
  quote: FxUsed | null;
};
export type Intent = {
  id: string;
  cut_run_id: string;
  plan_id: string;
  kind: IntentKind;
  /** Pago a un colaborador: es de tipo apoyo, pero se muestra como «Tu equipo». */
  team?: boolean;
  status: IntentStatus;
  obligation_month: string | null;
  pay: Money;
  debit: Money;
  fx: FxUsed | null;
  beneficiary: { id: string; display_name: string } | null;
  destination: Destination | null;
  purpose: string | null;
  verdict: {
    outcome: "auto" | "needs_approval" | "blocked";
    primary_code: PolicyCode;
    codes: PolicyCode[];
    evaluated_at: string;
  } | null;
  approval: {
    id: string;
    expires_at: string;
    expires_local: string;
    seconds_left: number;
    window_minutes: number;
    decision: "approved" | "rejected" | "expired" | null;
    decided_via: "web" | "telegram" | "system" | null;
  } | null;
  execution: {
    outcome: "succeeded" | "failed" | "unknown";
    provider_ref: string | null;
    recorded_at: string;
    rail: Rail | null;
  } | null;
  explanation: { text: string; template_id: string; rewritten_by_llm: boolean };
  created_at: string;
};

/* 3.6 Estado */
export type RealYieldVault = {
  name: string;
  currency: string | null;
  rate: string | null;
  balance: string | null;
  earned_today: string | null;
  earned_month: string | null;
  earned_total: string | null;
};
/** Rendimiento real de las alcancías de belo (solo lectura). Los montos son strings decimales. */
export type RealYield = {
  status: "ok" | "no_vaults" | "missing_permission" | "unavailable";
  vaults: RealYieldVault[];
  total_month: string;
  currency: string;
  partial: boolean;
};
export type YieldView = {
  amount: Money;
  month: string;
  simulated: boolean;
  as_of: string;
  label: string;
  data_source?: DataSource;
  real?: RealYield;
};
/** De dónde salen los datos de la cuenta: el simulador, o belo real (cuenta propia vinculada, solo lectura). */
export type DataSource = "simulated" | "belo_real";
export type AppState = {
  space_id: string;
  provider: "simulated" | "mcp";
  data_source: DataSource;
  /** Con datos reales el corte solo propone: Elo no ejecuta nada. */
  proposal_mode: boolean;
  persona: { display_name: string; city: string; home_country: string };
  simulated: boolean;
  paused: boolean;
  global_kill_switch: boolean;
  timezone: string;
  balances: {
    spendable: Money | null;
    reserved: Money;
    buffer: Money;
    free: Money | null;
    goal: { name: string; amount: Money; target: Money; progress_bps: number; yield_month: YieldView | null };
  };
  month: { month: string; collected: Money; support_committed: Money; support_cap: Money; saved: Money };
  period: { collected: Money; collections_count: number; next_cut: NextCut | null };
  pending_approvals: number;
  latest_cut: CutRunBrief | null;
  quote: (Quote & { source: "belo_public_api" | "belo_public_api_fallback" }) | null;
  sim_rates: { pair: string; rate: string }[];
  llm_status: "ok" | "degraded" | "disabled";
  mandate_version: number | null;
  telegram: { mode: "off" | "polling" | "webhook"; bot_username: string | null; owner_linked: boolean };
};

/* 3.7 Tu mes, en simple */
export type MonthLineKey = "came_in" | "own_payments" | "team" | "support" | "saved" | "buffer" | "expenses" | "pending_ok" | "to_split";
export type MonthLine = { key: MonthLineKey; label: string; amount: Money; sign: "+" | "-" };
export type MonthInSimple = {
  month: string;
  came_in: Money;
  own_payments: Money;
  /** Lo pagado a tu equipo (colaboradores); la línea «Tu equipo» solo aparece si es mayor que cero. */
  team?: Money;
  support: Money;
  saved: Money;
  buffer: Money;
  /** Lo pagado con belo en el mes, ya categorizado; se resta de `free`. Un gasto no mueve dinero. */
  expenses: Money;
  expenses_by_category: ExpenseCategoryTotal[];
  pending_ok: Money;
  to_split: Money;
  free: Money;
  free_label: string;
  /** Lo que Elo propone y todavía no se mueve (solo con datos reales de belo). */
  proposed: Money;
  data_source: DataSource;
  proposal_mode: boolean;
  lines: MonthLine[];
  yield: YieldView | null;
  support_by_purpose: { purpose: string; beneficiary: string; pay: Money; debit: Money }[];
  team_payments?: { purpose: string; beneficiary: string; pay: Money; debit: Money }[];
  text: string;
};

/* 3.8 Gastos: lo que se paga con belo; Elo lo categoriza y la persona corrige o agrega un detalle */
export type ExpenseCategory =
  | "food"
  | "transport"
  | "housing"
  | "services"
  | "health"
  | "leisure"
  | "shopping"
  | "education"
  | "other";
export type ExpenseCategoryTotal = {
  category: ExpenseCategory;
  label: string;
  count: number;
  /** En USD. */
  amount: Money;
  /** Lo mismo en la moneda en que se pagó (una entrada por moneda). */
  original: Money[];
};
export type ExpenseView = {
  id: string;
  merchant: string;
  amount: Money;
  usd: Money;
  fx: { rate: string; source: string } | null;
  occurred_at: string;
  occurred_local: string;
  category: ExpenseCategory;
  category_label: string;
  categorized_by: "rules" | "llm" | "user";
  /** Elo no pudo decidir la categoría: la persona la elige. */
  doubtful: boolean;
  note: string | null;
};
export type ExpensesView = {
  month: string;
  expenses: ExpenseView[];
  total: Money;
  by_category: ExpenseCategoryTotal[];
  categories: { key: ExpenseCategory; label: string }[];
};

/* §2 y §4: sesión y cuerpos de petición */
export type TelegramInvite = { url: string; expires_at: string; expires_local: string };
/* belo (MCP, solo lectura). Los montos son strings decimales: nunca se convierten a número para calcular. */
export type BeloBalance = { currency: string; available: string };
export type BeloTx = {
  id: string;
  date: string | null;
  type: string | null;
  amount: string | null;
  currency: string | null;
  description: string | null;
};
export type BeloVault = { name: string; balance: string | null; currency: string | null; rate: string | null };
export type BeloSummary =
  | { connected: false; reauth: boolean }
  | {
      connected: true;
      read_only: true;
      partial: boolean;
      balances: BeloBalance[];
      transactions: BeloTx[];
      vaults: BeloVault[];
    };

/** Lecturas ampliadas de belo: un estado que la pantalla entiende sin excepciones. */
export type BeloReadStatus = "ok" | "not_connected" | "reauth" | "missing_permission" | "unavailable";
export type BeloContactAccount = { kind: DestinationKind; type_label: string; masked: string | null; address?: string };
export type BeloContact = { id: string; name: string; accounts: BeloContactAccount[] };
export type BeloContactsRead = { status: BeloReadStatus; contacts?: BeloContact[] };
export type BeloContactRead = { status: BeloReadStatus; contact?: BeloContact };
export type DepositAddress = { currency: string; network: string; address: string; memo: string | null };
export type BeloDepositsRead = { status: BeloReadStatus; addresses?: DepositAddress[] };
export type BeloTxDetail = {
  id: string | null;
  date: string | null;
  type: string | null;
  amount: string | null;
  currency: string | null;
  description: string | null;
  counterparty: string | null;
  status: "pending" | "success" | "failed" | "unknown";
  status_label: string;
};
export type BeloTxRead = { status: BeloReadStatus; transaction?: BeloTxDetail };

export type SessionKind = "demo" | "owner";
export type SessionInfo = { space_id: string; csrf_token: string; kind: SessionKind };
export type DemoPayer = "us_client" | "freelance_project" | "agency_project";
export type ApprovalDecision = "approve" | "reject";

/* Mover el ahorro a una alcancía real de belo (ADR-0002). Los montos van en centavos enteros de la moneda de la alcancía. */
export type VaultMoveStatus =
  | "proposed"
  | "expired"
  | "rejected"
  | "approved"
  | "blocked"
  | "submitting"
  | "awaiting_code"
  | "settling"
  | "succeeded"
  | "reconciled"
  | "mismatch"
  | "failed"
  | "unknown";
export type VaultOption = { vault_ref: string; label: string; currency: string; balance_minor: number | null; pinned: boolean };
export type VaultMove = {
  id: string;
  status: VaultMoveStatus;
  source_intent_id: string;
  amount_minor: number;
  source_amount_minor: number;
  currency: string;
  vault_label: string;
  first_time: boolean;
  proposal_sha256: string;
  expires_at: string;
  second_factor: "code_in_elo" | "approve_in_belo" | "none" | "unknown" | null;
  code_window_ends_at: string | null;
  code_attempts_left: number;
  reason_code: string | null;
  codes: string[];
};
export type VaultSource = {
  intent_id: string;
  source_amount_minor: number;
  amount_minor: number;
  currency: string;
  first_time: boolean;
  move_id: string | null;
};
export type VaultMovesOverview = {
  link_present: boolean;
  vaults: VaultOption[];
  sources: VaultSource[];
  moves: VaultMove[];
  paused: boolean;
  per_move_cap_minor: number;
  first_time_cap_minor: number;
};

