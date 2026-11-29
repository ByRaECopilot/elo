// Visibilidad de las pestañas «Simulación» (demo) y «Configuración» (cuenta real). Corre con `npm test` (node:test).
import assert from "node:assert/strict";
import { test } from "node:test";
import { isDemoSession, showsSettingsTab, showsSimulationTab } from "../src/lib/simulation.ts";

test("la demo ve Simulación y no Configuración", () => {
  assert.equal(showsSimulationTab("demo", true), true);
  assert.equal(showsSettingsTab("demo"), false);
  assert.equal(isDemoSession("demo"), true);
});

test("una cuenta real ve Configuración y nunca Simulación, tenga o no belo conectado", () => {
  assert.equal(showsSimulationTab("owner", true), false);
  assert.equal(showsSettingsTab("owner"), true);
  assert.equal(isDemoSession("owner"), false);
});

test("sin sesión no se ofrece ninguna de las dos", () => {
  for (const k of [null, undefined] as const) {
    assert.equal(showsSimulationTab(k, true), false);
    assert.equal(showsSettingsTab(k), false);
  }
});

test("con el interruptor apagado ni la demo ve Simulación", () => {
  assert.equal(showsSimulationTab("demo", false), false);
});
