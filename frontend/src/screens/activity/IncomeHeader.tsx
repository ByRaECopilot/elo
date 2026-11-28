import { Clock } from "lucide-react";
import { useEffect, useState } from "react";
import type { CollectionView, CutRun, Intent } from "../../api/types";
import { Button } from "../../components/Button";
import { fmtMinor } from "../../lib/format";
import { useReducedMotion } from "../../lib/useReducedMotion";

/** Cuenta de 0 al monto en 600 ms mientras llega; al terminar se pinta `Money.display` tal cual. */
function useCountUp(targetMinor: number, enabled: boolean) {
  const reduced = useReducedMotion();
  const [value, setValue] = useState<number | null>(enabled && !reduced ? 0 : null);
  useEffect(() => {
    if (!enabled || reduced) {
      setValue(null);
      return;
    }
    let raf = 0;
    const t0 = performance.now();
    const tick = (t: number) => {
      const p = Math.min(1, (t - t0) / 600);
      setValue(p >= 1 ? null : Math.round(targetMinor * (1 - Math.pow(1 - p, 3))));
      if (p < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [targetMinor, enabled, reduced]);
  return value;
}

const SEG = {
  pagos: { label: "Pagos", color: "var(--primary)" },
  equipo: { label: "Equipo", color: "color-mix(in srgb, var(--auto-fg) 60%, var(--primary))" },
  apoyo: { label: "Apoyo", color: "var(--auto-fg)" },
  reserva: { label: "Reserva", color: "var(--text-faint)" },
  ahorro: { label: "Ahorro", color: "color-mix(in srgb, var(--primary) 40%, var(--surface))" },
} as const;

/** Barra de reparto: crece con cada movimiento ya mostrado; lo reservado lleva trama diagonal. */
function SplitBar({ cut, shown, bufferShown }: { cut: CutRun; shown: Intent[]; bufferShown: boolean }) {
  const income = Math.max(1, cut.base.amount_minor);
  const sum = (f: (i: Intent) => boolean) => shown.filter(f).reduce((s, i) => s + i.debit.amount_minor, 0);
  const done = (i: Intent) => i.status === "executed";
  const parts = {
    pagos: sum((i) => i.kind === "own_payment" && done(i)),
    equipo: sum((i) => !!i.team && done(i)),
    apoyo: sum((i) => i.kind === "support_transfer" && !i.team && done(i)),
    reservado: sum((i) => i.status === "pending_approval"),
    reserva: bufferShown ? cut.buffer_reserved.amount_minor : 0,
    ahorro: sum((i) => i.kind === "savings_conversion" && done(i)),
  };
  const pct = (v: number) => `${(v / income) * 100}%`;
  const cell = "h-full transition-[width] duration-[var(--dur-slow)] ease-[var(--ease)]";
  return (
    <div>
      <div
        role="img"
        aria-label="Reparto de tu ingreso"
        className="mt-4 flex h-3 overflow-hidden rounded-full border border-border bg-surface-2"
      >
        <div className={cell} style={{ width: pct(parts.pagos), background: SEG.pagos.color }} />
        <div className={cell} style={{ width: pct(parts.equipo), background: SEG.equipo.color }} />
        <div className={cell} style={{ width: pct(parts.apoyo), background: SEG.apoyo.color }} />
        <div className={`${cell} hatch`} style={{ width: pct(parts.reservado) }} />
        <div className={cell} style={{ width: pct(parts.reserva), background: SEG.reserva.color }} />
        <div className={cell} style={{ width: pct(parts.ahorro), background: SEG.ahorro.color }} />
      </div>
      <ul className="mt-2 flex flex-wrap gap-x-3 gap-y-1 t-caption text-muted">
        {(Object.keys(SEG) as (keyof typeof SEG)[]).map((k) => (
          <li key={k} className="flex items-center gap-1">
            <span aria-hidden className="size-2.5 rounded-sm" style={{ background: SEG[k].color }} />
            {SEG[k].label}
          </li>
        ))}
        <li className="flex items-center gap-1">
          <span aria-hidden className="size-2.5 rounded-sm border border-border-strong bg-surface-2" />
          Libre
        </li>
      </ul>
    </div>
  );
}

export function CutHeader({
  cut,
  fresh,
  shown,
  bufferShown,
  onCollection,
}: {
  cut: CutRun;
  fresh: boolean;
  shown: Intent[];
  bufferShown: boolean;
  /** Abre el detalle del cobro en belo; solo se ofrece a los cobros reales (con `belo_ref`). */
  onCollection?: (c: CollectionView) => void;
}) {
  const counting = useCountUp(cut.base.amount_minor, fresh);
  const demo = cut.trigger === "demo";
  const payers = [...new Set(cut.collections.map((c) => c.payer_label).filter(Boolean))].join(" · ");
  return (
    <section className="mb-4 min-h-[184px] rounded-lg border border-border bg-surface p-4 shadow-card anim-rise" aria-label="Corte repartido">
      <div className="t-small font-semibold text-muted">Corte del {cut.scheduled_local}</div>
      <div className="t-amount-xl money">{counting === null ? cut.base.display : fmtMinor(counting, cut.base.currency)}</div>
      <p className="t-small text-muted">{payers ? `Cobros: ${payers}` : "Lo cobrado en el período"}</p>
      {onCollection && cut.collections.some((c) => c.belo_ref) && (
        <ul className="mt-2 divide-y divide-border" aria-label="Cobros de este corte">
          {cut.collections
            .filter((c) => c.belo_ref)
            .map((c) => (
              <li key={c.movement_id} className="flex items-center justify-between gap-3 py-1">
                <span className="min-w-0 t-small">
                  <span className="block truncate font-medium">{c.payer_label ?? "Cobro"}</span>
                  <span className="money block text-muted">{c.amount.display}</span>
                </span>
                <Button compact variant="ghost" onClick={() => onCollection(c)}>
                  Ver detalle
                </Button>
              </li>
            ))}
        </ul>
      )}
      <p className="mt-2 t-small">{cut.explanation}</p>
      <p className="mt-2 flex items-start gap-1.5 t-caption text-muted">
        <Clock size={14} className="mt-px shrink-0" aria-hidden />
        <span>
          <strong className="font-semibold text-text">{demo ? "Corte de prueba" : "Corte según tu plan"}</strong>
          {demo && " · En tu plan, Elo corre solo en las fechas que firmaste."}
        </span>
      </p>
      <SplitBar cut={cut} shown={shown} bufferShown={bufferShown} />
    </section>
  );
}
