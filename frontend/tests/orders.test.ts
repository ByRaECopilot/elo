// Lógica pura de «Pídele algo a Elo». Corre con `npm test` (node:test).
import assert from "node:assert/strict";
import { test } from "node:test";
import { MAX_ORDER_CHARS, ORDER_EXAMPLE, canSendOrder, liveIntent, looksLikeAccountNumber, orderTone } from "../src/lib/orders.ts";
import type { Intent, OrderReply } from "../src/api/types.ts";

const intent = (status: Intent["status"]) => ({ id: "i1", status, order: true }) as unknown as Intent;
const reply = (over: Partial<OrderReply>): OrderReply => ({ kind: "approval", message: "m", register: false, intent: intent("pending_approval"), ...over });

test("la orden de ejemplo de la guía cabe en la caja y se puede mandar", () => {
  assert.ok(ORDER_EXAMPLE.length < MAX_ORDER_CHARS);
  assert.equal(canSendOrder(ORDER_EXAMPLE, false), true);
});

test("no se manda vacía, demasiado larga ni con otra orden en camino", () => {
  assert.equal(canSendOrder("", false), false);
  assert.equal(canSendOrder("   hola ", false), false);
  assert.equal(canSendOrder("x".repeat(MAX_ORDER_CHARS + 1), false), false);
  assert.equal(canSendOrder(ORDER_EXAMPLE, true), false);
});

test("el tono de cada respuesta: armada o propuesta, frenada o rechazada, o falta un dato", () => {
  assert.equal(orderTone("approval"), "ok");
  assert.equal(orderTone("proposed"), "ok");
  assert.equal(orderTone("blocked"), "stop");
  assert.equal(orderTone("new_account"), "stop");
  assert.equal(orderTone("unavailable"), "stop");
  assert.equal(orderTone("asked"), "ask");
});

test("la tarjeta sigue lo que el store sabe de la orden", () => {
  const r = reply({});
  assert.equal(liveIntent(r, [])?.status, "pending_approval");
  assert.equal(liveIntent(r, [intent("executed")])?.status, "executed");
  assert.equal(liveIntent(reply({ intent: null }), [intent("executed")]), null);
  assert.equal(liveIntent(null, []), null);
});

test("un número de cuenta en la orden se nota antes de mandarla", () => {
  assert.equal(looksLikeAccountNumber("Paga 200 dólares a la cuenta 0170000000000099999999"), true);
  assert.equal(looksLikeAccountNumber("Paga a +51 999 888 777"), true);
  assert.equal(looksLikeAccountNumber("Mándale 10.000.000 pesos a mi mamá"), false);
  assert.equal(looksLikeAccountNumber(ORDER_EXAMPLE), false);
});

// ------------------------------------------------------------------ «Probar una orden» deja el estado listo
import { ORDER_EXAMPLE_MINOR, orderPrep } from "../src/lib/orders.ts";

const m = (amount_minor: number) => ({ amount_minor });
const app = (collected: number, cap: number, committed: number, cut: string | null) => ({
  month: { collected: m(collected), support_cap: m(cap), support_committed: m(committed) },
  latest_cut: cut ? { outcome: cut } : null,
});

test("sin cobros ni corte faltan los dos cobros de la guía antes de simular el corte", () => {
  assert.deepEqual(orderPrep(app(0, 30_000, 0, null)), { ready: false, payers: ["us_client", "freelance_project"] });
});

test("con el cobro del cliente solo falta el freelance; con los dos cobros pero sin corte, ninguno", () => {
  assert.deepEqual(orderPrep(app(120_000, 18_000, 0, null)).payers, ["freelance_project"]);
  assert.deepEqual(orderPrep(app(200_000, 30_000, 0, null)), { ready: false, payers: [] });
});

test("con el corte hecho y espacio bajo el tope de apoyo, la orden de ejemplo pasa", () => {
  assert.equal(orderPrep(app(200_000, 30_000, 16_572, "planned")).ready, true);
  assert.equal(orderPrep(app(200_000, 30_000, 30_000 - ORDER_EXAMPLE_MINOR, "planned")).ready, true);
});

test("con el corte hecho pero el tope ya comprometido, la guía vuelve a preparar el estado", () => {
  const got = orderPrep(app(120_000, 18_000, 16_572, "planned"));
  assert.deepEqual(got, { ready: false, payers: ["freelance_project"] });
  assert.equal(orderPrep(app(200_000, 30_000, 30_000 - ORDER_EXAMPLE_MINOR + 1, "planned")).ready, false);
});

test("sin estado cargado no hay nada que preparar", () => {
  assert.deepEqual(orderPrep(null), { ready: false, payers: [] });
});
