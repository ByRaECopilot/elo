// El dinero que viene de la API se pinta con `Money.display`, sin tocarlo. Este formateador existe solo
// para las reglas del mandato (MandateRules trae unidades mínimas, sin `display`) y el formulario.

const SYMBOL: Record<string, string> = { PEN: "S/" };

export function fmtMinor(minor: number, currency: string): string {
  const sym = SYMBOL[currency] ?? currency;
  const whole = Math.floor(Math.abs(minor) / 100);
  const cents = Math.abs(minor) % 100;
  const int = String(whole).replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  const sign = minor < 0 ? "-" : "";
  return `${sym} ${sign}${int}${cents ? `,${String(cents).padStart(2, "0")}` : ""}`;
}

export function fmtBps(bps: number): string {
  const n = bps / 100;
  return `${Number.isInteger(n) ? n : n.toLocaleString("es", { maximumFractionDigits: 1 })} %`;
}

export const hhmm = (iso: string) =>
  new Date(iso).toLocaleTimeString("es", { hour: "2-digit", minute: "2-digit", hour12: false });

export function dayMonth(iso: string): string {
  const d = new Date(iso);
  return `${d.getDate()} ${d.toLocaleDateString("es", { month: "short" }).replace(".", "")}.`;
}

export function monthTitle(month: string): string {
  const [y, m] = month.split("-").map(Number);
  const name = new Date(y, m - 1, 1).toLocaleDateString("es", { month: "long" });
  return `${name.charAt(0).toUpperCase()}${name.slice(1)} ${y}`;
}

export const mmss = (totalSeconds: number) => {
  const s = Math.max(0, Math.ceil(totalSeconds));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
};

/** Conversión entre lo que se teclea en el formulario (unidades) y lo que viaja (unidades mínimas). */
export const majorToMinor = (v: number) => Math.round(v * 100);
export const minorToMajor = (v: number) => v / 100;

/** Segundos → "2 d 3 h", "4 h 05 min", "12 min 30 s" o "45 s": lo justo para una cuenta regresiva legible. */
export function fmtCountdown(totalSeconds: number): string {
  const s = Math.max(0, Math.ceil(totalSeconds));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  if (d > 0) return `${d} d ${h} h`;
  if (h > 0) return `${h} h ${String(m).padStart(2, "0")} min`;
  if (m > 0) return `${m} min ${String(sec).padStart(2, "0")} s`;
  return `${sec} s`;
}

const WEEKDAY = ["", "lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"];

/** Los cortes del plan en una frase: "el 15 y a fin de mes, 18:00". */
export function describeCuts(rules: { kind: string; weekday?: number; day?: number; time: string }[]): string {
  if (!rules.length) return "sin cortes definidos";
  const parts = rules.map((r) =>
    r.kind === "weekly" ? `cada ${WEEKDAY[r.weekday ?? 1]}` : r.kind === "monthly_day" ? `el ${r.day}` : "a fin de mes",
  );
  const times = [...new Set(rules.map((r) => r.time))];
  const list = parts.length > 1 ? `${parts.slice(0, -1).join(", ")} y ${parts[parts.length - 1]}` : parts[0];
  return `${list}, ${times.join(" / ")}`;
}

/**
 * Monto decimal de belo (string) -> texto. Solo manipula el texto: un string decimal nunca pasa por `Number`,
 * así no se pierde precisión. Mínimo 2 decimales, hasta 8 (cripto); miles con punto y decimales con coma.
 */
export function fmtDecimal(amount: string | null): string {
  if (amount === null || !/^-?\d+(\.\d+)?$/.test(amount)) return "—";
  const neg = amount.startsWith("-");
  const [whole, frac = ""] = amount.replace("-", "").split(".");
  const trimmed = frac.slice(0, 8).replace(/0+$/, "").padEnd(2, "0");
  const int = whole.replace(/^0+(?=\d)/, "").replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return `${neg ? "-" : ""}${int},${trimmed}`;
}
