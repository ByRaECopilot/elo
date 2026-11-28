import { ChevronRight, CreditCard, HeartHandshake, Landmark, PiggyBank, Users, type LucideIcon } from "lucide-react";
import type { Intent, Money } from "../../api/types";
import { Amount } from "../../components/Amount";
import { YieldNote } from "../../components/feedback";
import { StatusBadge } from "../../components/StatusBadge";
import { badgeFor, intentTitle, ruleName } from "../../lib/intent";
import { useStore } from "../../store/AppStore";

const ICON: Record<Intent["kind"], LucideIcon> = {
  own_payment: CreditCard,
  support_transfer: HeartHandshake,
  savings_conversion: PiggyBank,
};

type Props = {
  intent: Intent;
  processing: boolean;
  onDetail: () => void;
  onReceipt: () => void;
};

/** Una frase completa por movimiento: qué, cuánto, por qué y qué regla (design-system §5.4). */
export function MovementRow({ intent, processing, onDetail, onReceipt }: Props) {
  const { mandate, app } = useStore();
  const Icon = intent.team ? Users : ICON[intent.kind];
  const status = processing ? "en-proceso" : badgeFor(intent);
  const approved = intent.approval?.decision === "approved" && intent.status === "executed";
  const auto = intent.status === "executed" && intent.verdict?.outcome === "auto" && !approved;
  const tone = approved
    ? "border-hecho-bd bg-hecho-bg"
    : intent.status === "blocked" || intent.status === "failed"
      ? "border-bloq-bd bg-surface"
      : "border-border bg-surface";
  const goal = app?.balances.goal;

  return (
    <article
      aria-label={processing ? `${intentTitle(intent)}: en camino` : intent.explanation.text}
      className={`min-h-[88px] rounded-lg border p-4 anim-rise ${tone}`}
    >
      <div className="flex items-start gap-3">
        <span aria-hidden className="flex size-10 shrink-0 items-center justify-center rounded-full bg-surface-2 text-muted">
          <Icon size={20} />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-start justify-between gap-2">
            <h3 className="t-h3">{intentTitle(intent)}</h3>
            <Amount debit={intent.debit} pay={intent.pay} />
          </div>
          {processing ? (
            <p className="mt-1 t-small text-muted">En camino…</p>
          ) : (
            <>
              <p className="mt-1 t-small text-text">{intent.explanation.text}</p>
              {intent.kind === "savings_conversion" && goal && intent.status === "executed" && (
                <div className="mt-2 space-y-1.5">
                  <div
                    role="progressbar"
                    aria-label={`Avance de ${goal.name}`}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={Math.round(goal.progress_bps / 100)}
                    className="h-2 overflow-hidden rounded-full bg-surface-2"
                  >
                    <div
                      className="h-full rounded-full bg-primary transition-[width] duration-[var(--dur-slow)]"
                      style={{ width: `${Math.min(100, goal.progress_bps / 100)}%` }}
                    />
                  </div>
                  <p className="t-caption text-muted">
                    {goal.name}: {goal.amount.display} de {goal.target.display}
                  </p>
                  <YieldNote />
                </div>
              )}
            </>
          )}
          <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1">
            <StatusBadge status={status} />
            {!processing && (
              <span className="t-caption text-muted">
                {auto && "Regla automática · "}
                Regla: {ruleName(intent, mandate?.mandate?.rules ?? null)}
              </span>
            )}
          </div>
          {!processing && (
            <div className="-mb-2 mt-1 flex justify-end gap-1">
              {approved && (
                <button
                  type="button"
                  onClick={onReceipt}
                  className="inline-flex min-h-11 items-center gap-1 rounded-md px-2 t-small font-semibold text-primary hover:bg-primary-soft"
                >
                  Ver comprobante <ChevronRight size={16} aria-hidden />
                </button>
              )}
              <button
                type="button"
                onClick={onDetail}
                className="inline-flex min-h-11 items-center gap-1 rounded-md px-2 t-small font-semibold text-primary hover:bg-primary-soft"
              >
                Ver detalle <ChevronRight size={16} aria-hidden />
              </button>
            </div>
          )}
        </div>
      </div>
    </article>
  );
}

/** Fila de la reserva: no es un movimiento (viene del encabezado del plan), por eso no cuenta como "hecho". */
export function BufferRow({ buffer }: { buffer: Money }) {
  return (
    <article
      aria-label={`Dejé ${buffer.display} de reserva en tu cuenta para imprevistos. No la toco.`}
      className="min-h-[88px] rounded-lg border border-border bg-surface p-4 anim-rise"
    >
      <div className="flex items-start gap-3">
        <span aria-hidden className="flex size-10 shrink-0 items-center justify-center rounded-full bg-surface-2 text-muted">
          <Landmark size={20} />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-start justify-between gap-2">
            <h3 className="t-h3">Reserva</h3>
            <Amount debit={buffer} />
          </div>
          <p className="mt-1 t-small">Dejé {buffer.display} de reserva en tu cuenta para imprevistos. No la toco.</p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <StatusBadge status="auto" />
            <span className="t-caption text-muted">Regla: Reserva</span>
          </div>
        </div>
      </div>
    </article>
  );
}
