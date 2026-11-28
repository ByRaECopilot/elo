// Textos del borrador de «Cuéntame tu plan». Corre con `npm test` (node:test).
import assert from "node:assert/strict";
import { test } from "node:test";
import { supportTitle, thresholdState } from "../src/screens/tell/draftText.ts";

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
  assert.equal(supportTitle(undefined, undefined, ""), "Beneficiario · sin propósito");
});
