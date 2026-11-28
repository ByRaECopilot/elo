import { useEffect, useState } from "react";
import { mmss } from "../lib/format";

const R = 24;
const C = 2 * Math.PI * R;

/** Segundos que quedan según el reloj del SERVIDOR: `expires_at` menos la hora del servidor estimada. */
export function secondsLeft(expiresAt: string, serverOffsetMs: number) {
  return (Date.parse(expiresAt) - (Date.now() + serverOffsetMs)) / 1000;
}

/** Hace re-renderizar cada segundo y al volver a la pestaña. */
function useTick() {
  const [, setTick] = useState(0);
  useEffect(() => {
    const bump = () => setTick((t) => t + 1);
    const id = window.setInterval(bump, 1000);
    document.addEventListener("visibilitychange", bump);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", bump);
    };
  }, []);
}

/** Segundos restantes, recalculados cada segundo y al volver a la pestaña. */
export function useSecondsLeft(expiresAt: string, serverOffsetMs: number) {
  useTick();
  return secondsLeft(expiresAt, serverOffsetMs);
}

/** Segundos que faltan para una marca de reloj (ms); `null` si no hay marca. */
export function useSecondsUntil(deadlineMs: number | null) {
  useTick();
  return deadlineMs === null ? null : (deadlineMs - Date.now()) / 1000;
}

/**
 * Anillo + mm:ss. Ámbar constante (informa, no apura). Se recalcula desde `expires_at` en cada tic y al
 * volver a la pestaña, así que no acumula deriva. Anuncia a lectores solo en 5:00, 1:00 y 0:00.
 */
export function Countdown({
  expiresAt,
  expiresLocal,
  serverOffsetMs,
  windowMinutes,
  onExpire,
}: {
  expiresAt: string;
  expiresLocal: string;
  serverOffsetMs: number;
  /** Plazo total del OK (`approval.window_minutes`): el anillo se vacía en ese tiempo. */
  windowMinutes: number;
  onExpire?: () => void;
}) {
  const left = useSecondsLeft(expiresAt, serverOffsetMs);

  const expired = left <= 0;
  useEffect(() => {
    if (expired) onExpire?.();
    // onExpire se invoca una vez al cruzar 0.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [expired]);

  const progress = Math.max(0, Math.min(1, left / (windowMinutes * 60)));
  const announce = expired ? "El OK caducó." : left <= 60 ? "Queda 1 minuto." : left <= 300 ? "Quedan 5 minutos." : "";

  return (
    <div className="flex items-center gap-3">
      <div role="timer" aria-live="off" aria-label={`Quedan ${mmss(left)}`} className="relative size-14 shrink-0">
        <svg viewBox="0 0 56 56" className="size-14 -rotate-90" aria-hidden>
          <circle cx="28" cy="28" r={R} fill="none" stroke="var(--visto-bd)" strokeWidth="4" />
          <circle
            cx="28"
            cy="28"
            r={R}
            fill="none"
            stroke="var(--visto-fg)"
            strokeWidth="4"
            strokeLinecap="round"
            strokeDasharray={C}
            strokeDashoffset={C * (1 - progress)}
            style={{ transition: "stroke-dashoffset 1s linear" }}
          />
        </svg>
        <span className="money absolute inset-0 flex items-center justify-center text-[13px] font-bold text-visto">
          {mmss(left)}
        </span>
      </div>
      <span className="sr-only" aria-live="polite">
        {announce}
      </span>
      <div className="t-small text-muted">
        <div>Vence a las {expiresLocal}</div>
        {!expired && left < 120 && <div>Quedan menos de 2 minutos.</div>}
      </div>
    </div>
  );
}
