// Lógica pura de la aceptación escrita de una transferencia real. Corre con `npm test` (node:test).
import assert from "node:assert/strict";
import { test } from "node:test";
import { acceptanceMatches, normalizeAcceptance } from "../src/lib/transferAcceptance.ts";

const PHRASE = "Acepto transferir 5.00 USDT a otras cuentas";

test("coincide ignorando mayúsculas y espacios de más", () => {
  assert.equal(acceptanceMatches(PHRASE, PHRASE), true);
  assert.equal(acceptanceMatches("  acepto   TRANSFERIR 5.00 usdt a otras cuentas  ", PHRASE), true);
  assert.equal(normalizeAcceptance(" A  b "), "a b");
});

test("no coincide con otro monto, otra moneda o texto parcial", () => {
  assert.equal(acceptanceMatches("Acepto transferir 50.00 USDT a otras cuentas", PHRASE), false);
  assert.equal(acceptanceMatches("Acepto transferir 5.00 USD a otras cuentas", PHRASE), false);
  assert.equal(acceptanceMatches("Acepto transferir 5.00 USDT", PHRASE), false);
  assert.equal(acceptanceMatches("", PHRASE), false);
});

test("sin frase de la orden nunca coincide", () => {
  assert.equal(acceptanceMatches("", null), false);
  assert.equal(acceptanceMatches("", ""), false);
  assert.equal(acceptanceMatches("algo", undefined), false);
});
