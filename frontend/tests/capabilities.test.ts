// Capacidades de billetera en la pantalla: `can(cap)` sigue la lista de `/state`. Corre con `npm test` (node:test).
import assert from "node:assert/strict";
import { test } from "node:test";
import { can, canOrOnConnect } from "../src/lib/capabilities.ts";

const demo = {
  capabilities: ["read_balances", "read_transactions", "read_vaults", "read_vault_yields", "swap", "transfer"],
  capabilities_on_connect: [],
} as const;
const beloRead = {
  capabilities: ["read_balances", "read_transactions", "read_vaults", "read_vault_yields", "read_contacts", "read_deposit_addresses"],
  capabilities_on_connect: [],
} as const;
const beloOldLink = { capabilities: ["read_balances", "read_transactions"], capabilities_on_connect: ["read_contacts", "read_deposit_addresses"] } as const;
const walletX = { capabilities: ["read_balances"], capabilities_on_connect: [] } as const;

test("sin lista (estado sin cargar) ninguna función se muestra", () => {
  for (const s of [null, undefined, {}, { capabilities: null }]) {
    assert.equal(can(s, "read_balances"), false);
    assert.equal(canOrOnConnect(s, "read_contacts"), false);
  }
});

test("la demo mueve dinero simulado y no ofrece contactos, depósitos ni mover a una alcancía real", () => {
  assert.equal(can(demo, "transfer"), true);
  for (const cap of ["read_contacts", "read_deposit_addresses", "write_vault_deposit"] as const) {
    assert.equal(can(demo, cap), false, cap);
    assert.equal(canOrOnConnect(demo, cap), false, cap);
  }
});

test("belo de solo lectura ofrece sus lecturas y nunca transferir ni escribir", () => {
  for (const cap of ["read_contacts", "read_deposit_addresses", "read_vaults"] as const) assert.equal(can(beloRead, cap), true, cap);
  for (const cap of ["transfer", "swap", "write_vault_deposit"] as const) assert.equal(can(beloRead, cap), false, cap);
});

test("un vínculo sin ese permiso sigue mostrando la función para pedir reconectar", () => {
  assert.equal(can(beloOldLink, "read_contacts"), false);
  assert.equal(canOrOnConnect(beloOldLink, "read_contacts"), true);
  assert.equal(canOrOnConnect(beloOldLink, "write_vault_deposit"), false);
});

test("wallet_x, que solo declara read_balances, no muestra ninguna otra función", () => {
  assert.equal(can(walletX, "read_balances"), true);
  for (const cap of ["read_transactions", "read_vaults", "read_vault_yields", "read_contacts", "read_deposit_addresses", "write_vault_deposit", "transfer", "swap", "card_freeze"] as const) {
    assert.equal(can(walletX, cap), false, cap);
    assert.equal(canOrOnConnect(walletX, cap), false, cap);
  }
});
