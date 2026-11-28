// Las filas «etiqueta + cantidad» de Tu mes se leen con separadores, no pegadas («Comida1 pago»).
import assert from "node:assert/strict";
import { test } from "node:test";
import { countPagos, spoken } from "../src/lib/spoken.ts";

test("etiqueta y cantidad quedan separadas por dos puntos y comas", () => {
  assert.equal(spoken("Comida", countPagos(1), "40,00 US$"), "Comida: 1 pago, 40,00 US$");
  assert.equal(spoken("Transporte", countPagos(3), "90,00 US$", "300 PEN"), "Transporte: 3 pagos, 90,00 US$, 300 PEN");
});

test("lo vacío se omite y sin cantidad queda solo la etiqueta", () => {
  assert.equal(spoken("Libre", "", null, undefined, false), "Libre");
  assert.equal(spoken(" Alquiler ", "menos 500 US$"), "Alquiler: menos 500 US$");
});
