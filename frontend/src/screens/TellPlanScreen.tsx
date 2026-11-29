import { ArrowLeft, CircleAlert, Mic, Pencil, Plus, Sparkles, Square } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../api";
import type { MandateDraft, MandateView, PaymentRow } from "../api/types";
import { Button, IconButton } from "../components/Button";
import { CutNowControls } from "../components/CutNowControls";
import { CutPlanPicker } from "../components/CutPlanPicker";
import { Notice, Skeleton } from "../components/feedback";
import { ConfirmDialog, Sheet } from "../components/Sheet";
import { PageHeader, Screen } from "../components/Shell";
import { useToast } from "../components/Toast";
import { MAX_PLAN_CHARS, LISTENING_TEXT } from "../lib/dictation";
import { customLabel, selectionOfSchedule } from "../lib/cutPlan";
import { fmtMinor, majorToMinor, minorToMajor } from "../lib/format";
import { paymentDetail } from "../lib/onboarding";
import { contactOfRow, contactsOf } from "../lib/onboardingPayments";
import { thresholdCooldownMessage, thresholdLockedUntil, thresholdLockNote } from "../lib/thresholdLock";
import { useRouter } from "../router";
import { useStore } from "../store/AppStore";
import { THRESHOLD_UNSET, THRESHOLD_ZERO, EXAMPLE_PLAN, thresholdState } from "./tell/draftText";
import { EditSheet, type Field } from "./tell/EditSheet";
import { ContactsPanel } from "./onboarding/ContactsStep";
import { PaymentListLine, PaymentSheet } from "./onboarding/PaymentsStep";
import { nothingToSign, unsignedNames, type IssueTarget } from "./tell/signing";
import { useDictation } from "./tell/useDictation";
import {
  EMPTY_FORM,
  draftToForm,
  formIssues,
  formPayments,
  formToRules,
  isPct,
  isPositive,
  isShare,
  missingLabels,
  num,
  paymentIds,
  removePayment,
  rulesToForm,
  upsertPayment,
  type Form,
} from "./tell/model";

const PLACEHOLDER =
  "Ej.: Pago el alquiler el 5 y el celular el 10. Ayudo a mi mamá y a mi hermano hasta 15 %. Ahorro el 30 % de lo que sobre para volver a Rosario.";
const MAX = MAX_PLAN_CHARS;
const MIN = 10;

type Phase = "idle" | "preparing" | "ready" | "failed";
type Target = { type: "cap" | "buffer" | "savings" | "threshold" | "income" };

type Editor = {
  title: string;
  fields: Field[];
  initial: Record<string, string>;
  apply: (v: Record<string, string>) => void;
};

const ed = (e: Editor): Editor => e;
const required = (msg: string) => (v: string) => (v.trim() ? null : msg);
const positive = (msg: string) => (v: string) => (isPositive(v) ? null : msg);

function Suggested() {
  return (
    <span className="ml-2 rounded-full bg-primary-soft px-2 py-0.5 t-caption font-semibold text-primary">Sugerido</span>
  );
}

function Group({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="mb-3 rounded-lg border border-border bg-surface p-4 anim-fade">
      <h3 className="t-h3">{title}</h3>
      {hint && <p className="mb-2 t-small text-muted">{hint}</p>}
      <div className={`space-y-1 ${hint ? "" : "mt-2"}`}>{children}</div>
    </section>
  );
}

const NOTHING_TO_SIGN = "Registra el destino de pago de tus pagos o agrega un apoyo completo para poder firmar.";

function RuleRow({
  main,
  detail,
  suggested,
  empty,
  editLabel,
  onEdit,
}: {
  main: string;
  detail?: string;
  suggested?: boolean;
  empty?: boolean;
  editLabel: string;
  onEdit: () => void;
}) {
  return (
    <div className="flex min-h-12 items-center gap-2">
      <div className="min-w-0 flex-1">
        <div className={`t-small font-medium ${empty ? "text-muted" : ""}`}>
          {main}
          {suggested && <Suggested />}
        </div>
        {detail && <div className="t-caption text-muted">{detail}</div>}
      </div>
      <IconButton label={editLabel} onClick={onEdit}>
        <Pencil size={18} aria-hidden />
      </IconButton>
    </div>
  );
}

/** `embedded`: se muestra dentro de la pestaña Plan cuando aún no hay plan firmado; no hay a dónde regresar ni qué cancelar. */
export function TellPlanScreen({ embedded = false }: { embedded?: boolean } = {}) {
  const { mandate } = useStore();
  if (!mandate)
    return (
      <Screen>
        <Skeleton className="h-24" />
      </Screen>
    );
  // el formulario nace del plan firmado: se monta una sola vez con él y desde ahí lo editado es de la persona
  return <PlanEditor mandate={mandate} embedded={embedded} />;
}

/** Los mismos pasos del asistente, en el mismo orden: contactos, pagos, meta, tope de OK, y reserva y ahorro. */
function PlanEditor({ mandate, embedded }: { mandate: MandateView; embedded: boolean }) {
  const { app, refreshMandate, refreshPlan } = useStore();
  const { go, setDirty } = useRouter();
  const toast = useToast();

  const [text, setText] = useState("");
  const [talk, setTalk] = useState(false);
  const [beloConnected, setBeloConnected] = useState(false);
  const [paying, setPaying] = useState<{ row: PaymentRow | null } | null>(null);
  const [preparedText, setPreparedText] = useState<string | null>(null);
  const [phase, setPhase] = useState<Phase>("idle");
  const [slow, setSlow] = useState(false);
  const [form, setForm] = useState<Form>(() => (mandate.mandate?.rules ? rulesToForm(mandate.mandate.rules) : EMPTY_FORM));
  const firstPayments = useRef(new Set(paymentIds(form)));
  const [formEdited, setFormEdited] = useState(false);
  const [suggested, setSuggested] = useState<Set<string>>(new Set());
  const [warnings, setWarnings] = useState<{ text: string; done: boolean }[]>([]);
  const [missing, setMissing] = useState<string[]>([]);
  const [draftRules, setDraftRules] = useState<MandateDraft["rules"] | null>(null);
  const [target, setTarget] = useState<Target | null>(null);
  const [editOpen, setEditOpen] = useState(false);
  const [signOpen, setSignOpen] = useState(false);
  const [signing, setSigning] = useState(false);
  const [signError, setSignError] = useState<string | null>(null);
  const [confirmRedo, setConfirmRedo] = useState(false);
  const abort = useRef<AbortController | null>(null);
  const formRef = useRef<HTMLDivElement>(null);
  const contacts = useMemo(() => contactsOf(mandate), [mandate]);
  const warningsRef = useRef<HTMLElement>(null);

  // El estado de belo lo informa el mismo documento del asistente (lectura local, no llama a belo).
  useEffect(() => {
    let live = true;
    api
      .getOnboarding()
      .then((v) => live && setBeloConnected(v.belo_connected))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, []);

  const dictation = useDictation({ max: MAX, onText: setText });
  const listening = dictation.listening;

  const dirty = text.trim() !== "" || formEdited;
  useEffect(() => {
    setDirty(dirty);
    return () => setDirty(false);
  }, [dirty, setDirty]);

  useEffect(() => {
    if (phase !== "preparing") return;
    setSlow(false);
    const t = window.setTimeout(() => setSlow(true), 8000);
    return () => window.clearTimeout(t);
  }, [phase]);

  // El tope de OK solo cambia una vez cada 24 h: mientras dura la espera el formulario conserva el firmado y no se edita.
  const lockedUntil = thresholdLockedUntil(mandate, Date.now());
  const signedThreshold = mandate.mandate?.rules.approval_threshold_minor;
  const lockNote = lockedUntil ? thresholdLockNote(lockedUntil, mandate.timezone) : null;
  useEffect(() => {
    if (!lockedUntil || signedThreshold === undefined) return;
    const kept = String(minorToMajor(signedThreshold)).replace(".", ",");
    setForm((f) => (f.threshold === kept ? f : { ...f, threshold: kept }));
    setSuggested((s) => {
      if (!s.has("threshold")) return s;
      const n = new Set(s);
      n.delete("threshold");
      return n;
    });
  }, [lockedUntil, signedThreshold, form.threshold, suggested]);

  const issues = useMemo(() => formIssues(form), [form]);
  const pendingReview = warnings.some((w) => !w.done);
  const canSign = dirty && formEdited && issues.length === 0 && !pendingReview && phase !== "preparing";
  // Con el formulario ya armado y la firma apagada, la pantalla dice qué falta y lleva al campo.
  const blockers = formEdited && phase !== "preparing" && !canSign ? issues : [];
  const unsigned = useMemo(
    () => unsignedNames(form, (s) => mandate.beneficiaries.find((b) => b.id === s.beneficiary_id)?.display_name),
    [form, mandate],
  );
  // Con pagos pero ninguno con destino (ni equipo ni apoyo completo) el botón dice por qué no hay qué firmar.
  const emptyPlan = formEdited && phase !== "preparing" && form.obligations.length > 0 && nothingToSign(form);
  const tooLong = text.length > MAX;
  const canPrepare = text.trim().length >= MIN && !tooLong && phase !== "preparing" && !listening;
  const textChanged = preparedText !== null && text !== preparedText && (phase === "ready" || phase === "failed");

  const edit = useCallback((t: Target) => {
    setTarget(t);
    setEditOpen(true);
  }, []);
  const patch = (f: (x: Form) => Form, mark?: string) => {
    setForm(f);
    setFormEdited(true);
    if (mark)
      setSuggested((s) => {
        const n = new Set(s);
        n.delete(mark);
        return n;
      });
  };

  async function prepare() {
    const ctl = new AbortController();
    abort.current = ctl;
    setPhase("preparing");
    setPreparedText(text);
    try {
      const draft = await api.draftMandate(text, ctl.signal);
      const { form: f, suggested: s } = draftToForm(draft, mandate);
      setForm(f);
      setSuggested(s);
      setWarnings(draft.warnings.map((w) => ({ text: w, done: false })));
      setMissing(missingLabels(draft.missing));
      setDraftRules(draft.rules);
      setFormEdited(true);
      setPhase("ready");
      setTalk(false);
      requestAnimationFrame(() => formRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
    } catch (e) {
      if ((e as Error).name === "AbortError") {
        setPhase(preparedText === null ? "idle" : "ready");
        return;
      }
      // Cualquier falla de la IA (503, red, endpoint ausente) deja el formulario como estaba, editable.
      setSuggested(new Set());
      setWarnings([]);
      setMissing([]);
      setDraftRules(null);
      setPhase("failed");
    }
  }

  function requestPrepare() {
    if (formEdited && phase !== "idle") setConfirmRedo(true);
    else void prepare();
  }

  async function sign() {
    setSigning(true);
    setSignError(null);
    try {
      const rules = formToRules(form, mandate.mandate?.rules ?? null, draftRules);
      await api.saveMandate({
        base_version: mandate.mandate?.version ?? 0,
        rules,
        acknowledged_warnings: [
          ...warnings.filter((w) => w.done).map((w) => w.text),
          // el orden lo eligió la persona en el editor de reparto: reordenar ya es la confirmación que pide el servidor
          ...(rules.priority_order.indexOf("support") < rules.priority_order.indexOf("obligations") ? ["SUPPORT_BEFORE_OBLIGATIONS"] : []),
        ],
      });
      setDirty(false);
      await refreshPlan();
      toast(
        unsigned.length
          ? `Plan firmado sin: ${unsigned.join(", ")}. Rige desde tu próximo ingreso.`
          : "Plan firmado. Rige desde tu próximo ingreso.",
      );
      setSignOpen(false);
      go("/plan");
      if (embedded) window.scrollTo(0, 0);
    } catch (e) {
      const cooldown = e instanceof ApiError ? thresholdCooldownMessage(e.code, e.details, mandate.timezone) : null;
      if (cooldown) void refreshMandate();     // la vista de la espera pudo quedar vieja: se recarga y el campo se bloquea
      setSignError(
        cooldown ??
          (e instanceof ApiError && e.code === "MANDATE_VERSION_CONFLICT"
            ? "Tu plan cambió mientras lo editabas. Vuelve a Plan para ver la versión vigente."
            : e instanceof ApiError && e.code === "MANDATE_INVALID"
              ? mandateInvalidMessage(e.details)
              : "No pude firmar ahora. Tu plan sigue igual y no se movió nada de tu dinero."),
      );
    } finally {
      setSigning(false);
    }
  }

  /* --- descripción de la ventana de edición según el objetivo --- */
  const editor = useMemo<Editor | null>(() => {
    if (!target) return null;
        if (target.type === "cap")
      return ed({
        title: "Tope de apoyo",
        fields: [{ name: "capPct", label: "Porcentaje de tu ingreso (1 a 100)", kind: "text", inputMode: "decimal", validate: (v: string) => (isPct(v) ? null : "Escribe un porcentaje entre 1 y 100.") } as Field],
        initial: { capPct: form.capPct },
        apply: (v: Record<string, string>) => patch((f) => ({ ...f, capPct: v.capPct }), "cap"),
      });
    if (target.type === "buffer")
      return ed({
        title: "Reserva",
        fields: [{ name: "buffer", label: "Cuánto se queda en tu cuenta (USD)", kind: "text", inputMode: "decimal", validate: positive("Escribe un monto mayor que cero.") } as Field],
        initial: { buffer: form.buffer },
        apply: (v: Record<string, string>) => patch((f) => ({ ...f, buffer: v.buffer }), "buffer"),
      });
    if (target.type === "income")
      return ed({
        title: "Meta de ingresos",
        fields: [{ name: "income", label: "Lo que esperas cobrar este mes (USD)", kind: "text", inputMode: "decimal", validate: positive("Escribe un monto mayor que cero.") } as Field],
        initial: { income: form.income },
        apply: (v: Record<string, string>) => patch((f) => ({ ...f, income: v.income }), "income"),
      });
    if (target.type === "threshold")
      return ed({
        title: "Tope de OK",
        fields: [
          {
            name: "threshold",
            label: "Pedir OK sobre (USD)",
            kind: "text",
            inputMode: "decimal",
            validate: positive("Escribe un monto mayor que cero."),
            disabled: lockedUntil !== null,
            hint: lockNote ?? undefined,
          } as Field,
        ],
        initial: { threshold: form.threshold },
        apply: (v: Record<string, string>) => patch((f) => ({ ...f, threshold: v.threshold }), "threshold"),
      });
    return ed({
      title: "Ahorro",
      fields: [
        { name: "goalName", label: "Nombre de la meta", kind: "text", validate: required("Ponle un nombre a tu meta.") },
        { name: "goalTarget", label: "Meta (USD)", kind: "text", inputMode: "decimal", validate: positive("Escribe un monto mayor que cero.") },
        { name: "surplusPct", label: "Porcentaje de lo que sobre (0 a 100)", kind: "text", inputMode: "decimal", validate: (v: string) => (isShare(v) ? null : "Escribe un porcentaje entre 0 y 100.") },
      ] as Field[],
      initial: { goalName: form.goalName, goalTarget: form.goalTarget, surplusPct: form.surplusPct },
      apply: (v: Record<string, string>) =>
        patch((f) => ({ ...f, goalName: v.goalName, goalTarget: v.goalTarget, surplusPct: v.surplusPct }), "savings"),
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target, form, lockedUntil, lockNote]);

  const targetKey = target ? `${target.type}-${editOpen ? "o" : "c"}` : "none";
  const preparing = phase === "preparing";
  const money = (amount: string, cur: string) => (isPositive(amount) ? fmtMinor(majorToMinor(num(amount)), cur) : "sin definir");
  const payments = useMemo(() => formPayments(form), [form]);

  const fix = (t: IssueTarget | null) => {
    if (!t) return;
    if ("id" in t) {
      const item = payments.find((p) => p.row.id === t.id);
      if (item) setPaying({ row: item.row });
      return;
    }
    edit(t);
  };

  // «Reserva» es una cifra y, si se puede, qué parte de la meta es (lo que el asistente calcula: 10 %).
  const bufferShare = isPositive(form.buffer) && isPositive(form.income) ? Math.round((num(form.buffer) / num(form.income)) * 100) : null;
  const surplus = isShare(form.surplusPct) ? num(form.surplusPct) : null;
  const cuts = form.cuts ?? selectionOfSchedule(null);

  const footer = (
    <div>
      {blockers.length > 0 && (
        <div className="mb-2 max-h-36 overflow-y-auto">
          <p className="t-small font-semibold">Para firmar:</p>
          <ul className="mt-1 space-y-1">
            {blockers.map((i) => (
              <li key={i.text}>
                <button
                  type="button"
                  disabled={!i.target}
                  onClick={() => fix(i.target)}
                  className="w-full rounded-md border border-border-strong bg-surface px-3 py-1.5 text-left t-small hover:bg-surface-2 disabled:border-transparent disabled:px-0"
                >
                  {i.text}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {pendingReview && formEdited && phase !== "preparing" && (
        <button
          type="button"
          onClick={() => warningsRef.current?.scrollIntoView({ behavior: "smooth", block: "center" })}
          className="mb-2 w-full rounded-md border border-border-strong bg-surface px-3 py-1.5 text-left t-small hover:bg-surface-2"
        >
          Lee «Revisa esto» y toca «Entendido» en cada aviso
        </button>
      )}
      {unsigned.length > 0 && formEdited && phase !== "preparing" && (
        <p role="status" className="mb-2 t-small font-medium">
          Se firmará sin: {unsigned.join(", ")}.
        </p>
      )}
      <div className={`flex items-center gap-3 ${embedded ? "justify-end" : "justify-between"}`}>
        {!embedded && <Button onClick={() => go("/plan")}>Cancelar</Button>}
        <Button
          variant="primary"
          disabled={!canSign}
          title={emptyPlan ? NOTHING_TO_SIGN : undefined}
          onClick={() => { setSignError(null); setSignOpen(true); }}
        >
          {emptyPlan ? "Nada que firmar aún" : "Firmar mi plan"}
        </Button>
      </div>
    </div>
  );

  return (
    <Screen footer={footer}>
      {embedded ? (
        <PageHeader title="Tu plan" subtitle={`Hola, ${app?.persona.display_name.split(" ")[0] ?? ""}`} />
      ) : (
        <PageHeader
          title="Cambiar tu plan"
          actions={
            <Button compact icon={<ArrowLeft size={16} aria-hidden />} onClick={() => go("/plan")}>
              Regresar
            </Button>
          }
        />
      )}

      {/* Contárselo con tus palabras: acción secundaria, el plan se arma abajo igual que en el asistente */}
      <div className="mb-3">
        <Button
          compact
          icon={<Mic size={16} aria-hidden />}
          aria-expanded={talk}
          aria-controls="plan-talk"
          onClick={() => setTalk((t) => !t)}
        >
          Contárselo con mis palabras
        </Button>
      </div>
      {talk && (
        <section id="plan-talk" className="mb-4 rounded-lg border border-border bg-surface p-4 anim-fade">
          <label htmlFor="plan-text" className="mb-1 block t-small font-semibold">
            Tu plan en tus palabras
          </label>
          <textarea
            id="plan-text"
            rows={5}
            value={text}
            readOnly={preparing || listening}
            placeholder={PLACEHOLDER}
            onChange={(e) => setText(e.target.value)}
            aria-invalid={tooLong || undefined}
            aria-describedby="plan-text-help"
            className="w-full resize-none rounded-md border border-border-strong bg-surface p-3 t-body placeholder:text-faint read-only:bg-surface-2"
          />
          <div id="plan-text-help" className="mt-1 flex items-start justify-between gap-3 t-small text-muted">
            <span>
              {tooLong ? (
                <span role="alert" className="font-medium text-bloq">
                  Es muy largo. Resúmelo a {MAX} caracteres.
                </span>
              ) : (
                "Escríbelo como se lo dirías a alguien."
              )}
            </span>
            <span className="money shrink-0">
              {text.length}/{MAX}
            </span>
          </div>

          <div className="mt-3 flex flex-wrap gap-2">
            <Button
              compact
              variant={listening ? "primary" : "secondary"}
              icon={listening ? <Square size={16} aria-hidden /> : <Mic size={16} aria-hidden />}
              aria-label={listening ? "Detener el dictado" : "Dictar mi plan con el micrófono"}
              aria-expanded={dictation.supported ? undefined : dictation.help !== null}
              disabled={preparing}
              onClick={() => dictation.toggle(text)}
            >
              {listening ? "Detener" : "Dictar mi plan"}
            </Button>
            <Button compact icon={<Sparkles size={16} aria-hidden />} disabled={preparing || listening} onClick={() => setText(EXAMPLE_PLAN)}>
              Usar ejemplo de Lucía
            </Button>
          </div>
          {/* Región viva: el lector de pantalla anuncia «Escuchando…», el tope y la ayuda sin que se mueva el foco. */}
          <div role="status" aria-live="polite" className="mt-2 t-small text-muted empty:hidden">
            {listening ? LISTENING_TEXT : (dictation.notice ?? dictation.help)}
          </div>
          {dictation.error && (
            <p role="alert" className="mt-2 t-small font-medium text-bloq">
              {dictation.error}
            </p>
          )}
          <Button
            full
            variant="secondary"
            className="mt-3"
            loading={preparing}
            loadingText="Preparando…"
            disabled={!canPrepare}
            onClick={requestPrepare}
          >
            Preparar mi plan
          </Button>
          {preparing && slow && (
            <div className="mt-2 flex items-center justify-between gap-3 t-small text-muted" role="status">
              <span>Está tardando más de lo normal.</span>
              <Button compact onClick={() => abort.current?.abort()}>
                Cancelar
              </Button>
            </div>
          )}
        </section>
      )}
      {textChanged && !preparing && (
        <div className="mb-3">
          <Notice
            icon={Sparkles}
            tone="neutral"
            role="status"
            action={
              <Button compact onClick={requestPrepare} disabled={!canPrepare}>
                Preparar de nuevo
              </Button>
            }
          >
            Cambiaste el texto. ¿Preparar de nuevo?
          </Notice>
        </div>
      )}

      {phase === "failed" && (
        <div className="mb-3">
          <Notice icon={CircleAlert} role="status">
            No pude leer tu texto. Tu plan sigue como estaba: complétalo tú aquí abajo.
          </Notice>
        </div>
      )}

      <div ref={formRef} className="scroll-mt-4">
        {preparing ? (
          <div className="space-y-3" aria-busy="true" aria-label="Preparando tu plan">
            {[0, 1, 2].map((n) => (
              <Skeleton key={n} className="h-24" />
            ))}
          </div>
        ) : (
          <div key={phase === "ready" ? "ready" : "base"} className="anim-fade">
            {missing.length > 0 && (
              <div className="mb-3">
                <Notice icon={CircleAlert}>Falta completar: {missing.join(", ")}.</Notice>
              </div>
            )}

            <Group title="Tus contactos">
              <ContactsPanel connected={beloConnected} payments={payments.map((p) => p.row)} />
            </Group>

            <Group title="Tus pagos">
              {payments.length === 0 ? (
                <p className="t-small text-muted">Aún no hay pagos. Agrega el primero.</p>
              ) : (
                <ul className="divide-y divide-border">
                  {payments.map(({ row, pending, fallbackName }) => (
                    <PaymentListLine
                      key={row.id}
                      name={contactOfRow(contacts, row)?.name ?? fallbackName}
                      kind={row.kind}
                      when={paymentDetail(row)}
                      amount={row.amount_minor > 0 ? fmtMinor(row.amount_minor, row.currency) : "Sin monto"}
                      problem={pending}
                      fresh={!firstPayments.current.has(row.id)}
                      onEdit={() => setPaying({ row })}
                      onRemove={() => patch((f) => removePayment(f, row.id))}
                    />
                  ))}
                </ul>
              )}
              <Button compact className="mt-2" icon={<Plus size={16} aria-hidden />} onClick={() => setPaying({ row: null })}>
                Nuevo pago
              </Button>
              <RuleRow
                main={isPct(form.capPct) ? `Tope de apoyo: ${form.capPct} % de tu ingreso` : "Tope de apoyo: sin definir"}
                empty={!isPct(form.capPct)}
                suggested={suggested.has("cap")}
                editLabel="Editar tope de apoyo"
                onEdit={() => edit({ type: "cap" })}
              />
            </Group>

            <Group title="Meta de ingresos">
              <RuleRow
                main={isPositive(form.income) ? `Esperas cobrar ${money(form.income, "USD")} este mes` : "Meta de ingresos: sin definir"}
                empty={!isPositive(form.income)}
                suggested={suggested.has("income")}
                editLabel="Editar meta de ingresos"
                onEdit={() => edit({ type: "income" })}
              />
            </Group>

            <Group title="Tope de OK">
              <RuleRow
                main={
                  isPositive(form.threshold)
                    ? `Pedir OK sobre ${money(form.threshold, "USD")}`
                    : thresholdState(form.threshold) === "zero"
                      ? THRESHOLD_ZERO
                      : THRESHOLD_UNSET
                }
                empty={!isPositive(form.threshold)}
                suggested={suggested.has("threshold")}
                detail={lockNote ?? undefined}
                editLabel={lockNote ? "Ver tope de OK" : "Editar tope de OK"}
                onEdit={() => edit({ type: "threshold" })}
              />
            </Group>

            <CutPlanPicker
              card
              choice={cuts.choice}
              day={cuts.day}
              time={cuts.time}
              customLabel={cuts.custom ? customLabel(cuts) : undefined}
              onChoice={(choice) => patch((f) => ({ ...f, cuts: { ...cuts, choice } }))}
              onDay={(day) => patch((f) => ({ ...f, cuts: { ...cuts, day } }))}
              onTime={(time) => patch((f) => ({ ...f, cuts: { ...cuts, time } }))}
              footer={embedded ? undefined : <CutNowControls />}
            />

            <Group title="Reserva y ahorro">
              <RuleRow
                main={isPositive(form.buffer) ? `Reserva: ${money(form.buffer, "USD")}` : "Reserva: sin definir"}
                detail={`Lo que Elo deja guardado para imprevistos: en cada corte repone tu reserva hasta ese monto${
                  bufferShare !== null ? ` (hoy, ${bufferShare} % de tu meta)` : ""
                }.`}
                empty={!isPositive(form.buffer)}
                suggested={suggested.has("buffer")}
                editLabel="Editar reserva"
                onEdit={() => edit({ type: "buffer" })}
              />
              <RuleRow
                main={form.goalName ? `Ahorro: ${surplus ?? "—"} % de lo que sobre → ${form.goalName}` : "Ahorro: sin definir"}
                detail={
                  form.goalName
                    ? `${
                        surplus === 0
                          ? "Hoy no aparta nada: lo que sobra se queda en tu cuenta."
                          : `De lo que sobre después de pagar todo, Elo manda el ${surplus} % a tu alcancía «${form.goalName}».`
                      }${isPositive(form.goalTarget) ? ` Objetivo de la alcancía: ${money(form.goalTarget, "USD")}.` : ""}`
                    : undefined
                }
                empty={!form.goalName}
                suggested={suggested.has("savings")}
                editLabel="Editar ahorro"
                onEdit={() => edit({ type: "savings" })}
              />
            </Group>

            {warnings.length > 0 && (
              <section ref={warningsRef} className="mb-3 space-y-2">
                <h3 className="t-h3">Revisa esto</h3>
                {warnings.map((w, n) =>
                  w.done ? null : (
                    <Notice
                      key={w.text}
                      icon={CircleAlert}
                      action={
                        <Button
                          compact
                          onClick={() => setWarnings((ws) => ws.map((x, i) => (i === n ? { ...x, done: true } : x)))}
                        >
                          Entendido
                        </Button>
                      }
                    >
                      {w.text}
                    </Notice>
                  ),
                )}
              </section>
            )}
          </div>
        )}
      </div>

      {editor && (
        <EditSheet
          key={targetKey}
          open={editOpen}
          title={editor.title}
          fields={editor.fields}
          initial={editor.initial}
          onClose={() => setEditOpen(false)}
          onSave={(v) => {
            editor.apply(v);
            setEditOpen(false);
          }}
        />
      )}
      <PaymentSheet
        key={paying?.row?.id ?? (paying ? "nuevo" : "cerrado")}
        open={paying !== null}
        row={paying?.row ?? null}
        contacts={contacts}
        taken={paymentIds(form)}
        error={null}
        saving={false}
        onClose={() => setPaying(null)}
        onSave={(next) => {
          patch((f) => upsertPayment(f, next, contactOfRow(contacts, next)?.name ?? "Pago"));
          setPaying(null);
        }}
      />

      <Sheet
        open={signOpen}
        onClose={() => !signing && setSignOpen(false)}
        title="Firmar mi plan"
        footer={
          <>
            <Button data-autofocus className="flex-1" disabled={signing} onClick={() => setSignOpen(false)}>
              Cancelar
            </Button>
            <Button variant="primary" className="flex-1" loading={signing} loadingText="Firmando…" onClick={sign}>
              Firmar mi plan
            </Button>
          </>
        }
      >
        <p className="t-body text-muted">
          Desde hoy haré solo lo que está en esta lista. Puedes pausarme o cambiar el plan cuando quieras.
        </p>
        {unsigned.length > 0 && (
          <p className="mt-3 t-body font-medium">
            Se firmará sin: {unsigned.join(", ")}. Eso no se firma ni se envía hasta que lo completes (registra el destino de pago o a la persona).
          </p>
        )}
        {signError && (
          <p role="alert" className="mt-3 t-small font-medium text-bloq">
            {signError}
          </p>
        )}
      </Sheet>

      <ConfirmDialog
        open={confirmRedo}
        title="¿Descartar cambios?"
        text="Preparar de nuevo reemplaza lo que ya editaste en el formulario."
        safeLabel="Seguir editando"
        confirmLabel="Descartar cambios"
        onSafe={() => setConfirmRedo(false)}
        onConfirm={() => {
          setConfirmRedo(false);
          void prepare();
        }}
      />
    </Screen>
  );
}

/** Qué arreglar, en palabras, según el primer motivo con que el servidor rechazó la firma. */
const ISSUE_TEXT: Record<string, string> = {
  UNREGISTERED_DESTINATION: "Un pago va a una cuenta que ya no está registrada. Edita ese pago y elige la cuenta del contacto.",
  UNKNOWN_BENEFICIARY: "Un pago es para un contacto que ya no existe. Quita ese pago o elige otro contacto.",
  DESTINATION_BENEFICIARY_MISMATCH: "Un pago usa la cuenta de otro contacto. Edita ese pago y elige la cuenta correcta.",
  OBLIGATION_DESTINATION_KIND: "Un pago propio va a un tipo de cuenta que no sirve para pagos. Edita ese pago.",
  SUPPORT_BENEFICIARY_IS_TEAM: "Un apoyo va a alguien de tu equipo. Para el equipo usa un pago de tipo equipo.",
  TEAM_BENEFICIARY_NOT_COLLABORATOR: "Un pago de equipo va a alguien que no es colaborador. Cambia el tipo del pago.",
  DUPLICATE_KEY: "Hay dos pagos repetidos. Quita uno.",
  SUPPORT_BEFORE_OBLIGATIONS: "El orden pone el apoyo antes que tus pagos. Vuelve a guardar el orden de reparto.",
};

export function mandateInvalidMessage(details?: { path: string; code: string }[]): string {
  const first = details?.find((d) => ISSUE_TEXT[d.code]);
  return first ? ISSUE_TEXT[first.code] : "Hay algo en el plan que no puedo firmar. Revisa tus pagos y vuelve a intentar.";
}
