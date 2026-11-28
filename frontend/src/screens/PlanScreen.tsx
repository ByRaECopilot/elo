import { ChevronDown, Info, PenLine, Pause, Play } from "lucide-react";
import { useEffect, useState } from "react";
import { ApiError } from "../api";
import type { Bucket, MandateRules, VerificationStatus } from "../api/types";
import { Button } from "../components/Button";
import { Notice, YieldNote } from "../components/feedback";
import { PageHeader, Screen } from "../components/Shell";
import { useToast } from "../components/Toast";
import { api } from "../api";
import { dayMonth, describeCuts, fmtBps, fmtMinor } from "../lib/format";
import { useRouter } from "../router";
import { useStore } from "../store/AppStore";

type OrderChoice = "end" | "first";
const ORDERS: Record<OrderChoice, Bucket[]> = {
  end: ["obligations", "team", "support", "buffer", "savings"],
  first: ["savings", "obligations", "team", "support", "buffer"],
};
const sameOrder = (a: Bucket[], b: Bucket[]) => a.length === b.length && a.every((x, i) => x === b[i]);
const choiceOf = (o: Bucket[]): OrderChoice | null =>
  sameOrder(o, ORDERS.end) ? "end" : sameOrder(o, ORDERS.first) ? "first" : null;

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

/** Suma por moneda (cada pago propio va en la moneda que recibe la contraparte). */
function localTotals(rules: MandateRules) {
  const by = new Map<string, number>();
  for (const o of rules.obligations) by.set(o.pay_currency, (by.get(o.pay_currency) ?? 0) + o.pay_amount_minor);
  return [...by].map(([c, m]) => fmtMinor(m, c)).join(" + ");
}

export function PlanScreen() {
  const { app, mandate, setPaused, refreshMandate, refreshState } = useStore();
  const { go, setDirty } = useRouter();
  const toast = useToast();
  const rules = mandate?.mandate?.rules ?? null;
  const saved = rules?.priority_order ?? ORDERS.end;

  const [draft, setDraft] = useState<Bucket[] | null>(null);
  const [open, setOpen] = useState<Bucket | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const order = draft ?? saved;
  // «Tu equipo» solo se muestra si el plan tiene colaboradores; en el orden guardado conserva su lugar.
  const visible = order.filter((b) => b !== "team" || (rules?.team?.length ?? 0) > 0);
  const changed = draft !== null && !sameOrder(draft, saved);

  useEffect(() => {
    setDirty(changed);
    return () => setDirty(false);
  }, [changed, setDirty]);

  if (!app || !mandate) return null;
  const first = app.persona.display_name.split(" ")[0];

  if (!mandate.mandate || !rules) {
    return (
      <Screen>
        <PageHeader title="Tu plan" subtitle={`Hola, ${first}`} />
        <Notice
          icon={Info}
          action={
            <Button variant="primary" compact onClick={() => go("/plan/cuentame")}>
              Firmar mi plan
            </Button>
          }
        >
          Falta tu firma. Hasta que firmes no muevo nada.
        </Notice>
      </Screen>
    );
  }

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
        rules: { ...rules, priority_order: order },
        acknowledged_warnings: [],
      });
      setDraft(null);
      await Promise.all([refreshMandate(), refreshState()]);
      toast("Orden guardado. Rige desde tu próximo corte.");
    } catch (e) {
      setSaveError(
        e instanceof ApiError && e.code === "MANDATE_VERSION_CONFLICT"
          ? "Tu plan cambió mientras lo editabas. Descarta los cambios y vuelve a elegir."
          : "No pude guardar el orden. Tu plan sigue igual y no se movió nada de tu dinero.",
      );
    } finally {
      setSaving(false);
    }
  }

  const footer = changed ? (
    <div className="flex items-center gap-3">
      <p className="min-w-0 flex-1 t-small font-medium">Cambiaste el orden.</p>
      <Button compact onClick={() => { setDraft(null); setSaveError(null); }}>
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
      <div role="radiogroup" aria-label="Cuándo se aparta el ahorro" className="mb-3 grid grid-cols-2 gap-1 rounded-md bg-surface-2 p-1">
        {(["end", "first"] as const).map((c) => (
          <button
            key={c}
            type="button"
            role="radio"
            aria-checked={choice === c}
            onClick={() => {
              setSaveError(null);
              setDraft(ORDERS[c]);
            }}
            className={`min-h-11 rounded-sm px-3 t-small font-semibold transition-colors duration-[var(--dur-fast)] ${
              choice === c ? "bg-surface text-primary shadow-card" : "text-muted hover:text-text"
            }`}
          >
            {c === "end" ? "Ahorro al final" : "Ahorro primero"}
          </button>
        ))}
      </div>
      {savingsBeforePayments && (
        <p className="mb-3 t-small font-medium text-visto" role="status">
          Si un mes sobra poco, tus pagos podrían quedar incompletos.
        </p>
      )}
      {saveError && (
        <p role="alert" className="mb-3 t-small font-medium text-bloq">
          {saveError}
        </p>
      )}

      <ol className="overflow-hidden rounded-lg border border-border bg-surface">
        {visible.map((b, n) => {
          const isOpen = open === b;
          return (
            <li key={b} className="border-b border-border last:border-b-0">
              <button
                type="button"
                aria-expanded={isOpen}
                onClick={() => setOpen(isOpen ? null : b)}
                className="flex min-h-[72px] w-full items-center gap-3 px-4 py-3 text-left"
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
                    {b === "obligations" && `${localTotals(rules)} al mes`}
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
              {isOpen && (
                <div className="anim-fade space-y-2 px-4 pb-4 pl-[60px] t-small">
                  {b === "obligations" && (
                    <>
                      {rules.obligations.map((o) => (
                        <p key={o.key}>
                          {o.label} — día {o.due_day} — {fmtMinor(o.pay_amount_minor, o.pay_currency)}
                        </p>
                      ))}
                      <p className="text-muted">
                        Los pago yo primero, con tu tarjeta virtual Visa. Nunca los recorto para cubrir el apoyo.
                      </p>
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

      <div className="mt-5 flex items-center justify-between gap-3 rounded-lg border border-border bg-surface p-4">
        <div>
          <div className="t-h3">Umbral de OK</div>
          <p className="t-small text-muted">Sobre ese monto a otra persona, Elo te pide tu OK.</p>
        </div>
        <div className="money t-h3 whitespace-nowrap">{fmtMinor(rules.approval_threshold_minor, "USD")}</div>
      </div>

      <Button full className="mt-5" icon={<PenLine size={18} aria-hidden />} onClick={() => go("/plan/cuentame")}>
        Cambiar mi plan en mis palabras
      </Button>
    </Screen>
  );
}
