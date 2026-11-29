// Orden de reparto: predefinidos, «Personalizado» y movimiento de filas. Corre con `npm test` (node:test).
import assert from "node:assert/strict";
import { test } from "node:test";
import { ORDERS, choiceOf, moveBucket, moveItem, rowIndexAt, supportBeforePayments } from "../src/lib/priorityOrder.ts";

test("los dos predefinidos se reconocen y cualquier otra permutación es «Personalizado»", () => {
  assert.equal(choiceOf(ORDERS.end), "end");
  assert.equal(choiceOf(ORDERS.first), "first");
  assert.equal(choiceOf(["obligations", "savings", "team", "support", "buffer"]), "custom");
});

test("al mover filas el conmutador pasa solo a «Personalizado» y vuelve al predefinido cuando el orden coincide", () => {
  const moved = moveBucket(ORDERS.end, "savings", "obligations");
  assert.deepEqual(moved, ["savings", "obligations", "team", "support", "buffer"]);
  assert.equal(choiceOf(moved), "first");
  const custom = moveBucket(ORDERS.end, "buffer", "team");
  assert.equal(choiceOf(custom), "custom");
  assert.equal(choiceOf(moveBucket(custom, "buffer", "support")), "end");
});

test("moveItem no toca la lista original ni acepta posiciones fuera de rango", () => {
  const a = [1, 2, 3];
  assert.deepEqual(moveItem(a, 0, 2), [2, 3, 1]);
  assert.deepEqual(a, [1, 2, 3]);
  assert.deepEqual(moveItem(a, 0, 5), [1, 2, 3]);
  assert.deepEqual(moveItem(a, -1, 1), [1, 2, 3]);
});

test("el puntero elige la fila sobre la que está; fuera de la lista, la primera o la última", () => {
  const rows = [
    { top: 0, bottom: 70 },
    { top: 70, bottom: 140 },
    { top: 140, bottom: 210 },
  ];
  assert.equal(rowIndexAt(rows, 10), 0);
  assert.equal(rowIndexAt(rows, 100), 1);
  assert.equal(rowIndexAt(rows, -30), 0);
  assert.equal(rowIndexAt(rows, 900), 2);
  assert.equal(rowIndexAt([], 5), -1);
});

test("apoyo antes que los pagos es el único orden que el servidor pide reconocer", () => {
  assert.equal(supportBeforePayments(ORDERS.end), false);
  assert.equal(supportBeforePayments(ORDERS.first), false);
  assert.equal(supportBeforePayments(["support", "obligations", "team", "buffer", "savings"]), true);
});
