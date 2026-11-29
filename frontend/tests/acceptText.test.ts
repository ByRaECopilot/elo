// La aceptación escrita de «Asistente activo» / «Repartir ahora» y los mensajes del reparto.
import assert from "node:assert/strict";
import { test } from "node:test";
import { MONEY_HINT, MONEY_WARNING, acceptMatches, acceptTextFor, normalizeAccept } from "../src/lib/acceptText.ts";
import { normalizeAcceptance } from "../src/lib/transferAcceptance.ts";
import { cutNowMessage } from "../src/lib/cutNow.ts";
import type { RunNowResult } from "../src/api/types";

test("el texto pedido lleva el monto con punto, dos decimales y la moneda", () => {
  assert.equal(acceptTextFor(16572), "Acepto transferir 165.72 USDT a otras cuentas");
  assert.equal(acceptTextFor(120000), "Acepto transferir 1200.00 USDT a otras cuentas");
  assert.equal(acceptTextFor(5), "Acepto transferir 0.05 USDT a otras cuentas");
});

test("mayúsculas y espacios no cuentan; el monto y la moneda sí; es la misma comparación que al aprobar", () => {
  const expected = acceptTextFor(16572);
  assert.ok(acceptMatches(expected, expected));
  assert.ok(acceptMatches("  ACEPTO   transferir 165.72 usdt A otras CUENTAS ", expected));
  for (const bad of [
    "",
    "acepto",
    "Acepto transferir 165.73 USDT a otras cuentas",
    "Acepto transferir 165.72 USD a otras cuentas",
    "Acepto transferir 165.72 (USDT) a otras cuentas",
    "Acepto transferir 165.72 USDT a otras cuentas.",
  ]) {
    assert.ok(!acceptMatches(bad, expected), bad);
  }
  assert.equal(normalizeAccept("  A   B "), "a b");
  assert.equal(normalizeAccept("Acepto transferir 5.00 USDT"), normalizeAcceptance("acepto  TRANSFERIR 5.00 usdt"));
});

test("sin texto esperado el botón nunca se habilita", () => {
  assert.ok(!acceptMatches("lo que sea", null));
  assert.ok(!acceptMatches("", undefined));
  assert.ok(!acceptMatches("", ""));
});

test("el aviso en rojo dice lo que dijo el dueño", () => {
  assert.equal(MONEY_WARNING, "CON ESTA OPERACIÓN SE MOVERÁ REALMENTE TU DINERO");
  assert.equal(MONEY_HINT, "Si quieres probar, puedes configurar montos pequeños y ver la transacción operando.");
});

const cut = (pending: number) => ({ pending_approvals: pending }) as RunNowResult["cut"];
const result = (outcome: RunNowResult["outcome"], pending = 0): RunNowResult => ({ outcome, error_code: null, cut: cut(pending), next_cut: null });

test("el toast del reparto dice qué pasó y cuántos pagos esperan el OK", () => {
  assert.equal(cutNowMessage(result("planned")), "Listo: repartí lo cobrado según tu plan.");
  assert.equal(cutNowMessage(result("planned", 1)), "Listo: repartí lo cobrado según tu plan. Un pago espera tu OK.");
  assert.equal(cutNowMessage(result("planned", 3)), "Listo: repartí lo cobrado según tu plan. 3 pagos esperan tu OK.");
  assert.equal(cutNowMessage({ outcome: "no_income", error_code: null, cut: null, next_cut: null }), "No hay cobros por repartir todavía.");
  assert.match(cutNowMessage(result("paused")), /en pausa/);
  assert.match(cutNowMessage(result("error")), /No moví nada/);
});
