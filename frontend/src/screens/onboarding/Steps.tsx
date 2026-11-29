import { CalendarClock, CircleAlert, CircleCheck, Link2, Pencil, Wallet } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import type { OnboardingView } from "../../api/types";
import { Button } from "../../components/Button";
import { useBeloConnect } from "../../components/BeloConnect";
import { Notice } from "../../components/feedback";
import { majorToMinor, minorToMajor } from "../../lib/format";
import { type StepSlug } from "../../lib/onboarding";
import { useRouter } from "../../router";
import { isPositive, num } from "../tell/numbers";
import { Footer } from "./Footer";
import type { Onboarding } from "./useOnboarding";

/** Lo que cada paso recibe del asistente. */
export type StepCtx = {
  view: OnboardingView;
  save: Onboarding["save"];
  saving: boolean;
  saveError: string | null;
  clearError: () => void;
  reload: Onboarding["load"];
  goNext: () => void;
  goBack: () => void;
  goSlug: (slug: StepSlug) => void;
};

/* ---------------- O1 · Saludo ---------------- */
export function StepSaludo({ ctx }: { ctx: StepCtx }) {
  return <Footer onNext={ctx.goNext} />;
}

/* ---------------- O2 · Cómo opera ---------------- */
const HOW: { icon: ReactNode; text: string }[] = [
  { icon: <Pencil size={22} aria-hidden />, text: "Lo que grabes en tu plan" },
  { icon: <CalendarClock size={22} aria-hidden />, text: "En las fechas que indiques" },
  { icon: <Wallet size={22} aria-hidden />, text: "Solo con fondos disponibles" },
];

export function StepComoOpera({ ctx }: { ctx: StepCtx }) {
  async function next() {
    // haber visto el saludo y esta pantalla es lo que no se repite al volver
    if (!ctx.view.intro_seen && !(await ctx.save({ intro_seen: true }))) return;
    ctx.goNext();
  }
  return (
    <>
      <ul className="space-y-1">
        {HOW.map((h) => (
          <li key={h.text} className="flex min-h-14 items-center gap-3">
            <span className="flex size-10 shrink-0 items-center justify-center rounded-full bg-primary-soft text-primary">{h.icon}</span>
            <span className="t-body font-medium">{h.text}</span>
          </li>
        ))}
      </ul>
      <p className="mt-2 t-small text-muted">Y nada se mueve hasta que firmes tu plan.</p>
      <Footer onBack={ctx.goBack} onNext={() => void next()} saving={ctx.saving} error={ctx.saveError} onRetry={() => void next()} />
    </>
  );
}

/* ---------------- Conecta tu belo ---------------- */
export function StepBelo({ ctx }: { ctx: StepCtx }) {
  const [blocked, setBlocked] = useState(false);
  const { connect, working, sheet } = useBeloConnect(() => setBlocked(true));
  const connected = ctx.view.belo_connected;

  async function skip() {
    if (await ctx.save({ belo_skipped: true })) ctx.goNext();
  }

  return (
    <>
      {connected ? (
        <p role="status" className="flex items-center gap-2 t-body font-semibold text-auto">
          <CircleCheck size={20} aria-hidden /> Tu belo ya está conectado.
        </p>
      ) : (
        <>
          <p className="t-body text-muted">Esta conexión es para leer tu saldo y movimientos. Para que Elo también mueva dinero, lo activas aparte en Configuración, con «Permitir que Elo opere».</p>
          <div className="mt-3">
            <Notice icon={CircleAlert} role="status">
              Hacemos estas 3 acciones porque belo aún no aprueba el dominio elo.raulvergara.com. Cuando lo apruebe, serán un solo
              botón automático.
            </Notice>
          </div>
          {blocked && (
            <div className="mt-3">
              <Notice icon={CircleAlert} role="status">
                belo no aceptó conectar este sitio por ahora. Puedes seguir sin conectar y agregar tus contactos a mano.
              </Notice>
            </div>
          )}
          <div className="mt-4 flex flex-col gap-3">
            <Button variant="primary" full icon={<Link2 size={18} aria-hidden />} loading={working} loadingText="Abriendo belo…" onClick={() => void connect()}>
              Conectar belo
            </Button>
            <Button full loading={ctx.saving} loadingText="Guardando…" onClick={() => void skip()}>
              Omitir por ahora
            </Button>
          </div>
          {ctx.saveError && (
            <p role="alert" className="mt-3 t-small font-medium text-bloq">
              {ctx.saveError}
            </p>
          )}
        </>
      )}
      {sheet}
      <Footer onBack={ctx.goBack} onNext={connected ? ctx.goNext : undefined} />
    </>
  );
}

/* ---------------- O3 · Meta de ingresos ---------------- */
const MAJOR = (minor: number | null) => (minor == null ? "" : String(minorToMajor(minor)).replace(".", ","));

export function StepMeta({ ctx }: { ctx: StepCtx }) {
  const { setDirty } = useRouter();
  const saved = ctx.view.draft.income_goal_minor;
  const [value, setValue] = useState(() => MAJOR(saved));
  const [touched, setTouched] = useState(false);
  const valid = isPositive(value);
  const dirty = value.trim() !== MAJOR(saved);

  useEffect(() => {
    setDirty(dirty);
    return () => setDirty(false);
  }, [dirty, setDirty]);

  async function next() {
    if (!valid) {
      setTouched(true);
      return;
    }
    const minor = majorToMinor(num(value));
    if (minor !== saved && !(await ctx.save({ income_goal_minor: minor }))) return;
    setDirty(false);
    ctx.goNext();
  }

  return (
    <>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void next();
        }}
      >
        <label htmlFor="income" className="mb-1 block t-small font-semibold">
          Meta de ingresos de este mes (USD)
        </label>
        <div className="flex h-14 items-center gap-2 rounded-md border border-border-strong bg-surface px-3">
          <span aria-hidden className="t-body font-semibold text-muted">
            USD
          </span>
          <input
            id="income"
            inputMode="decimal"
            autoComplete="off"
            value={value}
            aria-invalid={touched && !valid ? true : undefined}
            aria-describedby={touched && !valid ? "income-err" : "income-help"}
            onChange={(e) => setValue(e.target.value)}
            onBlur={() => setTouched(true)}
            className="t-amount-lg h-full w-full min-w-0 bg-transparent outline-none"
          />
        </div>
        {touched && !valid ? (
          <p id="income-err" role="alert" className="mt-1 t-small font-medium text-bloq">
            Escribe un monto mayor que cero.
          </p>
        ) : (
          <p id="income-help" className="mt-1 t-small text-muted">
            Lo que esperas cobrar este mes. Puedes cambiarla cuando quieras.
          </p>
        )}
      </form>
      <Footer
        onBack={ctx.goBack}
        onNext={() => void next()}
        nextDisabled={!valid}
        saving={ctx.saving}
        error={ctx.saveError}
        onRetry={() => void next()}
      />
    </>
  );
}
