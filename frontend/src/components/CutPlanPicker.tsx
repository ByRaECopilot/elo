import { Check } from "lucide-react";
import type { ReactNode, Ref } from "react";
import { CUT_CHOICES, CUT_HOURS, cutExplain, timeOf, type CutChoice } from "../lib/cutPlan";

type Props = {
  choice: CutChoice | "custom";
  day: number;
  /** «HH:MM» de todos los cortes (las tres opciones); ausente = 18:00. */
  time?: string | null;
  /** Rótulo de la opción «personalizado» (cortes que no encajan en las tres opciones); sin él, la opción no se muestra. */
  customLabel?: string;
  onChoice: (c: CutChoice | "custom") => void;
  onDay: (d: number) => void;
  onTime: (t: string) => void;
  boxRef?: Ref<HTMLDivElement>;
  /** Tarjeta de sección del editor del plan (título grande); por defecto, el recuadro del asistente. */
  card?: boolean;
  /** Lo que va al pie de la tarjeta (en el plan firmado: «Asistente activo» y «Repartir ahora»). */
  footer?: ReactNode;
};

const DAYS = Array.from({ length: 28 }, (_, i) => i + 1);

/** «¿Cuándo reparto?»: las tres frecuencias de corte + el día del mes + lo que pasa cuando llega el corte. */
export function CutPlanPicker({ choice, day, time, customLabel, onChoice, onDay, onTime, boxRef, card, footer }: Props) {
  const hour = timeOf(time);
  // Un plan con una hora que no es en punto (09:30) la conserva como opción para no perderla al abrir el editor.
  const hours = CUT_HOURS.includes(hour) ? CUT_HOURS : [...CUT_HOURS, hour].sort();
  const pill = (on: boolean) =>
    `inline-flex min-h-11 items-center gap-1.5 rounded-full border px-4 t-small font-semibold ${
      on ? "border-primary bg-primary-soft text-primary" : "border-border-strong bg-surface"
    }`;
  return (
    <div
      ref={boxRef}
      className={card ? "mb-3 rounded-lg border border-border bg-surface p-4 anim-fade" : "mt-4 rounded-md border border-border p-3"}
    >
      <h3 id="cuts-title" className={card ? "t-h3 mb-2" : "t-small mb-2 font-semibold"}>
        ¿Cuándo reparto?
      </h3>
      <div role="radiogroup" aria-labelledby="cuts-title" className="flex flex-wrap gap-2">
        {customLabel && (
          <button type="button" role="radio" aria-checked={choice === "custom"} onClick={() => onChoice("custom")} className={pill(choice === "custom")}>
            {choice === "custom" && <Check size={16} aria-hidden />} {customLabel}
          </button>
        )}
        {CUT_CHOICES.map((o) => {
          const on = choice === o.key;
          return (
            <button key={o.key} type="button" role="radio" aria-checked={on} onClick={() => onChoice(o.key)} className={pill(on)}>
              {on && <Check size={16} aria-hidden />} {o.label}
            </button>
          );
        })}
      </div>
      {choice === "monthly_day" && (
        <div className="mt-2 flex items-center gap-2">
          <label htmlFor="cut-day" className="t-small font-medium">
            Día del mes
          </label>
          <select
            id="cut-day"
            value={day}
            onChange={(e) => onDay(Number(e.target.value))}
            className="h-11 rounded-md border border-border-strong bg-surface px-3 t-small font-semibold"
          >
            {DAYS.map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>
        </div>
      )}
      {choice !== "custom" && (
        <div className="mt-2 flex items-center gap-2">
          <label htmlFor="cut-time" className="t-small font-medium">
            Hora del corte
          </label>
          <select
            id="cut-time"
            value={hour}
            onChange={(e) => onTime(e.target.value)}
            className="h-11 rounded-md border border-border-strong bg-surface px-3 t-small font-semibold"
          >
            {hours.map((h) => (
              <option key={h} value={h}>
                {h}
              </option>
            ))}
          </select>
        </div>
      )}
      <p className="mt-2 t-small text-muted">
        {cutExplain(hour)} <span className="font-semibold text-bloq">Nunca pago doble lo mismo en el mes.</span>
      </p>
      {footer}
    </div>
  );
}
