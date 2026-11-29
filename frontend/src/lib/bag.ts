// Utilidades de la bolsa de Elo: puras, sin React (se prueban con `npm test`).

/** «hoy 03:00», «mañana 03:00» o «lun 30 nov 03:00», en la zona de la persona. */
export function whenText(iso: string, timeZone: string, now = new Date()): string {
  const at = new Date(iso);
  const day = (d: Date) => new Intl.DateTimeFormat("en-CA", { timeZone, dateStyle: "short" }).format(d);
  const time = new Intl.DateTimeFormat("es", { timeZone, hour: "2-digit", minute: "2-digit", hour12: false }).format(at);
  const tomorrow = new Date(now.getTime() + 24 * 3600 * 1000);
  if (day(at) === day(now)) return `hoy ${time}`;
  if (day(at) === day(tomorrow)) return `mañana ${time}`;
  const date = new Intl.DateTimeFormat("es", { timeZone, weekday: "short", day: "numeric", month: "short" }).format(at);
  return `${date.replace(/\./g, "")} ${time}`;
}

/** «100», «100,50» -> centavos; null si no es un monto de USD 1 o más. */
export const usdToMinor = (text: string): number | null => {
  const n = Number(text.replace(",", "."));
  return Number.isFinite(n) && n >= 1 && n <= 100_000_000 ? Math.round(n * 100) : null;
};

