import { ChevronDown, ChevronUp, GripVertical, PenLine, Pause, Play } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { ApiError } from "../api";
import type { Bucket, MandateRules, ShortfallMode, VerificationStatus } from "../api/types";
import { BagPlanSection } from "../components/Bag";
import { Button } from "../components/Button";
import { YieldNote } from "../components/feedback";
import { PageHeader, Screen } from "../components/Shell";
import { useToast } from "../components/Toast";
import { api } from "../api";
import { SHORTFALL_MODES, shortfallLine } from "../lib/cutPreview";
import { dayMonth, describeCuts, fmtBps, fmtMinor } from "../lib/format";
import {
  ORDERS,
  SUPPORT_BEFORE_OBLIGATIONS,
  choiceOf,
  moveBucket,
  rowIndexAt,
  sameOrder,
  supportBeforePayments,
} from "../lib/priorityOrder";
import { thresholdLockedUntil, thresholdLockNote } from "../lib/thresholdLock";
import { useRouter } from "../router";
import { useStore } from "../store/AppStore";
import { TellPlanScreen } from "./TellPlanScreen";
import { obligationsLine, planTabView } from "./tell/planView";

const VERIFICATION_NOTE: Partial<Record<VerificationStatus, string>> = {
  verified: "Cuenta confirmada con su palabra secreta.",
  pending_verification: "Esperando que confirme la cuenta con la palabra secreta. Hasta entonces no envío ahí.",
  held: "Cuenta retenida tras varios intentos fallidos. No envío ahí.",
};

const BUCKET_LABEL = (b: Bucket, rules: MandateRules) =>
  ({
    obligations: "Tus pagos",
    team: "Tu equipo",
    support: "Apoyo a tu familia",
    buffer: "Reserva",
    savings: `Ahorro · ${rules.savings.goal_name}`,
  })[b];

export function PlanScreen() {
  const { app, mandate, period, setPaused, refreshPlan } = useStore();
  const { go, setDirty } = useRouter();
  const toast = useToast();
  const rules = mandate?.mandate?.rules ?? null;
  const saved = rules?.priority_order ?? ORDERS.end;

  const [draft, setDraft] = useState<Bucket[] | null>(null);
  const [modeDraft, setModeDraft] = useState<ShortfallMode | null>(null);
  const [open, setOpen] = useState<Bucket | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [dragging, setDragging] = useState<Bucket | null>(null);
  const [announce, setAnnounce] = useState("");
  const rowEls = useRef(new Map<Bucket, HTMLLIElement>());

  const order = draft ?? saved;
  // «Tu equipo» solo se muestra si el plan tiene colaboradores; en el orden guardado conserva su lugar.
  const visible = order.filter((b) => b !== "team" || (rules?.team?.length ?? 0) > 0);
  const savedMode: ShortfallMode = rules?.shortfall_mode ?? "support_prorata";
  const mode = modeDraft ?? savedMode;
  const changed = (draft !== null && !sameOrder(draft, saved)) || mode !== savedMode;
  const visibleRef = useRef(visible);
  visibleRef.current = visible;

  useEffect(() => {
    setDirty(changed);
    return () => setDirty(false);
  }, [changed, setDirty]);

  // Arrastrar: el puntero se sigue en la ventana (la fila cambia de lugar en el DOM mientras se arrastra).
  useEffect(() => {
    if (!dragging) return;
    const onMove = (e: PointerEvent) => {
      const list = visibleRef.current;
      const rects = list.map((b) => rowEls.current.get(b)?.getBoundingClientRect() ?? { top: 0, bottom: 0 });
      const target = list[rowIndexAt(rects, e.clientY)];
      if (target && target !== dragging) {
        setSaveError(null);
        setDraft((cur) => moveBucket(cur ?? saved, dragging, target));
      }
    };
    const onEnd = () => {
      const list = visibleRef.current;
      setAnnounce(`Quedó en la posición ${list.indexOf(dragging) + 1} de ${list.length}.`);
      setDragging(null);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onEnd);
    window.addEventListener("pointercancel", onEnd);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onEnd);
      window.removeEventListener("pointercancel", onEnd);
    };
    // `saved` solo se lee como base del primer movimiento; no debe reiniciar el arrastre
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dragging]);

  if (!app || !mandate) return null;
  const first = app.persona.display_name.split(" ")[0];
  const lockedUntil = thresholdLockedUntil(mandate, Date.now());
  const lockNote = lockedUntil ? thresholdLockNote(lockedUntil, mandate.timezone) : null;

  if (planTabView(mandate) === "form" || !rules || !mandate.mandate) return <TellPlanScreen embedded />;

  const beneficiary = (id: string) => mandate.beneficiaries.find((b) => b.id === id);
  const choice = choiceOf(order);
  const savingsBeforePayments = order.indexOf("savings") < order.indexOf("obligations");

  async function save() {
    if (!rules || !mandate?.mandate) return;
    setSaving(true);
    setSaveError(null);
    try {
      await api.saveMandate({
        base_version: mandate.mandate.version,
        rules: { ...rules, priority_order: order, ...(mode === "support_prorata" ? {} : { shortfall_mode: mode }) },
        acknowledged_warnings: supportBeforePayments(order) ? [SUPPORT_BEFORE_OBLIGATIONS] : [],
      });
      setDraft(null);
      setModeDraft(null);
      await refreshPlan();
      toast("Plan guardado. Rige desde tu próximo corte.");
    } catch (e) {
      setSaveError(
        e instanceof ApiError && e.code === "MANDATE_VERSION_CONFLICT"
          ? "Tu plan cambió mientras lo editabas. Descarta los cambios y vuelve a elegir."
          : "No pude guardar los cambios. Tu plan sigue igual y no se movió nada de tu dinero.",
      );
    } finally {
      setSaving(false);
    }
  }

  function moveTo(bucket: Bucket, target: Bucket) {
    if (!rules) return;
    setSaveError(null);
    const next = moveBucket(order, bucket, target);
    setDraft(next);
    const list = next.filter((b) => b !== "team" || (rules.team?.length ?? 0) > 0);
    setAnnounce(`${BUCKET_LABEL(bucket, rules)}: posición ${list.indexOf(bucket) + 1} de ${list.length}.`);
    requestAnimationFrame(() => document.getElementById(`order-handle-${bucket}`)?.focus());
  }

  const footer = changed ? (
    <div className="flex items-center gap-3">
      <p className="min-w-0 flex-1 t-small font-medium">Cambiaste tu plan.</p>
      <Button compact onClick={() => { setDraft(null); setModeDraft(null); setSaveError(null); }}>
        Descartar cambios
      </Button>
      <Button compact variant="primary" loading={saving} loadingText="Guardando…" onClick={save}>
        Guardar
      </Button>
    </div>
  ) : undefined;

  const goal = app.balances.goal;
  const supportCap = app.month.support_cap.display;

  return (
    <Screen footer={footer}>
      <PageHeader title="Tu plan" subtitle={`Hola, ${first}`} />

      {/* Estado del asistente */}
      {app.paused ? (
        <section className="mb-5 rounded-lg border border-caduc-bd bg-caduc-bg p-4">
          <div className="flex items-center gap-2 font-semibold text-caduc">
            <Pause size={18} aria-hidden /> Asistente en pausa
          </div>
          <p className="mt-1 t-small text-text">No muevo nada hasta que lo reanudes, ni siquiera lo automático.</p>
          <Button variant="primary" compact className="mt-3" icon={<Play size={16} aria-hidden />} onClick={() => setPaused(false)}>
            Reanudar
          </Button>
        </section>
      ) : (
        <section className="mb-5 rounded-lg border border-border bg-surface p-4 shadow-card">
          <div className="flex items-center justify-between gap-3">
            <span className="flex items-center gap-2 font-semibold">
              <span aria-hidden className="size-2.5 rounded-full bg-auto" /> Asistente activo
            </span>
            <Button compact icon={<Pause size={16} aria-hidden />} onClick={() => setPaused(true)}>
              Pausar asistente
            </Button>
          </div>
          <p className="mt-2 t-small text-muted">Elo junta tus cobros y reparte en cada corte, como firmaste. Tú decides lo grande.</p>
          <p className="t-caption text-muted">
            Plan firmado el {dayMonth(mandate.mandate.signed_at)} · Cortes: {describeCuts(rules.cut_schedule.rules)}
          </p>
        </section>
      )}

      {/* Orden de reparto */}
      <h2 className="t-h3 mb-2">Orden en que reparto cada corte</h2>
      <div role="radiogroup" aria-label="Cuándo se aparta el ahorro" className="mb-2 grid grid-cols-3 gap-1 rounded-md bg-surface-2 p-1">
        {(["end", "first", "custom"] as const).map((c) => (
          <button
            key={c}
            type="button"
            role="radio"
            aria-checked={choice === c}
            onClick={() => {
              setSaveError(null);
              if (c === "custom") {
                // «Personalizado» no tiene un orden propio: se arma moviendo filas
                setAnnounce("Mueve las filas con el asa o con los botones Subir y Bajar.");
                document.getElementById(`order-handle-${visible[0]}`)?.focus();
                return;
              }
              setDraft(ORDERS[c]);
            }}
            className={`min-h-11 rounded-sm px-1 text-center t-small font-semibold leading-tight transition-colors duration-[var(--dur-fast)] ${
              choice === c ? "bg-surface text-primary shadow-card" : "text-muted hover:text-text"
            }`}
          >
            {c === "end" ? "Ahorro al final" : c === "first" ? "Ahorro primero" : "Personalizado"}
          </button>
        ))}
      </div>
      <p className="mb-3 t-caption text-muted">Arrastra una fila por su asa para cambiar el orden.</p>
      <div role="status" aria-live="polite" className="sr-only">
        {announce}
      </div>
      {saveError && (
        <p role="alert" className="mb-3 t-small font-medium text-bloq">
          {saveError}
        </p>
      )}

      <ol className="overflow-hidden rounded-lg border border-border bg-surface">
        {visible.map((b, n) => {
          const isOpen = open === b;
          const isDragging = dragging === b;
          return (
            <li
              key={b}
              ref={(el) => {
                if (el) rowEls.current.set(b, el);
                else rowEls.current.delete(b);
              }}
              className={`border-b border-border bg-surface last:border-b-0 ${isDragging ? "relative z-10 shadow-card ring-2 ring-primary" : ""}`}
            >
              <div className="flex items-stretch">
              <button
                type="button"
                id={`order-handle-${b}`}
                aria-label={`Arrastrar ${BUCKET_LABEL(b, rules)}. Posición ${n + 1} de ${visible.length}`}
                onPointerDown={(e) => {
                  if (e.button !== 0) return;
                  e.preventDefault();
                  setOpen(null);
                  setDragging(b);
                }}
                onKeyDown={(e) => {
                  const to = e.key === "ArrowUp" ? n - 1 : e.key === "ArrowDown" ? n + 1 : -1;
                  if (to < 0 || to >= visible.length) return;
                  e.preventDefault();
                  moveTo(b, visible[to]);
                }}
                className={`flex w-11 shrink-0 touch-none select-none items-center justify-center text-muted hover:text-text ${isDragging ? "cursor-grabbing text-primary" : "cursor-grab"}`}
              >
                <GripVertical size={20} aria-hidden />
              </button>
              <button
                type="button"
                aria-expanded={isOpen}
                onClick={() => setOpen(isOpen ? null : b)}
                className="flex min-h-[72px] min-w-0 flex-1 items-center gap-3 py-3 pr-1 text-left"
              >
                <span
                  aria-hidden
                  className="flex size-7 shrink-0 items-center justify-center rounded-full bg-surface-2 t-small font-bold transition-all duration-[var(--dur)]"
                >
                  {n + 1}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="t-h3 block">{BUCKET_LABEL(b, rules)}</span>
                  <span className="t-small block text-muted">
                    {b === "obligations" && obligationsLine(rules.obligations)}
                    {b === "team" && "Se paga cuando cobras el proyecto, antes del apoyo"}
                    {b === "support" && `Tope: ${fmtBps(rules.support_cap_income_bps)} de tu ingreso (${supportCap})`}
                    {b === "buffer" && "Se queda en tu cuenta"}
                    {b === "savings" && `${fmtBps(rules.savings.surplus_bps)} de lo que sobre`}
                  </span>
                  {b === "savings" && (
                    <span className="t-small block text-muted">
                      Llevas {goal.amount.display} de {goal.target.display}
                    </span>
                  )}
                </span>
                {b === "buffer" && <span className="money font-bold">{app.balances.buffer.display}</span>}
                <ChevronDown
                  size={20}
                  aria-hidden
                  className={`shrink-0 text-muted transition-transform duration-[var(--dur)] ${isOpen ? "rotate-180" : ""}`}
                />
              </button>
              <div className="flex w-11 shrink-0 flex-col justify-center">
                <button
                  type="button"
                  aria-label={`Subir ${BUCKET_LABEL(b, rules)}`}
                  disabled={n === 0}
                  onClick={() => moveTo(b, visible[n - 1])}
                  className="flex h-9 items-center justify-center text-muted hover:text-text disabled:opacity-30"
                >
                  <ChevronUp size={18} aria-hidden />
                </button>
                <button
                  type="button"
                  aria-label={`Bajar ${BUCKET_LABEL(b, rules)}`}
                  disabled={n === visible.length - 1}
                  onClick={() => moveTo(b, visible[n + 1])}
                  className="flex h-9 items-center justify-center text-muted hover:text-text disabled:opacity-30"
                >
                  <ChevronDown size={18} aria-hidden />
                </button>
              </div>
              </div>
              {isOpen && (
                <div className="anim-fade space-y-2 px-4 pb-4 pl-[60px] t-small">
                  {b === "obligations" && (
                    <>
                      {rules.obligations.map((o) => (
                        <p key={o.key}>
                          {o.label} — día {o.due_day} — {fmtMinor(o.pay_amount_minor, o.pay_currency)}
                        </p>
                      ))}
                      {rules.obligations.length > 0 && (
                        <p className="text-muted">
                          {supportBeforePayments(saved)
                            ? "Los pago con tu tarjeta virtual Visa, después del apoyo: si un mes sobra poco, pueden quedar incompletos."
                            : "Los pago yo primero, con tu tarjeta virtual Visa. Nunca los recorto para cubrir el apoyo."}
                        </p>
                      )}
                    </>
                  )}
                  {b === "team" && (
                    <>
                      {(rules.team ?? []).map((t) => {
                        const who = beneficiary(t.beneficiary_id);
                        const status = who?.destinations.find((d) => d.id === t.destination_id)?.verification.status;
                        return (
                          <p key={t.beneficiary_id + t.project}>
                            {who?.display_name ?? "Colaborador"} · {t.project} — {fmtMinor(t.pay_amount_minor, t.pay_currency)}
                            {status && VERIFICATION_NOTE[status] && (
                              <span className="block t-caption text-muted">{VERIFICATION_NOTE[status]}</span>
                            )}
                          </p>
                        );
                      })}
                      <p className="text-muted">
                        Va en dólares digitales a su belo, en minutos y sin comisión bancaria. Sobre tu umbral, te pido el OK.
                      </p>
                    </>
                  )}
                  {b === "support" && (
                    <>
                      {rules.support.map((s) => {
                        const who = beneficiary(s.beneficiary_id);
                        const status = who?.destinations.find((d) => d.id === s.destination_id)?.verification.status;
                        return (
                          <p key={s.beneficiary_id + s.purpose}>
                            {who?.display_name ?? "Beneficiario"}
                            {who ? ` (${who.relationship})` : ""} · {s.purpose} — {fmtMinor(s.pay_amount_minor, s.pay_currency)}
                            {status && VERIFICATION_NOTE[status] && (
                              <span className="block t-caption text-muted">{VERIFICATION_NOTE[status]}</span>
                            )}
                          </p>
                        );
                      })}
                      <p className="text-muted">Llega por transferencia simulada a la cuenta confirmada.</p>
                    </>
                  )}
                  {b === "buffer" && (
                    <p>{app.balances.buffer.display} se quedan en tu cuenta para imprevistos.</p>
                  )}
                  {b === "savings" && (
                    <>
                      <p>
                        El {fmtBps(rules.savings.surplus_bps)} de lo que sobre pasa a dólares digitales con rendimiento y
                        queda apartado en “{rules.savings.goal_name}”. No lo cuento para gastos ni para el apoyo del mes
                        siguiente.
                      </p>
                      <div
                        role="progressbar"
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={Math.round(goal.progress_bps / 100)}
                        aria-label={`Avance de ${goal.name}`}
                        className="h-2 overflow-hidden rounded-full bg-surface-2"
                      >
                        <div
                          className="h-full rounded-full bg-primary transition-[width] duration-[var(--dur-slow)]"
                          style={{ width: `${Math.min(100, goal.progress_bps / 100)}%` }}
                        />
                      </div>
                      <YieldNote />
                    </>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ol>
      <p className="mt-2 t-caption text-muted">
        Primero se aparta: {BUCKET_LABEL(visible[0], rules)}.
      </p>

      {/* Qué hacer con el apoyo cuando lo cobrado no alcanza */}
      {rules.support.length > 0 && (
        <section aria-labelledby="shortfall-title" className="mt-5">
          <h2 id="shortfall-title" className="t-h3 mb-2">Si no alcanza</h2>
          <div role="radiogroup" aria-labelledby="shortfall-title" className="space-y-2">
            {SHORTFALL_MODES.map((o) => (
              <div key={o.mode}>
                <button
                  type="button"
                  role="radio"
                  aria-checked={mode === o.mode}
                  onClick={() => { setSaveError(null); setModeDraft(o.mode); }}
                  className={`flex min-h-11 w-full items-center gap-3 rounded-md border px-3 py-2 text-left t-small font-semibold transition-colors duration-[var(--dur-fast)] ${
                    mode === o.mode ? "border-primary bg-surface text-primary" : "border-border bg-surface text-muted hover:text-text"
                  }`}
                >
                  <span aria-hidden className={`size-4 shrink-0 rounded-full border-2 ${mode === o.mode ? "border-primary bg-primary" : "border-border"}`} />
                  {o.label}
                </button>
                {mode === o.mode && (
                  <p className="mt-1 px-1 t-small text-muted" aria-live="polite">
                    {shortfallLine(o.mode, period, (id) => beneficiary(id)?.display_name ?? "Beneficiario")}
                  </p>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      <div className="mt-5 flex items-center justify-between gap-3 rounded-lg border border-border bg-surface p-4">
        <div>
          <div className="t-h3">Tope de OK</div>
          <p className="t-small text-muted">Sobre ese monto a otra persona, Elo te pide tu OK.</p>
          {lockNote && <p className="t-small text-muted">{lockNote}.</p>}
        </div>
        <div className="money t-h3 whitespace-nowrap">{fmtMinor(rules.approval_threshold_minor, "USD")}</div>
      </div>

      <BagPlanSection />

      <Button full className="mt-5" icon={<PenLine size={18} aria-hidden />} onClick={() => go("/plan/cuentame")}>
        Cambiar mi plan
      </Button>
    </Screen>
  );
}
