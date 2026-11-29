import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, ApiError } from "../api";
import { onDemoSessionLost } from "../api/http";
import type { Api } from "../api/api";
import type {
  AppState,
  BagView,
  CollectionView,
  CutRun,
  DemoPayer,
  ExpenseCategory,
  ExpensesView,
  Intent,
  MandateView,
  MonthInSimple,
  OrderReply,
  PeriodView,
} from "../api/types";
import { useToast } from "../components/Toast";
import { useReducedMotion } from "../lib/useReducedMotion";
import { refreshPlanWith } from "../lib/planRefresh";
import { revealTiming } from "../lib/revealTiming";
import { useRouter } from "../router";

export type DecisionUi = { kind: "working" | "paused" | "unknown" };
/** La reserva no es un movimiento: es una fila sintética del reparto (viene del encabezado del corte). */
export const BUFFER_KEY = "buffer";

/** Mientras falten ≤ 5 min para el corte (o ya pasó la hora), se consulta cada 3 s (api-contract §4). */
const NEAR_CUT_S = 300;
const POLL_MS = 3000;
/** Con un «Simular corte» en curso se consulta cada segundo (hasta 30 s después de la hora): el corte se ve al instante. */
const FAST_POLL_MS = 1000;
const FAST_POLL_GRACE_MS = 30_000;

type Phase = "booting" | "ready" | "error";

type Store = {
  phase: Phase;
  reload: () => Promise<void>;
  app: AppState | null;
  period: PeriodView | null;
  month: MonthInSimple | null;
  /** Lo pagado con belo este mes, con su categoría (null si no se pudo leer). */
  expenses: ExpensesView | null;
  mandate: MandateView | null;
  /** «Bolsa para Elo»: lo fijado y lo que hizo cada noche (null si no se pudo leer o la cuenta no la ofrece). */
  bag: BagView | null;
  bagNighting: boolean;
  /** Demo: corre la noche de Elo en el acto. */
  bagNight: () => Promise<void>;
  /** Fija la bolsa (firma una versión del plan). Devuelve si quedó guardada. */
  saveBag: (rule: Parameters<Api["saveBag"]>[0]) => Promise<boolean>;
  removeBag: () => Promise<boolean>;
  setBagPaused: (paused: boolean) => Promise<void>;
  refreshBag: () => Promise<void>;
  /** Cronológico (el feed del servidor viene del más nuevo al más viejo). */
  intents: Intent[];
  /** Último corte con detalle (cobros base, reserva e intenciones en orden de ejecución). */
  cut: CutRun | null;
  cutFresh: boolean;
  /** Marca de reloj (ms) en que vence el próximo corte, calculada al leerlo del servidor. */
  cutDeadlineMs: number | null;
  hidden: ReadonlySet<string>;
  processing: ReadonlySet<string>;
  revealing: boolean;
  /** Ya hubo un corte con reparto: otro reinicio pide confirmar. */
  hasRun: boolean;
  online: boolean;
  /** La sesión de la demo se perdió: no se abre otra en silencio, se avisa y se espera «Empezar de nuevo». */
  sessionLost: boolean;
  decisions: Readonly<Record<string, DecisionUi>>;
  offsetOf: (approvalId: string) => number;
  collecting: DemoPayer | null;
  schedulingCut: boolean;
  cardPurchasing: boolean;
  lateCollecting: boolean;
  /** «Pídele algo a Elo»: el texto de la caja vive aquí para que la guía de la demo pueda precargarlo. */
  orderDraft: string;
  setOrderDraft: (text: string) => void;
  ordering: boolean;
  /** La última respuesta de Elo a una orden (null si no hay o ya se descartó). */
  orderReply: OrderReply | null;
  placeOrder: (text: string) => Promise<void>;
  dismissOrder: () => void;
  collect: (payer: DemoPayer) => Promise<void>;
  cardPurchase: () => Promise<void>;
  /** Demo: el cobro esperado pasa a llegar unos días después del próximo pago, y Elo avisa del faltante. */
  lateCollection: () => Promise<void>;
  /** Corrige la categoría o el detalle de un gasto. Devuelve si quedó guardado. */
  labelExpense: (id: string, body: { category?: ExpenseCategory; note?: string | null }) => Promise<boolean>;
  scheduleCut: (seconds: number) => Promise<void>;
  restart: () => Promise<void>;
  decide: (i: Intent, d: "approve" | "reject", acceptance?: string) => Promise<void>;
  setPaused: (paused: boolean) => Promise<void>;
  refreshAll: () => Promise<void>;
  refreshMandate: () => Promise<void>;
  /** Tras firmar o cambiar el plan: todo lo que el Panel pinta depende de él (cortes, meta del mes, avance), no solo el plan. */
  refreshPlan: () => Promise<void>;
  refreshState: () => Promise<void>;
  refreshFeed: () => Promise<void>;
  refreshPeriod: () => Promise<void>;
  refreshMonth: () => Promise<void>;
  refreshExpenses: () => Promise<void>;
};

const Ctx = createContext<Store | null>(null);
export const useStore = () => {
  const s = useContext(Ctx);
  if (!s) throw new Error("useStore fuera de AppStoreProvider");
  return s;
};

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));
const chronological = (feed: Intent[]) => [...feed].reverse();
const deadlineOf = (secondsLeft: number | undefined) => (secondsLeft === undefined ? null : Date.now() + secondsLeft * 1000);

export function AppStoreProvider({ children }: { children: ReactNode }) {
  const toast = useToast();
  const reduced = useReducedMotion();
  const reducedRef = useRef(reduced);
  reducedRef.current = reduced;
  const { path, go } = useRouter();
  const pathRef = useRef(path);
  pathRef.current = path;

  const [phase, setPhase] = useState<Phase>("booting");
  const [app, setApp] = useState<AppState | null>(null);
  const [period, setPeriod] = useState<PeriodView | null>(null);
  const [month, setMonth] = useState<MonthInSimple | null>(null);
  const [expenses, setExpenses] = useState<ExpensesView | null>(null);
  const [mandate, setMandate] = useState<MandateView | null>(null);
  const [bag, setBag] = useState<BagView | null>(null);
  const [bagNighting, setBagNighting] = useState(false);
  const [intents, setIntents] = useState<Intent[]>([]);
  const [cut, setCut] = useState<CutRun | null>(null);
  const [cutFresh, setCutFresh] = useState(false);
  const [cutDeadlineMs, setCutDeadlineMs] = useState<number | null>(null);
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set());
  const [processing, setProcessing] = useState<ReadonlySet<string>>(new Set());
  const [revealing, setRevealing] = useState(false);
  const [collecting, setCollecting] = useState<DemoPayer | null>(null);
  const [schedulingCut, setSchedulingCut] = useState(false);
  const [cardPurchasing, setCardPurchasing] = useState(false);
  const [lateCollecting, setLateCollecting] = useState(false);
  const [orderDraft, setOrderDraft] = useState("");
  const [ordering, setOrdering] = useState(false);
  const [orderReply, setOrderReply] = useState<OrderReply | null>(null);
  const [online, setOnline] = useState(() => navigator.onLine);
  const [sessionLost, setSessionLost] = useState(false);
  const [decisions, setDecisions] = useState<Record<string, DecisionUi>>({});

  const offsets = useRef(new Map<string, number>());
  const run = useRef(0);
  /** Id del último corte ya mostrado: un id distinto en `latest_cut` es un corte nuevo. */
  const knownCut = useRef<string | null>(null);
  /** El corte esperado lo pidió esta persona desde la demo: al llegar, se la lleva a Actividad. */
  const awaitingCut = useRef(false);

  /** Estima el desfase reloj-servidor de cada OK: hora del servidor = expires_at − seconds_left. */
  const ingest = useCallback((list: Intent[]) => {
    for (const i of list) {
      if (!i.approval) continue;
      const serverNow = Date.parse(i.approval.expires_at) - i.approval.seconds_left * 1000;
      offsets.current.set(i.approval.id, serverNow - Date.now());
    }
  }, []);

  const applyPeriod = useCallback((p: PeriodView) => {
    setPeriod(p);
    setCutDeadlineMs(deadlineOf(p.next_cut?.seconds_left));
  }, []);
  const applyFeed = useCallback(
    (feed: Intent[]) => {
      ingest(feed);
      setIntents(chronological(feed));
    },
    [ingest],
  );

  const refreshState = useCallback(async () => setApp(await api.getState()), []);
  const refreshMandate = useCallback(async () => setMandate(await api.getMandate()), []);
  const refreshFeed = useCallback(async () => applyFeed(await api.getFeed()), [applyFeed]);
  const refreshPeriod = useCallback(async () => applyPeriod(await api.getPeriod()), [applyPeriod]);
  const refreshMonth = useCallback(async () => setMonth(await api.getSummary()), []);
  const refreshExpenses = useCallback(async () => setExpenses(await api.getExpenses()), []);
  const refreshBag = useCallback(async () => setBag(await api.getBag().catch(() => null)), []);

  const bagNight = useCallback(async () => {
    if (bagNighting) return;
    setBagNighting(true);
    try {
      const r = await api.demoBagNight();
      setBag(r.bag);
      setMandate(await api.getMandate());
      toast(r.report ? "Elo trabajó esta noche. Mira lo que hizo en el Panel." : "Elo revisó tus alcancías y no hacía falta mover nada.");
    } catch (e) {
      toast(
        e instanceof ApiError && e.code === "BAG_BLOCKED"
          ? e.message
          : "No pude simular la noche de Elo. No se movió nada de tu dinero.",
      );
    } finally {
      setBagNighting(false);
    }
  }, [bagNighting, toast]);

  const saveBag = useCallback(
    async (rule: Parameters<Api["saveBag"]>[0]) => {
      try {
        setBag(await api.saveBag(rule));
        setMandate(await api.getMandate());
        return true;
      } catch {
        return false;
      }
    },
    [],
  );

  const removeBag = useCallback(async () => {
    try {
      setBag(await api.removeBag());
      setMandate(await api.getMandate());
      return true;
    } catch {
      return false;
    }
  }, []);

  const setBagPaused = useCallback(
    async (paused: boolean) => {
      try {
        setBag(await api.setBagPaused(paused));
      } catch {
        toast("No pude cambiar el estado de la bolsa. Tu bolsa sigue como estaba.");
      }
    },
    [toast],
  );

  /** Animación del corte: el servidor ya lo registró entero; la UI muestra las filas en secuencia. */
  const reveal = useCallback(async (c: CutRun, token: number) => {
    const reducedMotion = reducedRef.current;
    const savings = c.intents.find((i) => i.kind === "savings_conversion");
    const order: string[] = [];
    for (const i of c.intents) {
      if (savings && i.id === savings.id) order.push(BUFFER_KEY);
      order.push(i.id);
    }
    if (!savings) order.push(BUFFER_KEY);
    const { leadMs, stepMs, procMs } = revealTiming(order.length, reducedMotion);

    await sleep(leadMs);
    for (const key of order) {
      if (run.current !== token) return;
      const intent = c.intents.find((i) => i.id === key);
      const worth = intent?.status === "executed" && procMs > 0;
      setHidden((h) => {
        const n = new Set(h);
        n.delete(key);
        return n;
      });
      if (worth) {
        setProcessing((p) => new Set(p).add(key));
        await sleep(procMs);
        if (run.current !== token) return;
        setProcessing((p) => {
          const n = new Set(p);
          n.delete(key);
          return n;
        });
      }
      await sleep(Math.max(0, stepMs - (worth ? procMs : 0)));
    }
  }, []);

  /** Si `latest_cut` cambió, trae su detalle. Un corte nuevo (no el de la carga inicial) se anima. */
  const syncCut = useCallback(
    async (st: AppState, initial: boolean) => {
      const latest = st.latest_cut;
      if (!latest || latest.id === knownCut.current) return;
      knownCut.current = latest.id;
      if (latest.outcome !== "planned") {
        const detail = await api.getCut(latest.id);
        setCut(detail);
        setCutFresh(false);
        awaitingCut.current = false;
        return;
      }
      const detail = await api.getCut(latest.id);
      ingest(detail.intents);
      const fresh = !initial;
      setCut(detail);
      setCutFresh(fresh);
      if (!fresh) return;
      const token = ++run.current;
      setRevealing(true);
      setHidden(new Set([...detail.intents.map((i) => i.id), BUFFER_KEY]));
      setProcessing(new Set());
      if (awaitingCut.current && pathRef.current === "/panel") go("/actividad");
      awaitingCut.current = false;
      try {
        await reveal(detail, token);
      } finally {
        if (run.current === token) {
          setHidden(new Set());
          setProcessing(new Set());
          setRevealing(false);
          await Promise.all([refreshFeed(), refreshState(), refreshPeriod(), refreshMonth()]).catch(() => {});
        }
      }
    },
    [ingest, go, reveal, refreshFeed, refreshState, refreshPeriod, refreshMonth],
  );

  const reload = useCallback(async () => {
    setPhase("booting");
    try {
      await api.bootSession();
      const [st, feed, m] = await Promise.all([api.getState(), api.getFeed(), api.getMandate()]);
      const [p, mo, ex, bg] = await Promise.all([
        api.getPeriod().catch(() => null),
        api.getSummary().catch(() => null),
        api.getExpenses().catch(() => null),
        api.getBag().catch(() => null),
      ]);
      applyFeed(feed);
      setApp(st);
      setMandate(m);
      setBag(bg);
      if (p) applyPeriod(p);
      else setCutDeadlineMs(deadlineOf(st.period.next_cut?.seconds_left));
      setPeriod(p);
      setMonth(mo);
      setExpenses(ex);
      await syncCut(st, true);
      setPhase("ready");
    } catch {
      setPhase("error");
    }
  }, [applyFeed, applyPeriod, syncCut]);

  useEffect(() => {
    void reload();
  }, [reload]);

  useEffect(() => onDemoSessionLost(setSessionLost), []);

  useEffect(() => {
    const on = () => setOnline(true);
    const off = () => setOnline(false);
    window.addEventListener("online", on);
    window.addEventListener("offline", off);
    return () => {
      window.removeEventListener("online", on);
      window.removeEventListener("offline", off);
    };
  }, []);

  /** El plan cambió: el plan mismo, el estado, el próximo corte y la meta del mes se vuelven a leer juntos. */
  const refreshPlan = useCallback(
    () => refreshPlanWith({ mandate: refreshMandate, state: refreshState, period: refreshPeriod, month: refreshMonth }),
    [refreshMandate, refreshState, refreshPeriod, refreshMonth],
  );

  /** Trae todo lo que puede haber cambiado por un corte, un cobro o una decisión. */
  const refreshAll = useCallback(async () => {
    const [st, feed, p, mo, ex, bg] = await Promise.all([
      api.getState(),
      api.getFeed(),
      api.getPeriod(),
      api.getSummary(),
      api.getExpenses().catch(() => null),
      api.getBag().catch(() => null),
    ]);
    setApp(st);
    setBag(bg);
    applyFeed(feed);
    applyPeriod(p);
    setMonth(mo);
    if (ex) setExpenses(ex);
    void syncCut(st, false).catch(() => {});
  }, [applyFeed, applyPeriod, syncCut]);

  /* Polling (api-contract §4): cada 3 s mientras haya un OK pendiente, algo en curso o el corte esté cerca; cada 1 s
     mientras se espera un corte de demo recién pedido. Al volver a la pestaña se consulta de una vez. */
  const latest = useRef({ app, intents, cutDeadlineMs, revealing });
  latest.current = { app, intents, cutDeadlineMs, revealing };
  useEffect(() => {
    if (phase !== "ready") return;
    let n = 0;
    const id = window.setInterval(() => {
      const cur = latest.current;
      if (cur.revealing || document.visibilityState === "hidden") return;
      const waitingDemoCut =
        awaitingCut.current && cur.cutDeadlineMs !== null && Date.now() < cur.cutDeadlineMs + FAST_POLL_GRACE_MS;
      n = (n + 1) % (POLL_MS / FAST_POLL_MS);
      if (!waitingDemoCut && n !== 0) return;
      const nearCut = cur.cutDeadlineMs !== null && (cur.cutDeadlineMs - Date.now()) / 1000 <= NEAR_CUT_S;
      const busy =
        (cur.app?.pending_approvals ?? 0) > 0 || cur.intents.some((i) => i.status === "executing" || i.status === "queued");
      if (waitingDemoCut || nearCut || busy) void refreshAll().catch(() => {});
    }, FAST_POLL_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible" && !latest.current.revealing) void refreshAll().catch(() => {});
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [phase, refreshAll]);

  /* --- demo --- */

  const toastCollection = useCallback(
    (c: CollectionView) => toast(`Entró un cobro: ${c.amount.display}${c.payer_label ? ` · ${c.payer_label}` : ""}.`),
    [toast],
  );

  const collect = useCallback(
    async (payer: DemoPayer) => {
      if (collecting) return;
      setCollecting(payer);
      try {
        const r = await api.demoCollection({ payer, client_request_id: crypto.randomUUID() });
        applyPeriod(r.period);
        await Promise.all([refreshState(), refreshMonth()]);
        toastCollection(r.collection);
      } catch {
        toast("No pude registrar el cobro de prueba. No se movió nada de tu dinero.");
      } finally {
        setCollecting(null);
      }
    },
    [collecting, applyPeriod, refreshState, refreshMonth, toast, toastCollection],
  );

  const lateCollection = useCallback(async () => {
    if (lateCollecting) return;
    setLateCollecting(true);
    try {
      const r = await api.demoLateCollection();
      applyPeriod(r.period);
      toast(
        r.period.shortfall.length > 0
          ? "Tu cobro esperado se atrasó. Mira el aviso del Panel."
          : "Tu cobro esperado se atrasó, pero lo que tienes alcanza para tus pagos.",
      );
    } catch (e) {
      toast(
        e instanceof ApiError && e.code === "NO_PAYMENT_AHEAD"
          ? "No hay un pago próximo al que atrasarle el cobro."
          : "No pude simular el atraso. No se movió nada de tu dinero.",
      );
    } finally {
      setLateCollecting(false);
    }
  }, [lateCollecting, applyPeriod, toast]);

  const placeOrder = useCallback(
    async (text: string) => {
      if (ordering) return;
      setOrdering(true);
      setOrderReply(null);
      try {
        const reply = await api.placeOrder(text);
        setOrderReply(reply);
        if (reply.intent) {
          ingest([reply.intent]);
          setIntents((list) => (list.some((x) => x.id === reply.intent!.id) ? list : [...list, reply.intent!]));
          if (reply.kind === "approval") setOrderDraft("");
        }
        await refreshAll().catch(() => {});
      } catch (e) {
        toast(
          e instanceof ApiError && e.status === 429
            ? "Vas muy rápido. Espera un momento y vuelve a pedirlo."
            : "No pude leer tu orden. No se movió nada de tu dinero.",
        );
      } finally {
        setOrdering(false);
      }
    },
    [ordering, ingest, refreshAll, toast],
  );
  const dismissOrder = useCallback(() => setOrderReply(null), []);

  const cardPurchase = useCallback(async () => {
    if (cardPurchasing) return;
    setCardPurchasing(true);
    try {
      const { expenses: added } = await api.demoCardPurchase();
      await Promise.all([refreshState(), refreshMonth(), refreshExpenses()]);
      const e = added[0];
      if (e)
        toast(
          e.doubtful
            ? `Pagaste ${e.amount.display} en ${e.merchant}. Elige su categoría en Tu mes.`
            : `Pagaste ${e.amount.display} en ${e.merchant}: lo dejé en ${e.category_label}.`,
        );
    } catch (e) {
      toast(
        e instanceof ApiError && e.code === "CARD_DECLINED"
          ? "La tarjeta de prueba no tiene saldo: simula primero un cobro."
          : "No pude simular la compra. No se movió nada de tu dinero.",
      );
    } finally {
      setCardPurchasing(false);
    }
  }, [cardPurchasing, refreshState, refreshMonth, refreshExpenses, toast]);

  const labelExpense = useCallback(
    async (id: string, body: { category?: ExpenseCategory; note?: string | null }) => {
      try {
        await api.labelExpense(id, body);
        await Promise.all([refreshExpenses(), refreshMonth()]);
        return true;
      } catch {
        toast("No pude guardar el cambio. Tus gastos siguen como estaban.");
        return false;
      }
    },
    [refreshExpenses, refreshMonth, toast],
  );

  const scheduleCut = useCallback(
    async (seconds: number) => {
      if (schedulingCut) return;
      setSchedulingCut(true);
      try {
        const { next_cut, collection } = await api.demoCut(seconds);
        awaitingCut.current = true;
        setCutDeadlineMs(deadlineOf(next_cut.seconds_left));
        await Promise.all([refreshPeriod(), refreshState(), refreshMonth()]);
        if (collection) toastCollection(collection);
      } catch {
        toast("No pude programar el corte de prueba. No se movió nada de tu dinero.");
      } finally {
        setSchedulingCut(false);
      }
    },
    [schedulingCut, refreshPeriod, refreshState, refreshMonth, toast, toastCollection],
  );

  const restart = useCallback(async () => {
    run.current++;
    setRevealing(false);
    awaitingCut.current = false;
    try {
      await api.resetSession();
      knownCut.current = null;
      setCut(null);
      setCutFresh(false);
      setHidden(new Set());
      setProcessing(new Set());
      setDecisions({});
      offsets.current.clear();
      await reload();
    } catch {
      setPhase("error");
    }
  }, [reload]);

  const decide = useCallback(
    async (i: Intent, d: "approve" | "reject", acceptance?: string) => {
      const id = i.approval?.id;
      if (!id) return;
      setDecisions((m) => ({ ...m, [id]: { kind: "working" } }));
      const clear = () =>
        setDecisions((m) => {
          const { [id]: _drop, ...rest } = m;
          return rest;
        });
      try {
        const done = await api.decide(id, d, acceptance);
        ingest([done]);
        setIntents((list) => list.map((x) => (x.id === done.id ? done : x)));
        clear();
        if (d === "approve" && done.status === "executed")
          toast(`Enviado: ${done.pay.display} a ${done.beneficiary?.display_name ?? "tu destinatario"}.`);
        await refreshAll().catch(() => {});
      } catch (e) {
        if (e instanceof ApiError && e.code === "AGENT_PAUSED") {
          setDecisions((m) => ({ ...m, [id]: { kind: "paused" } }));
        } else if (e instanceof ApiError && e.code === "TRANSFER_ACCEPTANCE_REQUIRED") {
          clear();
          toast(`${e.message} No se movió nada de tu dinero.`);
        } else if (e instanceof ApiError && (e.code === "APPROVAL_EXPIRED" || e.code === "APPROVAL_ALREADY_DECIDED")) {
          clear();
          await refreshAll().catch(() => {});
        } else {
          setDecisions((m) => ({ ...m, [id]: { kind: "unknown" } }));
          await refreshAll().catch(() => {});
        }
      }
    },
    [ingest, refreshAll, toast],
  );

  const setPaused = useCallback(
    async (paused: boolean) => {
      try {
        setApp(await api.setPaused(paused));
        toast(paused ? "Asistente en pausa." : "Asistente reanudado.");
        if (!paused) setDecisions((m) => Object.fromEntries(Object.entries(m).filter(([, v]) => v.kind !== "paused")));
      } catch {
        toast("No pude cambiar la pausa. No se movió nada de tu dinero.");
      }
    },
    [toast],
  );

  const offsetOf = useCallback((id: string) => offsets.current.get(id) ?? 0, []);

  const hasRun = cut?.outcome === "planned";

  const value = useMemo<Store>(
    () => ({
      phase,
      reload,
      app,
      period,
      month,
      expenses,
      mandate,
      bag,
      bagNighting,
      bagNight,
      saveBag,
      removeBag,
      setBagPaused,
      refreshBag,
      intents,
      cut,
      cutFresh,
      cutDeadlineMs,
      hidden,
      processing,
      revealing,
      hasRun,
      online,
      sessionLost,
      decisions,
      offsetOf,
      collecting,
      schedulingCut,
      cardPurchasing,
      lateCollecting,
      orderDraft,
      setOrderDraft,
      ordering,
      orderReply,
      placeOrder,
      dismissOrder,
      collect,
      cardPurchase,
      lateCollection,
      labelExpense,
      scheduleCut,
      restart,
      decide,
      setPaused,
      refreshAll,
      refreshMandate,
      refreshPlan,
      refreshState,
      refreshFeed,
      refreshPeriod,
      refreshMonth,
      refreshExpenses,
    }),
    [
      phase,
      reload,
      app,
      period,
      month,
      expenses,
      mandate,
      bag,
      bagNighting,
      bagNight,
      saveBag,
      removeBag,
      setBagPaused,
      refreshBag,
      intents,
      cut,
      cutFresh,
      cutDeadlineMs,
      hidden,
      processing,
      revealing,
      hasRun,
      online,
      sessionLost,
      decisions,
      offsetOf,
      collecting,
      schedulingCut,
      cardPurchasing,
      lateCollecting,
      orderDraft,
      setOrderDraft,
      ordering,
      orderReply,
      placeOrder,
      dismissOrder,
      collect,
      cardPurchase,
      lateCollection,
      labelExpense,
      scheduleCut,
      restart,
      decide,
      setPaused,
      refreshAll,
      refreshMandate,
      refreshPlan,
      refreshState,
      refreshFeed,
      refreshPeriod,
      refreshMonth,
      refreshExpenses,
    ],
  );

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
