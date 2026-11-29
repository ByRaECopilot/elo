import { PROGRESS_SEGMENTS, progressIndex, type StepSlug } from "../../lib/onboarding";

/** Una barra de segmentos: los hechos y el actual en `primary`, el resto en gris. El segmento nuevo se rellena una vez. */
export function StepProgress({ slug }: { slug: StepSlug }) {
  const now = progressIndex(slug);
  return (
    <div
      role="progressbar"
      aria-label="Avance del asistente"
      aria-valuemin={1}
      aria-valuemax={PROGRESS_SEGMENTS}
      aria-valuenow={now}
      aria-valuetext={slug === "listo" ? "Terminado" : `Paso ${now} de ${PROGRESS_SEGMENTS}`}
      className="flex items-center gap-1.5"
    >
      {Array.from({ length: PROGRESS_SEGMENTS }, (_, i) => {
        const n = i + 1;
        const reached = n <= now;
        return (
          <span key={n} className="relative h-1 w-6 overflow-hidden rounded-full bg-border-strong">
            {reached && <span key={`${n}-${now === n}`} className={`absolute inset-0 rounded-full bg-primary ${n === now ? "seg-fill" : ""}`} />}
          </span>
        );
      })}
    </div>
  );
}
