import { useEffect, useState } from "react";
import { useReducedMotion } from "../lib/useReducedMotion";

const PIECES = 36;
const LIFETIME_MS = 2300;
const COLORS = ["var(--confetti-1)", "var(--confetti-2)", "var(--confetti-3)", "var(--confetti-4)"];

type Piece = { dx: number; dy: number; rot: number; dur: number; delay: number; color: string; round: boolean };

const between = (a: number, b: number) => a + Math.random() * (b - a);

const makePieces = (): Piece[] =>
  Array.from({ length: PIECES }, (_, i) => ({
    dx: between(-150, 150),
    dy: between(160, 420),
    rot: between(-540, 540),
    dur: between(1400, 2000),
    delay: 120,
    color: COLORS[i % COLORS.length],
    round: i % 2 === 0,
  }));

/**
 * Confeti de una sola vez, CSS puro: 36 piezas que caen desde un punto sobre el globo y se desmontan solas.
 * Con «reducir movimiento» no se monta (el logro lo dice el texto y el check estático).
 */
export function Confetti({ top = "28%" }: { top?: string }) {
  const reduced = useReducedMotion();
  const [alive, setAlive] = useState(true);
  const [pieces] = useState(makePieces);

  useEffect(() => {
    const t = window.setTimeout(() => setAlive(false), LIFETIME_MS);
    return () => window.clearTimeout(t);
  }, []);

  if (reduced || !alive) return null;
  return (
    <div aria-hidden className="pointer-events-none fixed inset-0 z-[60] overflow-hidden">
      {pieces.map((p, i) => (
        <span
          key={i}
          className="confetti-piece"
          style={
            {
              "--dx": `${p.dx}px`,
              "--dy": `${p.dy}px`,
              "--rot": `${p.rot}deg`,
              "--dur": `${p.dur}ms`,
              "--delay": `${p.delay}ms`,
              "--top": top,
              width: p.round ? 6 : 8,
              height: p.round ? 6 : 4,
              borderRadius: p.round ? 1 : 0,
              background: p.color,
            } as React.CSSProperties
          }
        />
      ))}
    </div>
  );
}
