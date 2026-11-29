// Qué muestra la pestaña Plan según el estado de la firma. Corre con `npm test` (node:test).
import assert from "node:assert/strict";
import { test } from "node:test";
import { obligationsLine, planTabView } from "../src/screens/tell/planView.ts";

test("cuenta nueva (sin plan): la pestaña Plan abre directo el formulario, sin pantalla-puerta", () => {
  assert.equal(planTabView({ mandate: null }), "form");
});

test("plan sin reglas legibles: también va al formulario", () => {
  assert.equal(planTabView({ mandate: { rules: null } }), "form");
});

test("plan ya firmado: se ve el plan vigente", () => {
  assert.equal(planTabView({ mandate: { rules: { priority_order: [] } } }), "plan");
});

test("la fila «Tus pagos» suma por moneda, y un plan de solo apoyo dice que no hay pagos propios en vez de «al mes» sin monto", () => {
  assert.equal(obligationsLine([]), "Sin pagos propios");
  assert.equal(obligationsLine([{ pay_currency: "PEN", pay_amount_minor: 180_000 }]), "S/ 1.800 al mes");
  assert.equal(
    obligationsLine([
      { pay_currency: "PEN", pay_amount_minor: 180_000 },
      { pay_currency: "PEN", pay_amount_minor: 15_000 },
      { pay_currency: "USD", pay_amount_minor: 5_000 },
    ]),
    "S/ 1.950 + USD 50 al mes",
  );
});
