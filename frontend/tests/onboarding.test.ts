import { strict as assert } from "node:assert";
import { test } from "node:test";
import {
  cardCount,
  beloOffer,
  cardRows,
  isFullStage,
  neighbour,
  newRowId,
  nextRow,
  nextSlug,
  paymentDetail,
  prevSlug,
  PROGRESS_SEGMENTS,
  progressIndex,
  slugOfNext,
  typingMsPerChar,
} from "../src/lib/onboarding.ts";

const KEYS = ["belo", "income_goal", "contacts", "payments", "approval_threshold", "sign"] as const;
const steps = (done: string[]) => KEYS.map((key) => ({ key, done: done.includes(key) }));
type BeloState = "connected" | "skipped" | "unavailable" | "pending";
const view = (done: string[], over: Partial<{ completed: boolean; belo_connected: boolean; belo_state: BeloState }> = {}) => ({
  completed: over.completed ?? false,
  belo_state: over.belo_state ?? (over.belo_connected ? ("connected" as const) : ("pending" as const)),
  steps: steps(done),
});

test("el paso del backend lleva a la pantalla donde se retoma", () => {
  assert.equal(slugOfNext("intro"), "saludo");
  assert.equal(slugOfNext("belo"), "conecta-belo");
  assert.equal(slugOfNext("income_goal"), "meta");
  assert.equal(slugOfNext("contacts"), "contactos");
  assert.equal(slugOfNext("payments"), "pagos");
  assert.equal(slugOfNext("approval_threshold"), "firma");
  assert.equal(slugOfNext("sign"), "firma");
  assert.equal(slugOfNext(null), null);
});

test("siguiente y anterior recorren el asistente sin salirse; conectar belo va después de cómo opera", () => {
  assert.equal(nextSlug("saludo"), "como-opera");
  assert.equal(nextSlug("como-opera"), "conecta-belo");
  assert.equal(nextSlug("conecta-belo"), "meta");
  assert.equal(nextSlug("firma"), "listo");
  assert.equal(nextSlug("listo"), null);
  assert.equal(prevSlug("saludo"), null);
  assert.equal(prevSlug("meta"), "conecta-belo");
  assert.equal(prevSlug("listo"), "firma");
});

test("con belo resuelto, conectar belo se salta al avanzar y al regresar; sin resolver, no", () => {
  assert.equal(neighbour("como-opera", 1, false), "conecta-belo");
  assert.equal(neighbour("como-opera", 1, true), "meta");
  assert.equal(neighbour("meta", -1, false), "conecta-belo");
  assert.equal(neighbour("meta", -1, true), "como-opera");
  assert.equal(neighbour("conecta-belo", 1, false), "meta");
  assert.equal(neighbour("saludo", -1, true), null);
  assert.equal(neighbour("firma", 1, true), "listo");
});

test("la barra no cuenta la celebración como un paso más", () => {
  assert.equal(progressIndex("saludo"), 1);
  assert.equal(progressIndex("conecta-belo"), 3);
  assert.equal(progressIndex("firma"), PROGRESS_SEGMENTS);
  assert.equal(progressIndex("listo"), PROGRESS_SEGMENTS);
});

test("escenario completo en saludo, cómo opera, belo y celebración; chip en los formularios", () => {
  const slugs = ["saludo", "como-opera", "conecta-belo", "meta", "contactos", "pagos", "firma", "listo"] as const;
  assert.deepEqual(slugs.map(isFullStage), [true, true, true, false, false, false, false, true]);
});

test("la tarjeta cuenta seis pasos: belo, meta, contactos, montos, tope y firma", () => {
  const empty = cardRows(view([]));
  assert.equal(empty.length, 6);
  assert.equal(cardCount(empty), 0);
  assert.equal(nextRow(empty)?.slug, "conecta-belo");
  const two = cardRows(view(["belo", "income_goal"], { belo_connected: true }));
  assert.equal(cardCount(two), 2);
  assert.equal(nextRow(two)?.todoText, "Agrega tus contactos");
  assert.equal(nextRow(two)?.hint, "A quién envías o pagas");
});

test("el tope y la firma son pasos aparte de la tarjeta pero se hacen en la misma pantalla", () => {
  const rows = cardRows(view(["belo", "income_goal", "contacts", "payments"], { belo_connected: true }));
  assert.equal(cardCount(rows), 4);
  assert.equal(nextRow(rows)?.todoText, "Fija tu tope de confirmación");
  assert.equal(nextRow(rows)?.slug, "firma");
  assert.equal(rows[5].slug, "firma");
});

test("omitir belo cuenta en el avance, pero la tarjeta NO dice que lo conectaste y lleva a Configuración", () => {
  const rows = cardRows(view(["belo"], { belo_state: "skipped" }));
  assert.equal(rows[0].done, true);
  assert.equal(rows[0].note, "later");
  assert.equal(rows[0].doneText, "Omitido — conéctalo cuando quieras");
  assert.doesNotMatch(rows[0].doneText, /Conectaste/);
  assert.equal(cardCount(rows), 1);
});

test("conectado sí dice «Conectaste tu belo», sin nota", () => {
  const row = cardRows(view(["belo"], { belo_connected: true }))[0];
  assert.equal(row.doneText, "Conectaste tu belo");
  assert.equal(row.note, undefined);
});

test("sin belo en el servidor el paso no bloquea ni miente", () => {
  const row = cardRows(view(["belo"], { belo_state: "unavailable" }))[0];
  assert.equal(row.done, true);
  assert.equal(row.note, "na");
  assert.doesNotMatch(row.doneText, /Conectaste/);
});

test("pendiente sigue siendo el paso por hacer; con el plan firmado y belo sin conectar tampoco se miente", () => {
  const pending = cardRows(view([]))[0];
  assert.equal(pending.done, false);
  assert.equal(nextRow(cardRows(view([])))?.todoText, "Conecta tu belo");
  const signed = cardRows(view([], { completed: true }))[0];
  assert.equal(signed.note, "later");
  assert.doesNotMatch(signed.doneText, /Conectaste/);
});

test("al desconectar el paso vuelve a pendiente y el siguiente es conectar belo", () => {
  const before = cardRows(view(["belo", "income_goal"], { belo_connected: true }));
  const after = cardRows(view(["income_goal"], { belo_state: "pending" }));
  assert.equal(cardCount(before) - cardCount(after), 1);
  assert.equal(nextRow(after)?.slug, "conecta-belo");
});

test("un plan firmado deja los seis hechos aunque no haya borrador", () => {
  const rows = cardRows(view([], { completed: true, belo_connected: true }));
  assert.equal(cardCount(rows), 6);
  assert.equal(nextRow(rows), null);
  assert.equal(rows[5].doneText, "Firmaste tu plan");
});

test("el tipeo dura lo justo: 90 caracteres en 1,6 s y nunca más de 1,8 s", () => {
  assert.ok(Math.abs(typingMsPerChar(90) * 90 - 1600) < 1);
  for (const n of [1, 10, 60, 90, 120, 300]) {
    assert.ok(typingMsPerChar(n) >= 12 && typingMsPerChar(n) <= 28);
  }
  assert.ok(typingMsPerChar(130) * 130 <= 1800);
});

test("el detalle de cada pago cambia con su tipo", () => {
  assert.equal(paymentDetail({ kind: "support" }), "Lo envío en cada corte");
  assert.equal(paymentDetail({ kind: "obligation", due_day: 5 }), "El día 5 de cada mes");
  assert.equal(paymentDetail({ kind: "team", project: "Agencia" }), "Cuando cobras «Agencia»");
});

test("el id de fila nuevo no choca con los existentes y cumple el formato del backend", () => {
  assert.equal(newRowId([]), "p-1");
  assert.equal(newRowId(["p-1", "p-3"]), "p-4");
  assert.match(newRowId(["p-1", "p-2"]), /^[a-z0-9-]{1,40}$/);
});

test("contactos ofrece traer de belo con vínculo y, sin él, invita a conectar solo a una cuenta propia que podría leer contactos", () => {
  assert.equal(beloOffer({ connected: true, owner: true, canRead: true }), "bring");
  assert.equal(beloOffer({ connected: false, owner: true, canRead: true }), "connect");
  assert.equal(beloOffer({ connected: false, owner: true, canRead: false }), null);
  assert.equal(beloOffer({ connected: false, owner: false, canRead: true }), null); // la demo no tiene belo
});
