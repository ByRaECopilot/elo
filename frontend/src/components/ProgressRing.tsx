const R = 19;
const CIRC = 2 * Math.PI * R;

/** Anillo de avance N de TOTAL: SVG de 44 px que arranca arriba. El valor final se pinta directo con «reducir movimiento». */
export function ProgressRing({ done, total, label }: { done: number; total: number; label: string }) {
  const offset = CIRC * (1 - Math.min(1, Math.max(0, done / total)));
  return (
    <span role="img" aria-label={label} className="relative inline-flex size-11 shrink-0 items-center justify-center">
      <svg width="44" height="44" viewBox="0 0 44 44" aria-hidden className="-rotate-90">
        <circle cx="22" cy="22" r={R} fill="none" stroke="var(--border)" strokeWidth="4" />
        <circle
          cx="22"
          cy="22"
          r={R}
          fill="none"
          stroke="var(--primary)"
          strokeWidth="4"
          strokeLinecap="round"
          strokeDasharray={CIRC}
          strokeDashoffset={offset}
          className="ring-progress"
        />
      </svg>
      <span aria-hidden className="t-caption absolute font-bold">
        {done}/{total}
      </span>
    </span>
  );
}
