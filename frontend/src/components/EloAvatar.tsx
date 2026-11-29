import { useEffect, useRef } from "react";
import anim from "../assets/elo/elo-anim.webp";
import poster from "../assets/elo/elo-anim-poster.webp";
import base from "../assets/elo/elo-base.webp";
import base2x from "../assets/elo/elo-base@2x.webp";
import { useReducedMotion } from "../lib/useReducedMotion";

// Medidas del archivo animado (las fija scripts/avatar.py al recortar): se declaran para que el layout no salte.
const FIGURE_W = 243;
const FIGURE_H = 339;

type Props = {
  /** `figure`: cuerpo entero con su animación. `chip`: la cabeza en un círculo (modo compacto). */
  variant: "figure" | "chip";
  /** Cada cambio de este valor hace un asentimiento corto (cambio de paso). */
  nodKey?: string;
  /** Salto de celebración, una vez. */
  jump?: boolean;
  /** Primera pantalla del asistente: entra con rebote y carga con prioridad. */
  priority?: boolean;
};

/**
 * Elo. La figura es el WebP animado que trae su propio movimiento; con «reducir movimiento» se usa su primer cuadro.
 * Es decorativa (`alt=""`): lo que dice Elo está en el globo.
 */
export function EloAvatar({ variant, nodKey, jump, priority }: Props) {
  const reduced = useReducedMotion();
  const box = useRef<HTMLDivElement>(null);
  const shown = useRef(nodKey);

  useEffect(() => {
    const el = box.current;
    if (shown.current === nodKey) return; // al montar entra con rebote: el asentimiento es solo para los cambios de paso
    shown.current = nodKey;
    if (!el || reduced || !nodKey) return;
    el.classList.remove("elo-nod");
    void el.offsetWidth; // reinicia la animación aunque la clase ya estuviera puesta
    el.classList.add("elo-nod");
  }, [nodKey, reduced]);

  if (variant === "chip")
    return (
      <span
        aria-hidden
        className="inline-flex shrink-0 overflow-hidden rounded-full border-2 border-border bg-primary-soft"
        style={{ width: "var(--elo-h-compact)", height: "var(--elo-h-compact)" }}
      >
        <img
          src={base}
          srcSet={`${base} 285w, ${base2x} 571w`}
          sizes="144px"
          alt=""
          width={285}
          height={480}
          decoding="async"
          className="size-full max-w-none object-cover"
          style={{ objectPosition: "50% 0%", transform: "translate(5px, 4px) scale(1.7)", transformOrigin: "42% 0%" }}
        />
      </span>
    );

  return (
    <div ref={box} className={`${reduced ? "" : "elo-enter"} ${jump && !reduced ? "elo-jump" : ""}`}>
      <img
        src={reduced ? poster : anim}
        alt=""
        width={FIGURE_W}
        height={FIGURE_H}
        loading="eager"
        decoding="async"
        {...(priority ? ({ fetchpriority: "high" } as object) : {})}
        className="elo-fade block max-w-none select-none"
        style={{ height: "var(--elo-h)", width: "auto" }}
        draggable={false}
      />
    </div>
  );
}
