import type { MonthInSimple, RealYield, YieldView } from "../api/types";
import { fmtDecimal } from "../lib/format";
import { spoken } from "../lib/spoken";
import { PROPOSAL_NOTE, RealDataTag } from "./RealDataTag";

/**
 * Tu mes, en simple: entró − pagos − apoyo − guardado − reserva = libre. Todo texto de dinero es `Money.display`
 * tal cual lo manda la API; `free` puede ser negativo y entonces `free_label` cambia de tono.
 */
export function MonthSimple({ month, title = "Tu mes, en simple" }: { month: MonthInSimple; title?: string }) {
  const used = month.free.amount_minor < 0;
  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="t-h3">{title}</h2>
        <RealDataTag source={month.data_source} />
      </div>
      {month.proposal_mode && <p className="mt-1 t-caption text-muted">{PROPOSAL_NOTE}</p>}
      <ul className="mt-3 divide-y divide-border">
        {month.lines.map((l) => (
          <li key={l.key} className="py-2 t-body">
            <div className="flex items-baseline justify-between gap-3">
              <span className="sr-only">{spoken(l.label, `${l.sign === "+" ? "más" : "menos"} ${l.amount.display}`)}</span>
              <span aria-hidden className="min-w-0">
                {l.label}
              </span>
              <span aria-hidden className="money shrink-0 font-semibold">
                <span className="mr-1.5 text-muted">{l.sign === "+" ? "+" : "−"}</span>
                {l.amount.display}
              </span>
            </div>
            {l.key === "saved" && month.saving_advice && (
              <p className="mt-1 t-small text-muted" data-testid="saving-advice">
                {month.saving_advice.text}
              </p>
            )}
          </li>
        ))}
      </ul>
      <div
        className={`mt-2 flex items-baseline justify-between gap-3 rounded-md px-3 py-3 ${
          used ? "bg-visto-bg text-visto" : "bg-auto-bg text-auto"
        }`}
      >
        <span className="sr-only">{spoken(month.free_label, month.free.display)}</span>
        <span aria-hidden className="t-h3">
          <span className="mr-1.5">=</span>
          {month.free_label}
        </span>
        <span aria-hidden className="money t-amount-lg text-text">
          {month.free.display}
        </span>
      </div>
    </div>
  );
}

const REAL_YIELD_MESSAGE: Record<"no_vaults" | "missing_permission" | "unavailable", string> = {
  no_vaults: "No tienes alcancías en belo, así que todavía no hay rendimiento que mostrar.",
  missing_permission: "Reconecta belo para ver el rendimiento de tus alcancías.",
  unavailable: "No pude leer el rendimiento de tus alcancías ahora.",
};

function RealYieldBlock({ r, className }: { r: RealYield; className: string }) {
  return (
    <div className={`rounded-md border border-border bg-surface-2 p-3 ${className}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="t-small font-semibold">Rendimiento de este mes</span>
        <RealDataTag source="belo_real" />
      </div>
      {r.status === "ok" ? (
        <>
          <div className="money t-amount-lg">
            {fmtDecimal(r.total_month)} {r.currency}
          </div>
          <ul className="mt-2 divide-y divide-border">
            {r.vaults.map((v, i) => (
              <li key={`${v.name}-${i}`} className="flex items-start justify-between gap-3 py-2 t-small">
                <span className="min-w-0">
                  <span className="block truncate font-medium">{v.name}</span>
                  <span className="block text-muted">
                    {v.rate ? `Tasa ${v.rate} · ` : ""}
                    {v.earned_today !== null ? `hoy ${fmtDecimal(v.earned_today)}` : "hoy sin dato"}
                  </span>
                </span>
                <span className="money shrink-0 text-right font-semibold">
                  {v.earned_month !== null ? `${fmtDecimal(v.earned_month)} ${v.currency ?? ""}` : "—"}
                  <span className="block t-caption font-normal text-muted">
                    {v.earned_total !== null ? `en total ${fmtDecimal(v.earned_total)}` : ""}
                  </span>
                </span>
              </li>
            ))}
          </ul>
          {r.partial && <p className="t-caption text-muted">De alguna alcancía no pude leer lo ganado.</p>}
          <p className="t-caption text-muted">No está garantizado y no entra en la cuenta de tu mes.</p>
        </>
      ) : (
        <p className="mt-1 t-small text-muted" role="status">
          {REAL_YIELD_MESSAGE[r.status]}
        </p>
      )}
    </div>
  );
}

/** El rendimiento va aparte de la cuenta del mes. Con belo vinculado es el real; si no, siempre rotulado como simulado. */
export function YieldBlock({ y, className = "" }: { y: YieldView; className?: string }) {
  if (y.real) return <RealYieldBlock r={y.real} className={className} />;
  return (
    <div className={`rounded-md border border-border bg-surface-2 p-3 ${className}`}>
      <div className="flex items-center justify-between gap-2">
        <span className="t-small font-semibold">Rendimiento de este mes</span>
        {y.simulated && (
          <span className="inline-flex h-6 items-center rounded-full border border-border-strong px-2 t-caption font-semibold text-muted">
            Simulado
          </span>
        )}
      </div>
      <div className="money t-amount-lg">{y.amount.display}</div>
      <p className="t-caption text-muted">{y.label}</p>
      <p className="t-caption text-muted">No está garantizado y no entra en la cuenta de tu mes.</p>
    </div>
  );
}
