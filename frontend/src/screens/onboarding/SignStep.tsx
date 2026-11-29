import type { StepSlug } from "../../lib/onboarding";
import {
  DEFAULT_CUT_PLAN,
  DEFAULT_MONTHLY_DAY,
  choiceOf,
  cutPlanSummary,
  dayOf,
  planOf,
  timeOf,
  type CutChoice,
} from "../../lib/cutPlan";
import { Check, CircleAlert, CircleCheck, ExternalLink, Pencil, Send } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../../api";
import { Button, ButtonLink, IconButton } from "../../components/Button";
import { Confetti } from "../../components/Confetti";
import { CutPlanPicker } from "../../components/CutPlanPicker";
import { Notice } from "../../components/feedback";
import { Sheet } from "../../components/Sheet";
import { useTelegramLink } from "../../components/useTelegramLink";
import { fmtMinor, majorToMinor, minorToMajor } from "../../lib/format";
import { contactsOf, hasAccount } from "../../lib/onboardingPayments";
import { THRESHOLD_LOCK_NOTE } from "../../lib/thresholdLock";
import { setCelebrate } from "../../lib/onboardingSession";
import { useReducedMotion } from "../../lib/useReducedMotion";
import { useRouter } from "../../router";
import { useStore } from "../../store/AppStore";
import { isPositive, num } from "../tell/numbers";
import { Footer } from "./Footer";
import type { StepCtx } from "./Steps";
import type { DraftPatch } from "./useOnboarding";

const MAJOR = (minor: number | null) => (minor == null ? "" : String(minorToMajor(minor)).replace(".", ","));
const SHORTCUTS = ["50", "100", "200"];

const SIGN_ERROR = {
  conflict: "Tu plan cambió mientras lo editabas. Vuelve a Plan para ver la versión vigente.",
  invalid: "Hay algo en el plan que no puedo firmar. Revísalo y vuelve a intentar.",
  other: "No pude firmar ahora. Tu plan sigue igual y no se movió nada de tu dinero.",
};

function SummaryLine({ text, editLabel, onEdit }: { text: string; editLabel: string; onEdit: () => void }) {
  return (
    <li className="flex min-h-12 items-center justify-between gap-2">
      <span className="t-small font-medium">{text}</span>
      <IconButton label={editLabel} onClick={onEdit}>
        <Pencil size={18} aria-hidden />
      </IconButton>
    </li>
  );
}

/* ---------------- O6 · Tope de confirmación y firma ---------------- */
export function SignStep({ ctx }: { ctx: StepCtx }) {
  const { app, mandate, refreshPlan } = useStore();
  const { setDirty } = useRouter();
  const contacts = useMemo(() => contactsOf(mandate), [mandate]);
  const telegram = useTelegramLink();
  const saved = ctx.view.draft.approval_threshold_minor;
  const [value, setValue] = useState(() => MAJOR(saved));
  const [touched, setTouched] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [signOpen, setSignOpen] = useState(false);
  const [signing, setSigning] = useState(false);
  const [signError, setSignError] = useState<string | null>(null);
  const field = useRef<HTMLInputElement>(null);
  const valid = isPositive(value);
  const draft = ctx.view.draft;
  const savedCut = draft.cut_plan ?? DEFAULT_CUT_PLAN;
  const [choice, setChoice] = useState<CutChoice>(() => choiceOf(savedCut));
  const [day, setDay] = useState<number>(() => dayOf(savedCut) ?? DEFAULT_MONTHLY_DAY);
  const savedTime = timeOf(draft.cut_time);
  const [time, setTime] = useState<string>(savedTime);
  const cutBox = useRef<HTMLDivElement>(null);
  const cutPlan = planOf(choice, day);
  const thresholdDirty = value.trim() !== MAJOR(saved);
  const cutDirty = JSON.stringify(cutPlan) !== JSON.stringify(savedCut) || time !== savedTime;
  const dirty = thresholdDirty || cutDirty;
  const without = contacts.filter((c) => !hasAccount(c)).map((c) => c.name);

  useEffect(() => {
    setDirty(dirty);
    return () => setDirty(false);
  }, [dirty, setDirty]);

  // Lo que hay por guardar: el tope solo si su monto es válido (uno inválido no se manda), y los cortes siempre.
  function pending(): DraftPatch {
    return {
      ...(thresholdDirty && valid ? { approval_threshold_minor: majorToMinor(num(value)) } : {}),
      ...(cutDirty ? { cut_plan: cutPlan, cut_time: time } : {}),
    };
  }

  // El lápiz lleva a otro paso del asistente: el tope y los cortes elegidos se guardan en el borrador antes de irse,
  // sin preguntar «¿Descartar cambios?» (no se pierde nada). Solo si el monto no es válido queda la pregunta.
  async function editStep(slug: StepSlug) {
    const patch = pending();
    if (Object.keys(patch).length > 0) {
      if (!(await ctx.save(patch))) return;
      setDirty(thresholdDirty && !valid);
    }
    ctx.goSlug(slug);
  }

  // El lápiz de los cortes no sale del paso: sube a la sección, la destella y deja el foco en la opción elegida.
  function editCuts() {
    const box = cutBox.current;
    if (!box) return;
    box.classList.remove("row-new");
    void box.offsetWidth;
    box.classList.add("row-new");
    box.scrollIntoView({ behavior: "smooth", block: "center" });
    box.querySelector<HTMLElement>('[role="radio"][aria-checked="true"]')?.focus({ preventScroll: true });
  }

  // El lápiz del tope no sale del paso: sube al campo, lo destella y deja el valor seleccionado para reescribirlo.
  function editThreshold() {
    const el = field.current;
    if (!el) return;
    // reinicia la animación de destello en la caja del campo (sin remontar el input, que perdería el foco)
    const box = el.parentElement;
    if (box) {
      box.classList.remove("row-new");
      void box.offsetWidth;
      box.classList.add("row-new");
    }
    el.scrollIntoView({ behavior: "smooth", block: "center" });
    el.focus({ preventScroll: true });
    el.select();
  }

  async function prepare() {
    if (!valid) {
      setTouched(true);
      return;
    }
    setProblem(null);
    const patch = pending();
    const view = Object.keys(patch).length === 0 ? ctx.view : await ctx.save(patch);
    if (!view) return;
    setDirty(false);
    if (!view.can_sign || !view.rules_preview) {
      setProblem("Hay algo en tu plan que no puedo firmar. Revisa tus pagos.");
      return;
    }
    setSignError(null);
    setSignOpen(true);
  }

  async function sign() {
    const rules = ctx.view.rules_preview;
    if (!rules) return;
    setSigning(true);
    setSignError(null);
    try {
      // firmar es el mismo gesto de siempre: las reglas son las que compuso el servidor, tal cual
      await api.saveMandate({ base_version: ctx.view.mandate_version, rules, acknowledged_warnings: [] });
      await Promise.all([refreshPlan(), ctx.reload()]);
      setCelebrate();
      setSignOpen(false);
      ctx.goSlug("listo");
    } catch (e) {
      setSignError(
        e instanceof ApiError && e.code === "MANDATE_VERSION_CONFLICT"
          ? SIGN_ERROR.conflict
          : e instanceof ApiError && e.code === "MANDATE_INVALID"
            ? SIGN_ERROR.invalid
            : SIGN_ERROR.other,
      );
    } finally {
      setSigning(false);
    }
  }

  const goalText = draft.income_goal_minor != null ? fmtMinor(draft.income_goal_minor, "USD") : "—";
  const n = (count: number, one: string, many: string) => `${count} ${count === 1 ? one : many}`;

  return (
    <>
      <label htmlFor="threshold" className="mb-1 block t-small font-semibold">
        Pedirte confirmación desde (USD)
      </label>
      <div className="flex h-14 items-center gap-2 rounded-md border border-border-strong bg-surface px-3">
        <span aria-hidden className="t-body font-semibold text-muted">
          USD
        </span>
        <input
          id="threshold"
          ref={field}
          inputMode="decimal"
          autoComplete="off"
          value={value}
          aria-invalid={touched && !valid ? true : undefined}
          aria-describedby={touched && !valid ? "threshold-err" : "threshold-help"}
          onChange={(e) => setValue(e.target.value)}
          onBlur={() => setTouched(true)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              void prepare();
            }
          }}
          className="t-amount-lg h-full w-full min-w-0 bg-transparent outline-none"
        />
      </div>
      <div className="mt-2 flex flex-wrap gap-2" role="group" aria-label="Atajos">
        {SHORTCUTS.map((s) => {
          const on = value.trim() === s;
          return (
            <button
              key={s}
              type="button"
              aria-pressed={on}
              onClick={() => setValue(s)}
              className={`inline-flex min-h-11 items-center gap-1.5 rounded-full border px-4 t-small font-semibold ${
                on ? "border-primary bg-primary-soft text-primary" : "border-border-strong bg-surface"
              }`}
            >
              {on && <Check size={16} aria-hidden />} USD {s}
            </button>
          );
        })}
      </div>
      {touched && !valid ? (
        <p id="threshold-err" role="alert" className="mt-1 t-small font-medium text-bloq">
          Escribe un monto mayor que cero.
        </p>
      ) : (
        <p id="threshold-help" className="mt-1 t-small text-muted">
          Bajo ese monto envío solo. Sobre ese monto espero tu OK.
        </p>
      )}
      <p id="threshold-lock" className="mt-1 t-small font-medium">
        {THRESHOLD_LOCK_NOTE}
      </p>

      <div className="mt-4 rounded-md border border-border bg-surface-2 p-3">
        {telegram.linked ? (
          <p role="status" className="flex items-center gap-2 t-small font-semibold text-auto">
            <CircleCheck size={18} aria-hidden /> Te lo pediré por Telegram.
          </p>
        ) : (
          <>
            <p className="flex items-center gap-2 t-small">
              <Send size={18} aria-hidden className="shrink-0 text-muted" />
              {app?.telegram.mode === "off" ? "Te lo pediré aquí, en la app." : "Aún no vinculas Telegram. Te lo pediré aquí, en la app."}
            </p>
            {app && app.telegram.mode !== "off" && (
              <ul className="mt-2 list-disc space-y-0.5 pl-6 t-small text-muted">
                <li>Apruebas o rechazas los pagos grandes con un toque.</li>
                <li>Te aviso cada corte y lo que se pagó.</li>
                <li>Me dictas o escribes tus gastos y órdenes.</li>
              </ul>
            )}
            {app && app.telegram.mode !== "off" && !telegram.pending && (
              <Button compact className="mt-2" icon={<Send size={16} aria-hidden />} loading={telegram.working} loadingText="Generando enlace…" onClick={() => void telegram.connect()}>
                Conectar Telegram
              </Button>
            )}
            {telegram.pending && (
              <div className="mt-2 flex flex-col items-start gap-2">
                <ButtonLink compact variant="primary" href={telegram.pending.href} icon={<ExternalLink size={16} aria-hidden />}>
                  Abrir Telegram
                </ButtonLink>
                <p className="t-caption text-muted">Pulsa Iniciar en Telegram. Aquí verás cuando quede conectado.</p>
              </div>
            )}
          </>
        )}
      </div>

      <CutPlanPicker
        boxRef={cutBox}
        choice={choice}
        day={day}
        time={time}
        onChoice={(c) => c !== "custom" && setChoice(c)}
        onDay={setDay}
        onTime={setTime}
      />

      <h3 className="t-h3 mb-1 mt-5">Tu plan</h3>
      <ul className="divide-y divide-border rounded-md border border-border px-3">
        <SummaryLine text={`Meta del mes: ${goalText}`} editLabel="Editar meta del mes" onEdit={() => void editStep("meta")} />
        <SummaryLine text={n(contacts.length, "contacto", "contactos")} editLabel="Editar contactos" onEdit={() => void editStep("contactos")} />
        <SummaryLine text={n(draft.payments.length, "pago", "pagos")} editLabel="Editar pagos" onEdit={() => void editStep("pagos")} />
        <SummaryLine
          text={`Confirmación desde ${valid ? fmtMinor(majorToMinor(num(value)), "USD") : "—"}`}
          editLabel="Editar tope de confirmación"
          onEdit={editThreshold}
        />
        <SummaryLine text={cutPlanSummary(cutPlan, time)} editLabel="Editar cuándo reparto" onEdit={editCuts} />
      </ul>
      {without.length > 0 && (
        <div className="mt-3">
          <Notice icon={CircleAlert}>
            Se firmará sin: {without.join(", ")}. Eso no se envía hasta que completes su cuenta.
          </Notice>
        </div>
      )}
      {problem && (
        <p role="alert" className="mt-3 t-small font-medium text-bloq">
          {problem}
        </p>
      )}

      <Sheet
        open={signOpen}
        onClose={() => !signing && setSignOpen(false)}
        title="Firmar mi plan"
        footer={
          <>
            <Button data-autofocus className="flex-1" disabled={signing} onClick={() => setSignOpen(false)}>
              Cancelar
            </Button>
            <Button variant="primary" className="flex-1" loading={signing} loadingText="Firmando…" onClick={() => void sign()}>
              Firmar mi plan
            </Button>
          </>
        }
      >
        <p className="t-body text-muted">Desde hoy haré solo lo que está en esta lista. Puedes pausarme o cambiar el plan cuando quieras.</p>
        {signError && (
          <p role="alert" className="mt-3 t-small font-medium text-bloq">
            {signError}
          </p>
        )}
      </Sheet>

      <Footer
        onBack={ctx.goBack}
        onNext={() => void prepare()}
        nextLabel="Firmar mi plan"
        nextDisabled={!valid}
        saving={ctx.saving}
        error={ctx.saveError}
        onRetry={() => void prepare()}
      />
    </>
  );
}

/* ---------------- O7 · ¡Listo! ---------------- */
export function DoneStep() {
  const { app, mandate } = useStore();
  const { go } = useRouter();
  const reduced = useReducedMotion();
  const rules = mandate?.mandate?.rules;
  const scheduled = rules ? rules.obligations.length + rules.support.length + (rules.team?.length ?? 0) : null;
  const figures = [
    { label: "Meta del mes", value: rules ? fmtMinor(rules.expected_monthly_income_minor, "USD") : "—" },
    { label: "Pagos programados", value: scheduled === null ? "—" : String(scheduled) },
    { label: "Próximo corte", value: app?.period.next_cut?.scheduled_local ?? "—" },
  ];
  return (
    <>
      <Confetti />
      <div className="mb-3 flex items-center gap-2 text-auto">
        <CircleCheck size={28} aria-hidden className={reduced ? "" : "anim-pop"} />
        <span className="t-h3">Tu plan está firmado</span>
      </div>
      <dl className="grid gap-3 sm:grid-cols-3">
        {figures.map((f, i) => (
          <div key={f.label} className="anim-rise rounded-md border border-border bg-surface-2 p-3" style={{ animationDelay: `${350 + i * 80}ms` }}>
            <dt className="t-caption text-muted">{f.label}</dt>
            <dd className="money t-amount-lg">{f.value}</dd>
          </div>
        ))}
      </dl>
      <Footer onNext={() => go("/panel")} nextLabel="Ir al Panel" />
    </>
  );
}
