// «Tu equipo»: el rol de colaborador se reconoce igual que en el servidor. Corre con `npm test` (node:test).
import assert from "node:assert/strict";
import { test } from "node:test";
import { isTeamRole } from "../src/lib/team.ts";

test("colaborador, sin mayúsculas ni tildes, es del equipo", () => {
  for (const r of ["colaborador", "Colaboradora", "  COLABORADOR ", "equipo"]) assert.equal(isTeamRole(r), true, r);
});

test("un familiar o un texto vacío no es del equipo", () => {
  for (const r of ["mamá", "hermano", "", "colaborador de mi mamá"]) assert.equal(isTeamRole(r), false, r);
  assert.equal(isTeamRole(null), false);
  assert.equal(isTeamRole(undefined), false);
});
