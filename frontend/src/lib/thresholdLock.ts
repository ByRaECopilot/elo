// El umbral de confirmación solo se cambia una vez cada 24 horas (la regla la aplica el servidor al firmar; aquí solo se
// muestra y se evita ofrecer un guardado que el servidor va a rechazar). Sin React: se prueba con node:test.

/** Código con que el servidor rechaza un cambio de umbral antes de tiempo. */
export const THRESHOLD_COOLDOWN = "THRESHOLD_COOLDOWN";

/** Se dice antes de firmar el primer tope (onboarding): una vez firmado, el plazo ya corre. */
export const THRESHOLD_LOCK_NOTE = "Este tope solo se puede cambiar una vez cada 24 horas.";

type WithLock = { threshold_change_available_at?: string | null };
type Detail = { path: string; code: string; available_at?: string };

/** Hasta cuándo (ISO) no se puede cambiar el umbral, o null si ya se puede (o aún no hay plan firmado). */
export function thresholdLockedUntil(view: WithLock | null | undefined, nowMs: number): string | null {
  const at = view?.threshold_change_available_at;
  if (!at) return null;
  const ms = Date.parse(at);
  return Number.isFinite(ms) && nowMs < ms ? at : null;
}

/** «dom 29 nov, 10:00» en la zona del plan. */
export function lockStamp(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat("es", {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone,
  })
    .format(new Date(iso))
    .replace(/\./g, "");
}

export function thresholdLockNote(availableAtIso: string, timeZone: string): string {
  return `Podrás cambiar tu tope desde ${lockStamp(availableAtIso, timeZone)}`;
}

/** El aviso del servidor al firmar con un umbral distinto antes de tiempo; null si el error es otro. */
export function thresholdCooldownMessage(code: string, details: Detail[] | undefined, timeZone: string): string | null {
  if (code !== THRESHOLD_COOLDOWN) return null;
  const at = details?.find((d) => d.code === THRESHOLD_COOLDOWN)?.available_at;
  const when = at ? `. ${thresholdLockNote(at, timeZone)}.` : ".";
  return `Tu tope para pedir OK solo se puede cambiar una vez cada 24 horas${when} Puedes firmar el resto del plan con el tope actual.`;
}
