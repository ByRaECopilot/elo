// Textos del borrador de «Cuéntame tu plan». Corre con `npm test` (node:test).
import assert from "node:assert/strict";
import { test } from "node:test";
import { EXAMPLE_PLAN, supportTitle, thresholdState } from "../src/screens/tell/draftText.ts";

test("un umbral 0 no se confunde con «sin definir»", () => {
  assert.equal(thresholdState(""), "unset");
  assert.equal(thresholdState("  "), "unset");
  assert.equal(thresholdState("abc"), "unset");
  assert.equal(thresholdState("0"), "zero");
  assert.equal(thresholdState("0,0"), "zero");
  assert.equal(thresholdState("150"), "ok");
  assert.equal(thresholdState("12,5"), "ok");
});

test("el nombre que escribió la persona («mamá») no se pierde mientras no elija a alguien registrado", () => {
  assert.equal(supportTitle(undefined, "mamá", "remedios"), "mamá (elige a la persona registrada) · remedios");
  assert.equal(supportTitle("Graciela", "mamá", "remedios"), "Graciela · remedios");
  assert.equal(supportTitle(undefined, undefined, ""), "Beneficiario");
});

test("el ejemplo de Lucía cabe en la caja y trae todo lo que el plan necesita", () => {
  assert.ok(EXAMPLE_PLAN.length < 600);
  for (const part of ["1.800", "día 5", "150", "día 10", "Graciela", "ARS 90.000", "Tomás", "ARS 200.000", "15 %", "USD 300", "30 %", "USD 1.200", "USD 100", "18:00"])
    assert.ok(EXAMPLE_PLAN.includes(part), part);
});
