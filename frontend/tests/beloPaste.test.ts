// La dirección de vuelta de belo pegada: qué se acepta antes de enviarla y cómo avanza la ventana guía.
import assert from "node:assert/strict";
import { test } from "node:test";
import { checkPasted,
  readPasted, nextStep, PASTE_REASON_MESSAGE, RESTART_CODES } from "../src/lib/beloPaste.ts";

const GOOD = "http://127.0.0.1:8765/callback?code=abc&state=xyz";

test("la dirección de vuelta de belo se acepta, también con espacios alrededor o con localhost", () => {
  assert.deepEqual(checkPasted(GOOD), { ok: true, url: GOOD });
  assert.deepEqual(checkPasted(`  ${GOOD}\n`), { ok: true, url: GOOD });
  assert.equal(checkPasted("http://localhost:8765/callback?code=a&state=b").ok, true);
});

test("los caracteres invisibles que arrastra el copiado no estorban", () => {
  const dirty = `\u200b${GOOD.slice(0, 10)}\u2060${GOOD.slice(10)}\ufeff\u200e`;
  assert.deepEqual(checkPasted(dirty), { ok: true, url: GOOD });
});

test("lo que no es la dirección de belo dice «not_belo»", () => {
  for (const bad of [
    "hola",
    "https://127.0.0.1:8765/callback?code=a&state=b",
    "http://evil.example/callback?code=a&state=b",
    "http://127.0.0.1:8765/otra?code=a&state=b",
    "javascript:alert(1)",
    "belo.app",
  ]) {
    assert.deepEqual(checkPasted(bad), { ok: false, reason: "not_belo" }, bad);
  }
});

test("vacío, sin código y rechazada tienen su propio motivo", () => {
  assert.deepEqual(checkPasted(""), { ok: false, reason: "empty" });
  assert.deepEqual(checkPasted("   "), { ok: false, reason: "empty" });
  assert.deepEqual(checkPasted(undefined), { ok: false, reason: "empty" });
  assert.deepEqual(checkPasted("http://127.0.0.1:8765/callback?state=b"), { ok: false, reason: "no_code" });
  assert.deepEqual(checkPasted("http://127.0.0.1:8765/callback?code=a"), { ok: false, reason: "no_code" });
  assert.deepEqual(checkPasted("http://127.0.0.1:8765/callback?error=access_denied&state=b"), { ok: false, reason: "denied" });
});

test("el mensaje de «no es la dirección de belo» explica cómo copiarla", () => {
  assert.match(PASTE_REASON_MESSAGE.not_belo, /barra de direcciones/);
  assert.match(PASTE_REASON_MESSAGE.not_belo, /cópiala/);
});

test("la ventana avanza: abrir belo, volver y pegar; volver sin abrir no cuenta", () => {
  assert.equal(nextStep("intro", "returned"), "intro");
  assert.equal(nextStep("intro", "open"), "opened");
  assert.equal(nextStep("opened", "returned"), "back");
  assert.equal(nextStep("back", "returned"), "back");
  assert.equal(nextStep("back", "open"), "opened");
  assert.equal(nextStep("back", "reset"), "intro");
});

test("un state vencido o un code rechazado piden empezar de nuevo", () => {
  assert.equal(RESTART_CODES.has("BELO_PASTE_STATE_INVALID"), true);
  assert.equal(RESTART_CODES.has("BELO_PASTE_EXCHANGE_FAILED"), true);
  assert.equal(RESTART_CODES.has("BELO_PASTE_NOT_BELO_URL"), false);
});

const VALID = "http://127.0.0.1:8765/callback?code=abc&state=xyz";

test("«Pegar»: una dirección de belo válida en el portapapeles completa la conexión sola", async () => {
  assert.deepEqual(await readPasted(async () => `  ${VALID}
`), { kind: "ok", url: VALID });
});

test("«Pegar»: si el portapapeles no se puede leer, cae al campo de texto", async () => {
  assert.deepEqual(await readPasted(async () => Promise.reject(new DOMException("denegado", "NotAllowedError"))), { kind: "unreadable" });
  assert.deepEqual(
    await readPasted(() => {
      throw new Error("sin permiso");
    }),
    { kind: "unreadable" },
  );
  assert.deepEqual(await readPasted(undefined), { kind: "unreadable" });
});

test("«Pegar»: lo que no es la dirección de belo cae al campo de texto con su motivo", async () => {
  assert.deepEqual(await readPasted(async () => "hola, esto no es una dirección"), { kind: "invalid", reason: "not_belo" });
  assert.deepEqual(await readPasted(async () => "https://example.com/callback?code=a&state=b"), { kind: "invalid", reason: "not_belo" });
  assert.deepEqual(await readPasted(async () => ""), { kind: "invalid", reason: "empty" });
  assert.deepEqual(await readPasted(async () => "http://127.0.0.1:8765/callback?code=a"), { kind: "invalid", reason: "no_code" });
  assert.deepEqual(await readPasted(async () => "http://127.0.0.1:8765/callback?error=access_denied"), { kind: "invalid", reason: "denied" });
});

test("Safari en iPhone copia la dirección sin «http://»: igual se acepta", () => {
  const r = checkPasted("127.0.0.1:8765/callback?code=abc&state=xyz");
  assert.equal(r.ok, true);
  if (r.ok) assert.equal(r.url, "http://127.0.0.1:8765/callback?code=abc&state=xyz");
});
