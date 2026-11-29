// F-33: el umbral de OK se cambia una vez cada 24 h. La pantalla solo muestra la espera que fija el servidor.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import {
  THRESHOLD_COOLDOWN,
  THRESHOLD_LOCK_NOTE,
  thresholdCooldownMessage,
  thresholdLockedUntil,
  thresholdLockNote,
} from "../src/lib/thresholdLock.ts";

const AT = "2026-11-29T15:00:00.000Z"; // 10:00 en Lima
const T = Date.parse(AT);

test("en espera: devuelve la hora desde la que se puede cambiar", () => {
  assert.equal(thresholdLockedUntil({ threshold_change_available_at: AT }, T - 1), AT);
});

test("a la hora exacta ya no hay espera (el servidor acepta a las 24 h)", () => {
  assert.equal(thresholdLockedUntil({ threshold_change_available_at: AT }, T), null);
});

test("sin plan firmado, sin fecha o con fecha ilegible no hay espera", () => {
  assert.equal(thresholdLockedUntil(null, T), null);
  assert.equal(thresholdLockedUntil({ threshold_change_available_at: null }, T), null);
  assert.equal(thresholdLockedUntil({}, T), null);
  assert.equal(thresholdLockedUntil({ threshold_change_available_at: "mañana" }, T), null);
});

test("la nota dice desde cuándo, con fecha y hora en la zona del plan", () => {
  const note = thresholdLockNote(AT, "America/Lima");
  assert.match(note, /^Podrás cambiar tu tope desde /);
  assert.match(note, /10:00/);
  assert.match(note, /29/);
  assert.match(thresholdLockNote(AT, "UTC"), /15:00/);
});

test("el rechazo del servidor se traduce con la fecha; otro error no", () => {
  const msg = thresholdCooldownMessage(THRESHOLD_COOLDOWN, [{ path: "approval_threshold_minor", code: THRESHOLD_COOLDOWN, available_at: AT }], "America/Lima");
  assert.ok(msg);
  assert.match(msg, /una vez cada 24 horas/);
  assert.match(msg, /Podrás cambiar tu tope desde .*10:00/);
  assert.equal(thresholdCooldownMessage("MANDATE_INVALID", [], "America/Lima"), null);
});

test("sin fecha en el detalle el aviso sigue siendo legible", () => {
  const msg = thresholdCooldownMessage(THRESHOLD_COOLDOWN, undefined, "America/Lima");
  assert.ok(msg);
  assert.doesNotMatch(msg, /undefined|Podrás cambiar/);
});

test("el paso del tope del onboarding avisa de la espera de 24 h antes de firmar", () => {
  assert.equal(THRESHOLD_LOCK_NOTE, "Este tope solo se puede cambiar una vez cada 24 horas.");
  const step = readFileSync("src/screens/onboarding/SignStep.tsx", "utf8");
  assert.ok(step.includes("{THRESHOLD_LOCK_NOTE}"), "SignStep debe mostrar la nota");
  assert.ok(step.indexOf("{THRESHOLD_LOCK_NOTE}") < step.indexOf("Firmar mi plan"), "la nota va antes del botón de firmar");
});
