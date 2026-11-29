import assert from "node:assert/strict";
import { test } from "node:test";
import { usdToMinor, whenText } from "../src/lib/bag.ts";

test("el monto de la bolsa se lee en USD con punto o coma y pide al menos USD 1", () => {
  assert.equal(usdToMinor("100"), 10_000);
  assert.equal(usdToMinor("100,50"), 10_050);
  assert.equal(usdToMinor("12.345"), 1_235);
  assert.equal(usdToMinor("0,99"), null);
  assert.equal(usdToMinor(""), null);
  assert.equal(usdToMinor("abc"), null);
});

test("la próxima revisión se dice en la zona de la persona: hoy, mañana o el día", () => {
  const now = new Date("2026-11-28T15:00:00Z"); // sábado 10:00 en Lima
  assert.equal(whenText("2026-11-29T08:00:00Z", "America/Lima", now), "mañana 03:00");
  assert.equal(whenText("2026-11-28T23:00:00Z", "America/Lima", now), "hoy 18:00");
  assert.match(whenText("2026-12-05T08:00:00Z", "America/Lima", now), /03:00$/);
});
