// Cliente real. Contrato: api-contract.md §1-§2.
//  - Base /api/v1, mismo origen (proxy de Vite en dev, Caddy en prod): sin CORS.
//  - Cookie de sesión HttpOnly: el navegador la envía solo; aquí solo guardamos el csrf_token en memoria.
//  - Todo POST (menos POST /session) lleva X-CSRF-Token.
import type {
  AppState,
  AssistantView,
  RunNowResult,
  Beneficiary,
  ApprovalDecision,
  CollectionView,
  CutRun,
  DemoPayer,
  Destination,
  ExpenseCategory,
  ExpensesView,
  ExpenseView,
  Intent,
  Mandate,
  MandateDraft,
  MandateRules,
  MandateView,
  MonthInSimple,
  OrderReply,
  NextCut,
  OnboardingSave,
  OnboardingView,
  PeriodView,
  BagNight,
  BagRule,
  BagView,
  BeloContactRead,
  BeloContactsRead,
  BeloDepositsRead,
  BeloAccount,
  BeloSummary,
  BeloWriteStatus,
  BeloTxRead,
  VaultMove,
  VaultMovesOverview,
  VaultOption,
  SessionInfo,
  SessionKind,
  TelegramInvite,
} from "./types";
import type { Api } from "./api";

const BASE = "/api/v1";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: { path: string; code: string; available_at?: string; expected?: string }[],
  ) {
    super(message);
  }
}

let csrf: string | null = null;
let sessionPromise: Promise<void> | null = null;

// Puente con Firebase (lo registra el módulo de auth): el ID token fresco para reabrir una sesión de cuenta que
// caducó, y el aviso de que ya no hay forma de reabrirla. Así este cliente no depende del SDK.
let tokenProvider: (() => Promise<string | null>) | null = null;
let lostListener: (() => void) | null = null;
export function setAuthBridge(provider: () => Promise<string | null>, onLost: () => void) {
  tokenProvider = provider;
  lostListener = onLost;
}

// Sesión de DEMO perdida (la cookie ya no vale y antes había un espacio): no se siembra otro en silencio, porque
// el visitante perdería lo que ya hizo sin enterarse. Se avisa y se espera a que él decida empezar de nuevo.
let demoLost = false;
const lostSubscribers = new Set<(lost: boolean) => void>();
function setDemoLost(lost: boolean) {
  if (demoLost === lost) return;
  demoLost = lost;
  lostSubscribers.forEach((fn) => fn(lost));
}
/** Suscripción al aviso «se perdió la sesión de la demo». Devuelve la función que cancela. */
export function onDemoSessionLost(fn: (lost: boolean) => void): () => void {
  lostSubscribers.add(fn);
  fn(demoLost);
  return () => {
    lostSubscribers.delete(fn);
  };
}
const DEMO_LOST = "DEMO_SESSION_LOST";
const demoLostError = () =>
  new ApiError(401, DEMO_LOST, "Se perdió la conexión con tu sesión. Empieza de nuevo para seguir con la demo.");

async function parse(res: Response) {
  const text = await res.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = null;
    }
  }
  if (res.ok) return body;
  const err = (body as { error?: { code?: string; message?: string; details?: { path: string; code: string }[] } } | null)
    ?.error;
  throw new ApiError(res.status, err?.code ?? `HTTP_${res.status}`, err?.message ?? "Algo salió mal.", err?.details);
}

/** Rutas que no llevan token CSRF: aún no hay sesión (solo `Origin`) o solo borran la cookie. */
const NO_CSRF = new Set(["/session", "/session/firebase", "/session/logout"]);

type Method = "GET" | "POST" | "PUT" | "DELETE";

async function send(method: Method, path: string, body?: unknown, signal?: AbortSignal) {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET") {
    headers["Content-Type"] = "application/json";
    if (!NO_CSRF.has(path) && csrf) headers["X-CSRF-Token"] = csrf;
  }
  let res: Response;
  try {
    res = await fetch(BASE + path, {
      method,
      headers,
      credentials: "same-origin",
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "NETWORK", "Sin conexión.");
  }
  return parse(res);
}

// La cookie de sesión es HttpOnly: JS no puede saber si existe. Esta marca (por pestaña) dice que ya se abrió
// una sesión; sin ella se va directo a POST /session y se evita un GET que seguro responde 401.
// El valor dice de qué espacio es la sesión ("demo" o "owner"): una sesión de cuenta que caduca se reabre con la
// cuenta, nunca cae en una demo.
const SESSION_MARK = "pib.session";

function sessionMark(): SessionKind | null {
  try {
    const v = sessionStorage.getItem(SESSION_MARK);
    return v === "owner" ? "owner" : v ? "demo" : null;
  } catch {
    return null;
  }
}

function setSessionMark(kind: SessionKind | null) {
  try {
    if (kind) sessionStorage.setItem(SESSION_MARK, kind);
    else sessionStorage.removeItem(SESSION_MARK);
  } catch {
    /* sin sessionStorage: se abre sesión nueva en cada arranque */
  }
}

const hasSessionMark = () => sessionMark() !== null;

async function openSession() {
  const s = (await send("POST", "/session")) as SessionInfo;
  csrf = s.csrf_token;
  setSessionMark("demo");
  setDemoLost(false);
}

async function openAccountSession(idToken: string) {
  const s = (await send("POST", "/session/firebase", { id_token: idToken })) as SessionInfo;
  csrf = s.csrf_token;
  setSessionMark("owner");
  setDemoLost(false);
}

/**
 * Reabre la sesión del mismo tipo que la que caducó. Una cuenta sin forma de reentrar avisa y falla. En la demo,
 * solo se abre una sesión nueva si NO había una antes en este navegador; si la había, se avisa y se detiene.
 */
async function reopenSession() {
  if (sessionMark() === "demo") {
    setDemoLost(true);
    throw demoLostError();
  }
  if (sessionMark() !== "owner") return openSession();
  const token = await tokenProvider?.().catch(() => null);
  if (!token) {
    setSessionMark(null);
    lostListener?.();
    throw new ApiError(401, "NO_SESSION", "Tu sesión caducó.");
  }
  await openAccountSession(token);
}

/** `GET /session` con un reintento si responde 401: cubre un 401 transitorio antes de dar la sesión por perdida. */
async function getSessionWithRetry(): Promise<SessionInfo> {
  try {
    return (await send("GET", "/session")) as SessionInfo;
  } catch (e) {
    if (!(e instanceof ApiError && e.status === 401)) throw e;
    return (await send("GET", "/session")) as SessionInfo;
  }
}

/** Con marca: GET /session (recarga sin perder el token) y, si 401, POST. Sin marca: POST directo. Deduplicado. */
function ensureSession(force = false): Promise<void> {
  if (!force && csrf) return Promise.resolve();
  sessionPromise ??= (async () => {
    if (demoLost) throw demoLostError();
    if (!hasSessionMark()) return openSession();
    try {
      const s = await getSessionWithRetry();
      csrf = s.csrf_token;
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) await reopenSession();
      else throw e;
    }
  })().finally(() => {
    sessionPromise = null;
  });
  return sessionPromise;
}

/**
 * Una petición con reintentos: ante un 401 se repite UNA vez la misma petición (cubre un 401 transitorio); si
 * sigue, la sesión se reabre solo si no había una antes (o es de cuenta). Un 403 de CSRF renueva el token.
 */
async function call<T>(method: Method, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  if (demoLost) throw demoLostError(); // sesión de demo perdida: sin red hasta que el visitante empiece de nuevo
  if (method !== "GET" && path !== "/session") await ensureSession();
  try {
    return (await send(method, path, body, signal)) as T;
  } catch (e) {
    if (!(e instanceof ApiError)) throw e;
    if (e.code === "NO_SESSION") {
      try {
        return (await send(method, path, body, signal)) as T; // mismo pedido, misma sesión: ¿fue transitorio?
      } catch (e2) {
        if (!(e2 instanceof ApiError && e2.code === "NO_SESSION")) throw e2;
      }
      csrf = null;
      await reopenSession();
      return (await send(method, path, body, signal)) as T;
    }
    if (e.code === "CSRF_FAILED") {
      csrf = null;
      await ensureSession(true);
      return (await send(method, path, body, signal)) as T;
    }
    throw e;
  }
}

export const httpApi: Api = {
  mode: "real",
  bootSession: () => ensureSession(),
  sessionKind: sessionMark,
  async enterDemo() {
    csrf = null;
    await openSession();
  },
  async loginWithFirebase(idToken: string) {
    csrf = null;
    await openAccountSession(idToken);
  },
  async logout() {
    csrf = null;
    setSessionMark(null);
    setDemoLost(false);
    await send("POST", "/session/logout").catch(() => {});
  },
  async resetSession() {
    // Contrato §4: el reinicio del núcleo es "borrar la sesión y llamar POST /session".
    csrf = null;
    await openSession();
  },
  getState: () => call<AppState>("GET", "/state"),
  getPeriod: () => call<PeriodView>("GET", "/period"),
  getFeed: async (limit = 50) => (await call<{ intents: Intent[] }>("GET", `/feed?limit=${limit}`)).intents,
  getCut: (id: string) => call<CutRun>("GET", `/cuts/${encodeURIComponent(id)}`),
  getMandate: () => call<MandateView>("GET", "/mandate"),
  getSummary: (month?: string) => call<MonthInSimple>("GET", month ? `/summary?month=${month}` : "/summary"),
  getExpenses: (month?: string) => call<ExpensesView>("GET", month ? `/expenses?month=${month}` : "/expenses"),
  labelExpense: (id: string, body: { category?: ExpenseCategory; note?: string | null }) =>
    call<ExpenseView>("POST", `/expenses/${encodeURIComponent(id)}/label`, body),
  demoCardPurchase: () => call<{ expenses: ExpenseView[] }>("POST", "/demo/card-purchase"),
  demoCollection: (req: { payer: DemoPayer; amount_minor?: number; client_request_id: string }) =>
    call<{ movement_external_id: string; collection: CollectionView; period: PeriodView }>("POST", "/demo/collection", req),
  demoLateCollection: () =>
    call<{ expected_collection: { label: string; expected_on: string }; period: PeriodView }>("POST", "/demo/late-collection"),
  demoCut: (inSeconds?: number) =>
    call<{ next_cut: NextCut; collection?: CollectionView }>("POST", "/demo/cut", inSeconds === undefined ? {} : { in_seconds: inSeconds }),
  runCutNow: (acceptText) => call<RunNowResult>("POST", "/cuts/run-now", acceptText ? { accept_text: acceptText } : {}),
  getAssistant: () => call<AssistantView>("GET", "/assistant"),
  setAssistant: (active, acceptText) => call<AssistantView>("PUT", "/assistant", acceptText ? { active, accept_text: acceptText } : { active }),
  placeOrder: (text: string) => call<OrderReply>("POST", "/orders", { text }),
  decide: (approvalId: string, decision: ApprovalDecision, acceptance?: string) =>
    call<Intent>("POST", `/approvals/${encodeURIComponent(approvalId)}/decision`,
      acceptance === undefined ? { decision } : { decision, acceptance }),
  setPaused: (paused: boolean) => call<AppState>("POST", "/pause", { paused }),
  draftMandate: (text: string, signal?: AbortSignal) => call<MandateDraft>("POST", "/mandate/draft", { text }, signal),
  createBeneficiary: (body) => call<Beneficiary>("POST", "/beneficiaries", body),
  createDestination: (body) =>
    call<{ destination: Destination; instructions: string }>("POST", "/destinations", body),
  ownerInvite: () => call<TelegramInvite>("POST", "/telegram/owner-invite"),
  telegramDisconnect: async () => {
    await call("POST", "/telegram/disconnect", {});
  },
  beloSummary: () => call<BeloSummary>("GET", "/belo/summary"),
  beloAccount: () => call<BeloAccount>("GET", "/belo/account"),
  beloConnect: () => call<{ url: string; mode: "direct" | "paste"; read_only: boolean }>("GET", "/belo/connect"),
  beloPaste: async (url) => {
    await call("POST", "/belo/paste", { url });
  },
  beloContacts: (search) =>
    call<BeloContactsRead>("GET", `/belo/contacts${search?.trim() ? `?search=${encodeURIComponent(search.trim())}` : ""}`),
  beloContact: (id) => call<BeloContactRead>("GET", `/belo/contacts/${encodeURIComponent(id)}`),
  beloDepositAddresses: () => call<BeloDepositsRead>("GET", "/belo/deposit-addresses"),
  beloTransaction: (id) => call<BeloTxRead>("GET", `/belo/transactions/${encodeURIComponent(id)}`),
  beloDisconnect: async () => {
    await call("POST", "/belo/disconnect", {});
  },
  beloWriteStatus: () => call<BeloWriteStatus>("GET", "/belo/write/status"),
  beloWriteConnect: () => call<{ url: string; mode: "paste" | "direct"; scope: string[] }>("GET", "/belo/write/connect"),
  beloWritePaste: (url) => call<{ linked: boolean; scope: string[] }>("POST", "/belo/write/paste", { url }),
  beloWriteRevoke: () =>
    call<{ linked: false; had_token: boolean; also_in_belo: string }>("POST", "/belo/write/revoke", {}),
  getBag: () => call<BagView>("GET", "/bag"),
  saveBag: (rule) => call<BagView>("PUT", "/bag", rule),
  removeBag: () => call<BagView>("DELETE", "/bag"),
  setBagPaused: (paused: boolean) => call<BagView>("POST", "/bag/pause", { paused }),
  demoBagNight: () => call<BagNight>("POST", "/demo/bag-night"),
  getOnboarding: () => call<OnboardingView>("GET", "/onboarding"),
  saveOnboarding: (body: OnboardingSave) => call<OnboardingView>("PUT", "/onboarding", body),
  saveMandate: (body: { base_version: number; rules: MandateRules; acknowledged_warnings: string[] }) =>
    call<Mandate>("POST", "/mandate", body),
  vaultMoves: () => call<VaultMovesOverview>("GET", "/vault-moves"),
  vaultMoveVaults: async () => (await call<{ vaults: VaultOption[] }>("GET", "/vault-moves/vaults")).vaults,
  vaultMovePin: async (vaultRef: string) =>
    (await call<{ vaults: VaultOption[] }>("POST", "/vault-moves/vaults/pin", { vault_ref: vaultRef })).vaults,
  vaultMovePropose: (sourceIntentId: string) => call<VaultMove>("POST", "/vault-moves", { source_intent_id: sourceIntentId }),
  vaultMoveDecide: (id: string, decision: "approve" | "reject", proposalSha256: string) =>
    call<VaultMove>("POST", `/vault-moves/${encodeURIComponent(id)}/decision`, { decision, proposal_sha256: proposalSha256 }),
  vaultMoveCode: (id: string, code: string) => call<VaultMove>("POST", `/vault-moves/${encodeURIComponent(id)}/code`, { code }),
  vaultMove: (id: string) => call<VaultMove>("GET", `/vault-moves/${encodeURIComponent(id)}`),
};
