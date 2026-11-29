// «Pídele algo a Elo»: lo puro de las órdenes por chat o voz. La lectura de la orden la hace el servidor; aquí solo viven
// el texto de ejemplo, los límites de la caja y lo que decide cómo se muestra cada respuesta.
import type { DemoPayer, Intent, OrderKind, OrderReply } from "../api/types.ts";

/** La orden de ejemplo del botón «Probar una orden» de la guía (la misma del guion de la demo). */
export const ORDER_EXAMPLE = "Mándale 50 dólares a Graciela para remedios";
export const ORDER_PLACEHOLDER = "Ej.: Paga 200 dólares a mi cuenta del BCP";
export const MAX_ORDER_CHARS = 500;
const MIN_ORDER_CHARS = 5;

/** ¿Se puede mandar la caja? Con texto razonable y sin otra orden en camino. */
export function canSendOrder(text: string, busy: boolean): boolean {
  const n = text.trim().length;
  return !busy && n >= MIN_ORDER_CHARS && n <= MAX_ORDER_CHARS;
}

/** Cómo se pinta la respuesta: `ok` (queda armada o propuesta), `stop` (se frenó o se rechazó) o `ask` (falta un dato). */
export type OrderTone = "ok" | "stop" | "ask";
export function orderTone(kind: OrderKind): OrderTone {
  if (kind === "approval" || kind === "proposed") return "ok";
  if (kind === "blocked" || kind === "new_account" || kind === "unavailable") return "stop";
  return "ask";
}

/**
 * La tarjeta de OK que se muestra bajo la caja: la del intent de la respuesta, puesta al día con lo que el store ya sabe de
 * él (aprobado, rechazado, vencido). Solo hay tarjeta mientras la orden espera OK.
 */
export function liveIntent(reply: OrderReply | null, known: readonly Intent[]): Intent | null {
  if (!reply?.intent) return null;
  return known.find((i) => i.id === reply.intent!.id) ?? reply.intent;
}

/** ¿Hay dígitos de cuenta en el texto (8 o más seguidos)? Solo para el aviso previo; el servidor decide de verdad. */
export function looksLikeAccountNumber(text: string): boolean {
  return /(?<![\w.,])\+?\d(?:[ -]?\d){7,}(?![\w])/.test(text);
}

/** Lo que el guardián exige para la orden de ejemplo: USD 50 dentro del tope de apoyo del mes (en centavos). */
export const ORDER_EXAMPLE_MINOR = 5_000;
/** Los dos cobros del guion de la demo (USD 1.200 y USD 800): con ellos repartidos, el tope del mes alcanza para la orden. */
const US_CLIENT_MINOR = 120_000;
const GUIDE_COLLECTED_MINOR = 200_000;

type PrepState = {
  month: { collected: { amount_minor: number }; support_cap: { amount_minor: number }; support_committed: { amount_minor: number } };
  latest_cut: { outcome: string } | null;
};

/**
 * «Probar una orden» en la demo: ¿el estado ya deja pasar la orden de ejemplo? Hace falta un corte con cobros repartidos
 * (sin él el tope de apoyo del mes vale 0 y el guardián la frena) y espacio bajo el tope. Si no, cuáles cobros de la guía
 * faltan antes de simular el corte.
 */
export function orderPrep(app: PrepState | null | undefined): { ready: boolean; payers: DemoPayer[] } {
  if (!app) return { ready: false, payers: [] };
  const room = app.month.support_cap.amount_minor - app.month.support_committed.amount_minor;
  if (app.latest_cut?.outcome === "planned" && room >= ORDER_EXAMPLE_MINOR) return { ready: true, payers: [] };
  const collected = app.month.collected.amount_minor;
  const payers: DemoPayer[] = [];
  if (collected < US_CLIENT_MINOR) payers.push("us_client");
  if (collected < GUIDE_COLLECTED_MINOR) payers.push("freelance_project");
  return { ready: false, payers };
}
