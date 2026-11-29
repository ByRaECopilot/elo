import { Banknote, CreditCard, Hourglass, Moon, RotateCcw, Scissors, Send, Users } from "lucide-react";
import { useStore } from "../store/AppStore";
import { Button } from "./Button";
import { useAuth } from "../auth/AuthContext";
import { ORDER_EXAMPLE, orderPrep } from "../lib/orders";
import { useDemoActions } from "./Shell";
import { useRouter } from "../router";
import { isDemoSession } from "../lib/simulation";

/** Guion de la demo: cobros → corte → pagos solos → tu OK. */
export const STEPS = [
  { label: "Entran tus cobros", hint: "Elo los junta y espera el próximo corte. Mientras tanto no mueve nada." },
  { label: "Llega el corte", hint: "En la fecha de tu plan, Elo propone el reparto de lo cobrado, como lo firmaste." },
  { label: "Se paga lo tuyo solo", hint: "Tus pagos y el apoyo pequeño salen solos, siempre dentro de tus reglas." },
  { label: "Tú apruebas lo grande", hint: "Lo que supera tu umbral espera tu OK: sin tu OK, no sale." },
] as const;

/** Paso alcanzado (0 = aún nada), derivado de lo que ya se ve. */
export function useGuideStep(): number {
  const { period, cut, intents, hidden, processing } = useStore();
  const shown = intents.filter((i) => i.cut_run_id === cut?.id && !hidden.has(i.id) && !processing.has(i.id));
  if (shown.some((i) => i.approval)) return 4;
  if (shown.some((i) => i.kind === "own_payment")) return 3;
  if (cut?.outcome === "planned") return 2;
  return (period?.collections.length ?? 0) > 0 ? 1 : 0;
}

/** Móvil: tira de 4 puntos con la etiqueta del paso actual. */
export function GuideStrip() {
  const step = useGuideStep();
  const { kind } = useAuth();
  if (!isDemoSession(kind)) return null;
  return (
    <nav aria-label="Pasos de la demo" className="mb-4">
      <ol className="flex items-center gap-1.5">
        {STEPS.map((s, n) => (
          <li
            key={s.label}
            aria-current={step === n + 1 ? "step" : undefined}
            className={`h-1.5 flex-1 rounded-full transition-colors duration-[var(--dur)] ${
              step >= n + 1 ? "bg-primary" : "bg-border-strong/50"
            }`}
          >
            <span className="sr-only">{`${n + 1}. ${s.label}`}</span>
          </li>
        ))}
      </ol>
      <p className="mt-2 t-caption text-muted">
        {step === 0 ? "Simula un cobro y un corte desde la pestaña Simulación." : `${step} · ${STEPS[step - 1].label}`}
      </p>
    </nav>
  );
}

/** Tarjeta de la pestaña Simulación: el guion en 4 pasos y los controles de la demo (cobros, corte y reinicio). */
export function DemoGuide() {
  const step = useGuideStep();
  const {
    app,
    collecting,
    collect,
    schedulingCut,
    scheduleCut,
    revealing,
    period,
    cardPurchasing,
    cardPurchase,
    lateCollecting,
    lateCollection,
    setOrderDraft,
    ordering,
    bag,
    bagNighting,
    bagNight,
  } = useStore();
  const { requestRestart } = useDemoActions();
  const { kind } = useAuth();
  const { go } = useRouter();
  const cutScheduled = period?.next_cut?.trigger === "demo";
  const busy = revealing || schedulingCut;
  /** «Probar una orden»: precarga la orden en «Pídele algo a Elo». En la demo deja antes el estado listo: sin un corte con
   * cobros repartidos el tope de apoyo del mes vale 0 y el guardián frenaría la orden, así que entran los cobros de la guía y
   * se simula el corte (Elo reparte y te lleva a Actividad; vuelve al Panel y pide la orden). */
  const tryOrder = async () => {
    setOrderDraft(ORDER_EXAMPLE);
    const prep = orderPrep(app);
    if (!prep.ready && app?.data_source !== "belo_real") {
      for (const payer of prep.payers) await collect(payer);
      await scheduleCut(10);
      return;
    }
    // La caja de la orden vive en el Panel: desde la pestaña Simulación se va allá y se enfoca al montar.
    go("/panel");
    setTimeout(() => {
      const box = document.getElementById("order-text");
      box?.scrollIntoView({ block: "center", behavior: "smooth" });
      box?.focus({ preventScroll: true });
    }, 50);
  };
  return (
    <section aria-label="Guion de la demo" className="rounded-lg border border-border bg-surface p-4 shadow-card">
      <h2 className="t-h3">Prueba a Elo en un minuto</h2>
      <ol className="mt-3 flex flex-col gap-2">
        {STEPS.map((s, n) => {
          const active = step === n + 1;
          const done = step > n + 1;
          return (
            <li
              key={s.label}
              aria-current={active ? "step" : undefined}
              className={`flex gap-3 rounded-md border p-3 transition-colors duration-[var(--dur)] ${
                active ? "border-primary bg-primary-soft" : "border-border bg-surface"
              }`}
            >
              <span
                className={`flex size-6 shrink-0 items-center justify-center rounded-full t-caption ${
                  active || done ? "bg-primary text-on-primary" : "bg-surface-2 text-muted"
                }`}
              >
                {n + 1}
              </span>
              <div>
                <div className="t-small font-semibold">{s.label}</div>
                <p className="t-caption text-muted">{s.hint}</p>
              </div>
            </li>
          );
        })}
      </ol>
      <div className="mt-4 grid gap-2 sm:grid-cols-2">
        <Button
          icon={<Banknote size={18} aria-hidden />}
          loading={collecting === "us_client"}
          loadingText="Registrando…"
          disabled={collecting !== null || busy}
          onClick={() => void collect("us_client")}
        >
          Simular cobro del cliente
        </Button>
        <Button
          icon={<Banknote size={18} aria-hidden />}
          loading={collecting === "freelance_project"}
          loadingText="Registrando…"
          disabled={collecting !== null || busy}
          onClick={() => void collect("freelance_project")}
        >
          Simular cobro freelance
        </Button>
        <Button
          icon={<Users size={18} aria-hidden />}
          loading={collecting === "agency_project"}
          loadingText="Registrando…"
          disabled={collecting !== null || busy}
          onClick={() => void collect("agency_project")}
        >
          Simular cobro del proyecto
        </Button>
      </div>
      <Button
        variant="primary"
        full
        className="mt-2"
        icon={<Scissors size={18} aria-hidden />}
        loading={schedulingCut}
        loadingText="Programando…"
        disabled={busy}
        onClick={() => void scheduleCut(10)}
      >
        {cutScheduled ? "Reprogramar corte en 10 s" : "Simular corte en 10 s"}
      </Button>
      <Button
        compact
        className="mt-2"
        icon={<CreditCard size={16} aria-hidden />}
        loading={cardPurchasing}
        loadingText="Pagando…"
        disabled={cardPurchasing}
        onClick={() => void cardPurchase()}
      >
        Simular compra con la tarjeta
      </Button>
      <Button
        compact
        className="mt-2"
        icon={<Send size={16} aria-hidden />}
        loading={collecting !== null || schedulingCut}
        loadingText="Preparando…"
        disabled={collecting !== null || busy || ordering}
        onClick={() => void tryOrder()}
      >
        Probar una orden
      </Button>
      <Button
        compact
        className="mt-2"
        icon={<Hourglass size={16} aria-hidden />}
        loading={lateCollecting}
        loadingText="Atrasando…"
        disabled={lateCollecting}
        onClick={() => void lateCollection()}
      >
        Simular cobro atrasado
      </Button>
      {bag?.mode === "simulated" && (
        <Button
          compact
          className="mt-2"
          icon={<Moon size={16} aria-hidden />}
          loading={bagNighting}
          loadingText="Corriendo la noche…"
          disabled={bagNighting}
          onClick={() => void bagNight()}
        >
          Simular noche de Elo
        </Button>
      )}
      {kind !== "owner" && (
        <Button variant="ghost" compact className="mt-2" icon={<RotateCcw size={16} aria-hidden />} onClick={requestRestart}>
          Reiniciar demo
        </Button>
      )}
    </section>
  );
}
