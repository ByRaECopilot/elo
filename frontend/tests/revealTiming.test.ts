// Presupuesto de tiempo de la animación del corte. Corre con `npm test` (node:test, sin dependencias nuevas).
import assert from "node:assert/strict";
import { test } from "node:test";
import { REVEAL_BUDGET_MS, revealDurationMs, revealTiming } from "../src/lib/revealTiming.ts";

// Presupuesto total del «Simular corte en 10 s»: lo que sigue a la cuenta regresiva debe quedar < 10 s.
// La espera del polling rápido (1 s) + la ida y vuelta de red (≤ 1 s) se suman a la animación.
const POLL_WAIT_MS = 1000;
const NETWORK_MS = 1000;
const LIMIT_MS = 10_000;

test("la animación del corte de Lucía (5 movimientos + reserva = 6 filas) cabe en el presupuesto", () => {
  for (const reduced of [false, true]) {
    const total = POLL_WAIT_MS + NETWORK_MS + revealDurationMs(6, reduced);
    assert.ok(total < LIMIT_MS, `reduced=${reduced}: ${total} ms`);
  }
});

test("con más filas el ritmo se comprime y el total sigue dentro del presupuesto", () => {
  for (let rows = 1; rows <= 11; rows++) {
    assert.ok(revealDurationMs(rows, false) <= REVEAL_BUDGET_MS, `${rows} filas`);
    assert.ok(revealDurationMs(rows, true) <= REVEAL_BUDGET_MS, `${rows} filas (reducido)`);
  }
});

test("pocas filas no se estiran más que el ritmo original", () => {
  const t = revealTiming(1, false);
  assert.equal(t.stepMs, 2200);
  assert.ok(t.procMs <= 900 && t.procMs < t.stepMs);
  assert.equal(revealTiming(6, true).procMs, 0);
});
