// «Permitir que Elo opere»: cómo se dicen los permisos y qué se ofrece según lo que dice el servidor.
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  describeScope,
  parseReturnFlag,
  writePromise,
  writeWhat,
  WRITE_RESTART_CODES,
  writeOffer,
  type BeloWriteStatus,
} from "../src/lib/beloWrite.ts";

const status = (over: Partial<BeloWriteStatus> = {}): BeloWriteStatus => ({
  available: true,
  linked: false,
  expired: false,
  scope: [],
  wanted: ["account:read"],
  enabled: { transfers: true, swaps: true },
  ...over,
});

test("los permisos se dicen en palabras y uno desconocido se muestra tal cual", () => {
  const words = describeScope(["account:read", "transactions:read", "transfers:read", "transfers:initiate", "swaps:execute", "pix:write"]);
  assert.equal(words.length, 6);
  assert.ok(words[3].includes("transferencias") && words[4].includes("cambios"));
  assert.equal(words[5], "pix:write");                       // jamás se esconde un permiso que no se conoce
});

test("la promesa nombra solo lo que está encendido", () => {
  const both = ["account:read", "transfers:initiate", "swaps:execute"];
  assert.equal(writePromise(both), "Este permiso deja que Elo prepare cambios y transferencias; cada uno lo apruebas tú en la app de belo.");
  assert.equal(writePromise(["transfers:initiate"]), "Este permiso deja que Elo prepare transferencias; cada uno lo apruebas tú en la app de belo.");
  assert.equal(writePromise(["swaps:execute"]), "Este permiso deja que Elo prepare cambios; cada uno lo apruebas tú en la app de belo.");
  assert.equal(writeWhat(["account:read"]), "operaciones");        // sin permiso conocido no se promete lo que no se sabe
  assert.ok(!writePromise(["swaps:execute"]).includes("transferencias"));
  assert.ok(!writePromise(["transfers:initiate"]).includes("cambios"));
});

test("se ofrece pedir el permiso solo si el servidor dice que está disponible y aún no hay uno", () => {
  assert.equal(writeOffer(null), "none");
  assert.equal(writeOffer(status({ available: false })), "none");
  assert.equal(writeOffer(status()), "ask");
});

test("con permiso concedido se ofrece quitarlo, aunque la compuerta de pedir ya no pase", () => {
  assert.equal(writeOffer(status({ linked: true })), "granted");
  assert.equal(writeOffer(status({ linked: true, available: false })), "revoke_only");
});

test("tras un rechazo del servidor, la conexión en curso ya no sirve y hay que pedir otra", () => {
  for (const code of ["BELO_WRITE_STATE_INVALID", "BELO_WRITE_EXCHANGE_FAILED", "BELO_WRITE_SCOPE_REJECTED"]) {
    assert.equal(WRITE_RESTART_CODES.has(code), true, code);
  }
  assert.equal(WRITE_RESTART_CODES.has("BELO_PASTE_NOT_BELO_URL"), false);
});

test("una cuenta de belo distinta de la de lectura obliga a pedir una conexión nueva", () => {
  assert.ok(WRITE_RESTART_CODES.has("BELO_WRITE_ACCOUNT_MISMATCH"));
});

test("la vuelta de belo en modo redirect se distingue entre lectura y escritura, y lo ajeno no cuenta", () => {
  for (const ok of ["ok", "error", "write_ok", "write_error"]) assert.equal(parseReturnFlag(ok), ok);
  for (const bad of [null, "", "OK", "write", "write_", "1", "ok ", "write_ok#x"]) assert.equal(parseReturnFlag(bad), null);
});
