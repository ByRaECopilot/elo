import { strict as assert } from "node:assert";
import { test } from "node:test";
import { isLandingHash, isPrivacyHash } from "../src/lib/landing.ts";

test("#/privacidad es pública y no es la landing", () => {
  for (const h of ["#/privacidad", "#/privacidad?x=1"]) {
    assert.equal(isPrivacyHash(h), true, h);
    assert.equal(isLandingHash(h), false, h);
  }
  for (const h of ["", "#/", "#/panel", "#/privacidad/x"]) assert.equal(isPrivacyHash(h), false, h);
});

test("la raíz sin ruta es la landing", () => {
  for (const h of ["", "#", "#/", "#?x=1"]) assert.equal(isLandingHash(h), true, h);
});

test("las rutas profundas no pasan por la landing", () => {
  for (const h of ["#/panel", "#/plan", "#/bienvenida", "#/bienvenida/saludo", "#/actividad?x=1"]) assert.equal(isLandingHash(h), false, h);
});
