// La hoja inferior sube sobre el teclado virtual: el cálculo del desplazamiento es puro.
import assert from "node:assert/strict";
import { test } from "node:test";
import { viewportInset } from "../src/lib/viewportInset.ts";

test("sin teclado: no se toca la hoja", () => {
  assert.deepEqual(viewportInset({ innerHeight: 800, height: 800, offsetTop: 0, scale: 1 }), { bottom: 0, maxHeight: null });
});

test("teclado abierto: sube lo que el teclado tapa y limita la altura a lo visible", () => {
  assert.deepEqual(viewportInset({ innerHeight: 800, height: 500, offsetTop: 0, scale: 1 }), { bottom: 300, maxHeight: 500 });
});

test("iOS con el viewport visual desplazado: el offsetTop se descuenta", () => {
  assert.deepEqual(viewportInset({ innerHeight: 800, height: 450, offsetTop: 100, scale: 1 }), { bottom: 250, maxHeight: 450 });
});

test("teclado con resizes-content: layout y visual coinciden, nada que compensar", () => {
  assert.deepEqual(viewportInset({ innerHeight: 500, height: 500, offsetTop: 0, scale: 1 }), { bottom: 0, maxHeight: null });
});

test("una diferencia chica (barra de URL) no es teclado", () => {
  assert.deepEqual(viewportInset({ innerHeight: 800, height: 760, offsetTop: 0, scale: 1 }), { bottom: 0, maxHeight: null });
});

test("zoom por pellizco: no se confunde con teclado", () => {
  assert.deepEqual(viewportInset({ innerHeight: 800, height: 400, offsetTop: 0, scale: 2 }), { bottom: 0, maxHeight: null });
});

test("medidas inválidas: se ignoran", () => {
  assert.deepEqual(viewportInset({ innerHeight: 800, height: Number.NaN, offsetTop: 0, scale: 1 }), { bottom: 0, maxHeight: null });
  assert.deepEqual(viewportInset({ innerHeight: 800, height: 0, offsetTop: 0, scale: 1 }), { bottom: 0, maxHeight: null });
});
