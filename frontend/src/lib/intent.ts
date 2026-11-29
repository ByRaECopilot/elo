import type { Intent, MandateRules } from "../api/types";
import type { BadgeStatus } from "../components/StatusBadge";
import { fmtBps, fmtMinor } from "./format";

export function intentTitle(i: Intent): string {
  if (i.order) {
    const to = i.beneficiary?.display_name ?? i.destination?.label ?? "tu destinatario";
    return i.purpose ? `Pedido · ${to} · ${i.purpose}` : `Pedido · ${to}`;
  }
  if (i.team) return `Tu equipo · ${i.beneficiary?.display_name ?? "tu colaborador"} · ${i.purpose ?? "proyecto"}`;
  if (i.kind === "support_transfer") {
    const who = i.beneficiary?.display_name ?? "tu familia";
    return i.purpose ? `Apoyo a ${who} · ${i.purpose}` : `Apoyo a ${who}`;
  }
  if (i.kind === "savings_conversion") return `Ahorro · ${i.purpose ?? i.destination?.label ?? "tu meta"}`;
  return i.purpose ?? i.destination?.label ?? "Pago propio";
}

const CODE_NAMES: Record<string, string> = {
  UNREGISTERED_DESTINATION: "Solo destinos registrados",
  DESTINATION_NOT_VERIFIED: "Cuenta confirmada con palabra secreta",
  DESTINATION_HELD: "Cuenta retenida",
  DESTINATION_REPLACED: "Cuenta reemplazada",
  OVER_MONTHLY_SUPPORT_CAP: "Tope mensual de apoyo",
  OVER_PER_MOVE_CAP: "Tope por movimiento",
  PAUSED: "Asistente en pausa",
  GLOBAL_KILL_SWITCH: "Interruptor general",
  INSUFFICIENT_BALANCE: "Saldo suficiente",
  INSUFFICIENT_AFTER_OBLIGATIONS: "Tus pagos primero",
  FX_QUOTE_UNAVAILABLE: "Cotización disponible",
  BALANCE_UNKNOWN: "Saldo conocido",
};

export function ruleName(i: Intent, rules: MandateRules | null): string {
  const code = i.verdict?.primary_code;
  if (i.order && (!code || code === "NEEDS_APPROVAL_ORDER" || code === "WITHIN_MANDATE")) return "Pedido tuyo";
  if (code && CODE_NAMES[code]) return CODE_NAMES[code];
  if (i.kind === "own_payment") return "Tus pagos";
  if (i.team) return rules ? `Tu equipo · umbral ${fmtMinor(rules.approval_threshold_minor, "USD")}` : "Tu equipo";
  if (i.kind === "savings_conversion")
    return rules ? `Ahorro ${fmtBps(rules.savings.surplus_bps)} del sobrante` : "Ahorro del sobrante";
  return rules ? `Apoyo · umbral ${fmtMinor(rules.approval_threshold_minor, "USD")}` : "Apoyo";
}

/** Una sola insignia: el desenlace si ya lo hay; si no, la clasificación (design-system §2.2). */
export function badgeFor(i: Intent): BadgeStatus {
  switch (i.status) {
    case "executed":
      return "hecho";
    case "pending_approval":
      return "visto";
    case "proposed":
      return "propuesta";
    case "blocked":
    case "failed":
      return "bloqueado";
    case "rejected":
      return "no-enviado";
    case "expired":
      return "caducado";
    default:
      return "en-proceso";
  }
}
