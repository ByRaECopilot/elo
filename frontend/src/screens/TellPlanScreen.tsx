import { ArrowLeft, CircleAlert, Mic, Pencil, Plus, Sparkles, Square, Trash2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../api";
import type { MandateDraft } from "../api/types";
import { Button, IconButton } from "../components/Button";
import { Notice, Skeleton } from "../components/feedback";
import { ConfirmDialog, Sheet } from "../components/Sheet";
import { PageHeader, Screen } from "../components/Shell";
import { useToast } from "../components/Toast";
import { MAX_PLAN_CHARS, LISTENING_TEXT } from "../lib/dictation";
import { fmtMinor, majorToMinor } from "../lib/format";
import { TEAM_PURPOSE, isTeamRole } from "../lib/team";
import { useRouter } from "../router";
import { useStore } from "../store/AppStore";
import { EXAMPLE_PLAN, THRESHOLD_UNSET, THRESHOLD_ZERO, supportTitle, thresholdState } from "./tell/draftText";
import { EditSheet, type Field } from "./tell/EditSheet";
import { RegisterSheet, type RegisterKind } from "./tell/Register";
import { obligationPendingReason, supportPendingReason, nothingToSign, unsignedNames, type IssueTarget } from "./tell/signing";
import { useDictation } from "./tell/useDictation";
import {
  EMPTY_FORM,
  draftToForm,
  formIssues,
  formToRules,
  isDay,
  isPct,
  isPositive,
  missingLabels,
  newId,
  num,
  type Form,
} from "./tell/model";

const PLACEHOLDER =
  "Ej.: Pago el alquiler el 5 y el celular el 10. Ayudo a mi mamá y a mi hermano hasta 15 %. Ahorro el 30 % de lo que sobre para volver a Rosario.";
const MAX = MAX_PLAN_CHARS;
const MIN = 10;

type Phase = "idle" | "preparing" | "ready" | "failed";
type Target =
  | { type: "obl"; id: string | null }
  | { type: "sup"; id: string | null }
  | { type: "team"; id: string | null }
  | { type: "cap" | "buffer" | "savings" | "threshold" };

type Editor = {
  title: string;
  fields: Field[];
  initial: Record<string, string>;
  apply: (v: Record<string, string>) => void;
};

const ed = (e: Editor): Editor => e;
const required = (msg: string) => (v: string) => (v.trim() ? null : msg);
const positive = (msg: string) => (v: string) => (isPositive(v) ? null : msg);
const CURRENCIES = [
  { value: "PEN", label: "Soles (S/)" },
  { value: "ARS", label: "Pesos argentinos (ARS)" },
  { value: "USD", label: "Dólares (USD)" },
];

function Suggested() {
  return (
    <span className="ml-2 rounded-full bg-primary-soft px-2 py-0.5 t-caption font-semibold text-primary">Sugerido</span>
  );
}

function Group({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="mb-3 rounded-lg border border-border bg-surface p-4 anim-fade">
      <h3 className="t-h3 mb-2">{title}</h3>
      <div className="space-y-1">{children}</div>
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
  onRemove,
  removeLabel,
}: {
  main: string;
  detail?: string;
  suggested?: boolean;
  empty?: boolean;
  editLabel: string;
  onEdit: () => void;
  onRemove?: () => void;
  removeLabel?: string;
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
      {onRemove && (
        <IconButton label={removeLabel ?? "Quitar"} onClick={onRemove}>
          <Trash2 size={18} aria-hidden />
        </IconButton>
      )}
    </div>
  );
}

export function TellPlanScreen() {
  const { mandate, refreshMandate, refreshState } = useStore();
  const { go, setDirty } = useRouter();
  const toast = useToast();

  const [text, setText] = useState("");
  const [preparedText, setPreparedText] = useState<string | null>(null);
  const [phase, setPhase] = useState<Phase>("idle");
  const [slow, setSlow] = useState(false);
  const [form, setForm] = useState<Form>(EMPTY_FORM);
  const [formEdited, setFormEdited] = useState(false);
  const [suggested, setSuggested] = useState<Set<string>>(new Set());
  const [warnings, setWarnings] = useState<{ text: string; done: boolean }[]>([]);
  const [missing, setMissing] = useState<string[]>([]);
  const [draftRules, setDraftRules] = useState<MandateDraft["rules"] | null>(null);
  const [target, setTarget] = useState<Target | null>(null);
  const [editOpen, setEditOpen] = useState(false);
  const [register, setRegister] = useState<RegisterKind | null>(null);
  const [signOpen, setSignOpen] = useState(false);
  const [signing, setSigning] = useState(false);
  const [signError, setSignError] = useState<string | null>(null);
  const [confirmRedo, setConfirmRedo] = useState(false);
  const abort = useRef<AbortController | null>(null);
  const formRef = useRef<HTMLDivElement>(null);
  const warningsRef = useRef<HTMLElement>(null);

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

  const issues = useMemo(() => formIssues(form), [form]);
  const pendingReview = warnings.some((w) => !w.done);
  const canSign = dirty && formEdited && issues.length === 0 && !pendingReview && phase !== "preparing";
  // Con el formulario ya armado y la firma apagada, la pantalla dice qué falta y lleva al campo.
  const blockers = formEdited && phase !== "preparing" && !canSign ? issues : [];
  const unsigned = useMemo(
    () => unsignedNames(form, (s) => mandate?.beneficiaries.find((b) => b.id === s.beneficiary_id)?.display_name),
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
    if (!mandate) return;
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
      requestAnimationFrame(() => formRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
    } catch (e) {
      if ((e as Error).name === "AbortError") {
        setPhase(preparedText === null ? "idle" : "ready");
        return;
      }
      // Cualquier falla de la IA (503, red, endpoint ausente) deja el formulario vacío y editable.
      setForm(EMPTY_FORM);
      setSuggested(new Set());
      setWarnings([]);
      setMissing([]);
      setDraftRules(null);
      setFormEdited(false);
      setPhase("failed");
    }
  }

  function requestPrepare() {
    if (formEdited && phase !== "idle") setConfirmRedo(true);
    else void prepare();
  }

  async function sign() {
    if (!mandate) return;
    setSigning(true);
    setSignError(null);
    try {
      const rules = formToRules(form, mandate.mandate?.rules ?? null, draftRules);
      await api.saveMandate({
        base_version: mandate.mandate?.version ?? 0,
        rules,
        acknowledged_warnings: warnings.filter((w) => w.done).map((w) => w.text),
      });
      setDirty(false);
      await Promise.all([refreshMandate(), refreshState()]);
      toast(
        unsigned.length
          ? `Plan firmado sin: ${unsigned.join(", ")}. Rige desde tu próximo ingreso.`
          : "Plan firmado. Rige desde tu próximo ingreso.",
      );
      setSignOpen(false);
      go("/plan");
    } catch (e) {
      setSignError(
        e instanceof ApiError && e.code === "MANDATE_VERSION_CONFLICT"
          ? "Tu plan cambió mientras lo editabas. Vuelve a Plan para ver la versión vigente."
          : e instanceof ApiError && e.code === "MANDATE_INVALID"
            ? "Hay algo en el plan que no puedo firmar. Revísalo y vuelve a intentar."
            : "No pude firmar ahora. Tu plan sigue igual y no se movió nada de tu dinero.",
      );
    } finally {
      setSigning(false);
    }
  }

  /* --- descripción de la ventana de edición según el objetivo --- */
  const editor = useMemo<Editor | null>(() => {
    if (!target || !mandate) return null;
    const beneficiaries = mandate.beneficiaries;
    if (target.type === "obl") {
      const row = form.obligations.find((o) => o.id === target.id);
      const dests = mandate.own_destinations.filter((d) => d.kind !== "own_goal");
      const fields: Field[] = [
        { name: "label", label: "Qué pagas", kind: "text", validate: required("Escribe qué pagas.") },
        {
          name: "due_day",
          label: "Día del mes (1 a 28)",
          kind: "text",
          inputMode: "numeric",
          validate: (v) => (isDay(v) ? null : "Elige un día entre 1 y 28."),
        },
        { name: "amount", label: "Monto", kind: "text", inputMode: "decimal", validate: positive("Escribe un monto mayor que cero.") },
        { name: "currency", label: "Moneda en que se paga", kind: "select", options: CURRENCIES, validate: required("Elige la moneda.") },
        {
          name: "destination_id",
          label: "Destino registrado",
          kind: "select",
          options: dests.map((d) => ({ value: d.id, label: d.label })),
          validate: required("Elige un destino que ya hayas registrado."),
        },
      ];
      return ed({
        title: row ? `Editar ${row.label || "pago"}` : "Nuevo pago",
        fields,
        initial: row
          ? { label: row.label, due_day: row.due_day, amount: row.amount, currency: row.currency, destination_id: row.destination_id }
          : { label: "", due_day: "", amount: "", currency: "PEN", destination_id: "" },
        apply: (v: Record<string, string>) =>
          patch(
            (f) => {
              const next = {
                id: row?.id ?? newId("obl"),
                key: row?.key ?? newId("pay"),
                label: v.label,
                due_day: v.due_day,
                amount: v.amount,
                currency: v.currency as "PEN" | "ARS" | "USD",
                destination_id: v.destination_id,
              };
              return {
                ...f,
                obligations: row ? f.obligations.map((o) => (o.id === row.id ? next : o)) : [...f.obligations, next],
              };
            },
            row?.id,
          ),
      });
    }
    if (target.type === "team") {
      const row = form.team.find((t) => t.id === target.id);
      const fields: Field[] = [
        {
          name: "beneficiary_id",
          label: "Colaborador registrado",
          kind: "select",
          options: beneficiaries.filter((b) => isTeamRole(b.relationship)).map((b) => ({ value: b.id, label: b.display_name })),
          validate: required("Elige a un colaborador que ya hayas registrado."),
        },
        {
          name: "project",
          label: "Se le paga cuando cobras (nombre del proyecto o del pagador)",
          kind: "text",
          validate: required("Escribe el proyecto o el pagador, por ejemplo «Proyecto con agencia»."),
        },
        { name: "amount", label: "Monto", kind: "text", inputMode: "decimal", validate: positive("Escribe un monto mayor que cero.") },
        { name: "currency", label: "Moneda que recibe", kind: "select", options: CURRENCIES, validate: required("Elige la moneda.") },
      ];
      return ed({
        title: row ? "Editar pago al equipo" : "Nuevo pago al equipo",
        fields,
        initial: row
          ? { beneficiary_id: row.beneficiary_id, project: row.project, amount: row.amount, currency: row.currency }
          : { beneficiary_id: "", project: "", amount: "", currency: "USD" },
        apply: (v: Record<string, string>) =>
          patch(
            (f) => {
              const ben = beneficiaries.find((b) => b.id === v.beneficiary_id);
              const next = {
                id: row?.id ?? newId("team"),
                beneficiary_id: v.beneficiary_id,
                project: v.project,
                amount: v.amount,
                currency: v.currency as "PEN" | "ARS" | "USD",
                destination_id: ben?.destinations[0]?.id ?? "",
              };
              return { ...f, team: row ? f.team.map((t) => (t.id === row.id ? next : t)) : [...f.team, next] };
            },
            row?.id,
          ),
      });
    }
    if (target.type === "sup") {
      const row = form.support.find((s) => s.id === target.id);
      const fields: Field[] = [
        {
          name: "beneficiary_id",
          label: row?.hint_name && !row.beneficiary_id ? `Persona registrada (escribiste «${row.hint_name}»)` : "Persona registrada",
          kind: "select",
          options: beneficiaries
            .filter((b) => !isTeamRole(b.relationship))
            .map((b) => ({ value: b.id, label: `${b.display_name} (${b.relationship})` })),
          validate: required("Elige a alguien que ya hayas registrado."),
        },
        { name: "purpose", label: "Para qué", kind: "text", validate: required("Escribe para qué es el apoyo.") },
        { name: "amount", label: "Monto", kind: "text", inputMode: "decimal", validate: positive("Escribe un monto mayor que cero.") },
        { name: "currency", label: "Moneda que recibe", kind: "select", options: CURRENCIES, validate: required("Elige la moneda.") },
      ];
      return ed({
        title: row ? "Editar apoyo" : "Nuevo apoyo",
        fields,
        initial: row
          ? { beneficiary_id: row.beneficiary_id, purpose: row.purpose, amount: row.amount, currency: row.currency }
          : { beneficiary_id: "", purpose: "", amount: "", currency: "ARS" },
        apply: (v: Record<string, string>) =>
          patch(
            (f) => {
              const ben = beneficiaries.find((b) => b.id === v.beneficiary_id);
              const next = {
                id: row?.id ?? newId("sup"),
                beneficiary_id: v.beneficiary_id,
                purpose: v.purpose,
                amount: v.amount,
                currency: v.currency as "PEN" | "ARS" | "USD",
                destination_id: ben?.destinations[0]?.id ?? "",
              };
              return { ...f, support: row ? f.support.map((s) => (s.id === row.id ? next : s)) : [...f.support, next] };
            },
            row?.id,
          ),
      });
    }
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
    if (target.type === "threshold")
      return ed({
        title: "Umbral de OK",
        fields: [{ name: "threshold", label: "Pedir OK sobre (USD)", kind: "text", inputMode: "decimal", validate: positive("Escribe un monto mayor que cero.") } as Field],
        initial: { threshold: form.threshold },
        apply: (v: Record<string, string>) => patch((f) => ({ ...f, threshold: v.threshold }), "threshold"),
      });
    return ed({
      title: "Ahorro",
      fields: [
        { name: "goalName", label: "Nombre de la meta", kind: "text", validate: required("Ponle un nombre a tu meta.") },
        { name: "goalTarget", label: "Meta (USD)", kind: "text", inputMode: "decimal", validate: positive("Escribe un monto mayor que cero.") },
        { name: "surplusPct", label: "Porcentaje de lo que sobre (1 a 100)", kind: "text", inputMode: "decimal", validate: (v: string) => (isPct(v) ? null : "Escribe un porcentaje entre 1 y 100.") },
      ] as Field[],
      initial: { goalName: form.goalName, goalTarget: form.goalTarget, surplusPct: form.surplusPct },
      apply: (v: Record<string, string>) =>
        patch((f) => ({ ...f, goalName: v.goalName, goalTarget: v.goalTarget, surplusPct: v.surplusPct }), "savings"),
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target, form, mandate]);

  const targetKey = target ? `${target.type}-${"id" in target ? (target.id ?? "nuevo") : ""}-${editOpen ? "o" : "c"}` : "none";
  const preparing = phase === "preparing";
  const money = (amount: string, cur: string) => (isPositive(amount) ? fmtMinor(majorToMinor(num(amount)), cur) : "Sin definir");

  const fix = (t: IssueTarget | null) => {
    if (t) edit(t);
  };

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
      <div className="flex items-center justify-between gap-3">
        <Button onClick={() => go("/plan")}>Cancelar</Button>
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
      <PageHeader
        title="Cuéntame tu plan"
        actions={
          <Button compact icon={<ArrowLeft size={16} aria-hidden />} onClick={() => go("/plan")}>
            Regresar
          </Button>
        }
      />

      {/* Caja de texto */}
      <label htmlFor="plan-text" className="sr-only">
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
      {textChanged && !preparing && (
        <div className="mt-3">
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
        <div className="mt-4">
          <Notice icon={CircleAlert} role="status">
            No pude leer tu texto. Te dejo el formulario vacío para que lo completes tú.
          </Notice>
        </div>
      )}

      <div ref={formRef} className="mt-6 scroll-mt-4">
        <h2 className="t-h2 mb-3">Revisa y corrige</h2>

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
            <Group title="Tus pagos">
              {form.obligations.map((o) => (
                <RuleRow
                  key={o.id}
                  main={o.label || "Pago sin nombre"}
                  detail={obligationPendingReason(o) ?? `día ${o.due_day || "—"} · ${money(o.amount, o.currency)}`}
                  empty={obligationPendingReason(o) !== null}
                  suggested={suggested.has(o.id)}
                  editLabel={`Editar ${o.label || "pago"}`}
                  removeLabel={`Quitar ${o.label || "pago"}`}
                  onEdit={() => edit({ type: "obl", id: o.id })}
                  onRemove={() => patch((f) => ({ ...f, obligations: f.obligations.filter((x) => x.id !== o.id) }))}
                />
              ))}
              {!form.obligations.length && <p className="t-small text-muted">Aún no hay pagos propios.</p>}
              <div className="flex flex-wrap gap-2">
                <Button compact icon={<Plus size={16} aria-hidden />} onClick={() => edit({ type: "obl", id: null })}>
                  Nuevo pago
                </Button>
                <Button compact icon={<Plus size={16} aria-hidden />} onClick={() => setRegister("biller")}>
                  Nuevo destino de pago
                </Button>
              </div>
            </Group>

            <Group title="Tu equipo">
              {form.team.map((t) => {
                const who = mandate?.beneficiaries.find((b) => b.id === t.beneficiary_id);
                return (
                  <RuleRow
                    key={t.id}
                    main={`${who?.display_name ?? "Colaborador"} · ${TEAM_PURPOSE}`}
                    detail={`${money(t.amount, t.currency)} cuando cobras «${t.project || "—"}»`}
                    suggested={suggested.has(t.id)}
                    editLabel={`Editar pago a ${who?.display_name ?? "colaborador"}`}
                    removeLabel={`Quitar pago a ${who?.display_name ?? "colaborador"}`}
                    onEdit={() => edit({ type: "team", id: t.id })}
                    onRemove={() => patch((f) => ({ ...f, team: f.team.filter((x) => x.id !== t.id) }))}
                  />
                );
              })}
              {!form.team.length && <p className="t-small text-muted">Aún no le pagas a ningún colaborador.</p>}
              <div className="flex flex-wrap gap-2">
                <Button compact icon={<Plus size={16} aria-hidden />} onClick={() => edit({ type: "team", id: null })}>
                  Nuevo pago al equipo
                </Button>
                <Button compact icon={<Plus size={16} aria-hidden />} onClick={() => setRegister("collaborator")}>
                  Nuevo colaborador
                </Button>
              </div>
            </Group>

            <Group title="Apoyo">
              {form.support.map((s) => {
                const who = mandate?.beneficiaries.find((b) => b.id === s.beneficiary_id);
                return (
                  <RuleRow
                    key={s.id}
                    main={supportTitle(who?.display_name, s.hint_name, s.purpose)}
                    detail={supportPendingReason(s) ?? money(s.amount, s.currency)}
                    empty={supportPendingReason(s) !== null}
                    suggested={suggested.has(s.id)}
                    editLabel={`Editar ${who?.display_name ?? s.hint_name ?? "apoyo"}`}
                    removeLabel={`Quitar ${who?.display_name ?? s.hint_name ?? "apoyo"}`}
                    onEdit={() => edit({ type: "sup", id: s.id })}
                    onRemove={() => patch((f) => ({ ...f, support: f.support.filter((x) => x.id !== s.id) }))}
                  />
                );
              })}
              {!form.support.length && <p className="t-small text-muted">Aún no hay apoyo a nadie.</p>}
              <div className="flex flex-wrap gap-2">
                <Button compact icon={<Plus size={16} aria-hidden />} onClick={() => edit({ type: "sup", id: null })}>
                  Nuevo apoyo
                </Button>
                <Button compact icon={<Plus size={16} aria-hidden />} onClick={() => setRegister("person")}>
                  Nueva persona
                </Button>
              </div>
              <RuleRow
                main={isPct(form.capPct) ? `Tope: ${form.capPct} % de tu ingreso` : "Tope: sin definir"}
                empty={!isPct(form.capPct)}
                suggested={suggested.has("cap")}
                editLabel="Editar tope de apoyo"
                onEdit={() => edit({ type: "cap" })}
              />
            </Group>

            <Group title="Reserva y ahorro">
              <RuleRow
                main={`Reserva ${money(form.buffer, "USD")}`}
                empty={!isPositive(form.buffer)}
                suggested={suggested.has("buffer")}
                editLabel="Editar reserva"
                onEdit={() => edit({ type: "buffer" })}
              />
              <RuleRow
                main={form.goalName ? `Ahorro ${form.surplusPct || "—"} % → ${form.goalName}` : "Ahorro: sin definir"}
                detail={isPositive(form.goalTarget) ? `Meta ${money(form.goalTarget, "USD")}` : undefined}
                empty={!form.goalName}
                suggested={suggested.has("savings")}
                editLabel="Editar ahorro"
                onEdit={() => edit({ type: "savings" })}
              />
            </Group>

            <Group title="OK">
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
                editLabel="Editar umbral de OK"
                onEdit={() => edit({ type: "threshold" })}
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
      <RegisterSheet kind={register} onClose={() => setRegister(null)} />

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
