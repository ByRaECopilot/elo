// Lógica pura del dictado de «Cuéntame tu plan». Corre con `npm test` (node:test).
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  DICTATION_LANGS,
  MAX_PLAN_CHARS,
  clipTo,
  composeDictation,
  dictationError,
  dictationHelp,
  hasSpeechSupport,
  isAppleTouch,
  joinSpoken,
  nextLang,
  piecesFromEvent,
  speechRecognitionCtor,
  spokenText,
  splitPieces,
} from "../src/lib/dictation.ts";

const piece = (transcript: string, isFinal: boolean) => ({ transcript, isFinal });

test("el tope del dictado es el mismo de la caja: 600", () => {
  assert.equal(MAX_PLAN_CHARS, 600);
});

test("une resultados finales e intermedios sin espacios de más", () => {
  const pieces = [piece(" Pago el alquiler", true), piece("el 5 ", true), piece("  y ayudo a mi mamá", false)];
  assert.deepEqual(splitPieces(pieces), { final: "Pago el alquiler el 5", interim: "y ayudo a mi mamá" });
  assert.equal(spokenText(pieces), "Pago el alquiler el 5 y ayudo a mi mamá");
  assert.equal(spokenText([]), "");
  assert.equal(joinSpoken("", "  ", "hola\n  mundo"), "hola mundo");
});

test("lo provisional se reemplaza en cada evento: no se acumula", () => {
  const first = spokenText([piece("ahorro el", false)]);
  const second = spokenText([piece("ahorro el 30 %", false)]);
  assert.equal(first, "ahorro el");
  assert.equal(second, "ahorro el 30 %");
});

test("el dictado se agrega a lo que ya había escrito, con un espacio", () => {
  assert.equal(composeDictation("Pago el alquiler.", "Ahorro el 30 %").text, "Pago el alquiler. Ahorro el 30 %");
  assert.equal(composeDictation("Pago el alquiler. ", "Ahorro").text, "Pago el alquiler. Ahorro");
  assert.equal(composeDictation("", "Hola").text, "Hola");
  assert.equal(composeDictation("Base", "").text, "Base");
});

test("recorta a 600 y avisa que recortó", () => {
  const long = "a".repeat(700);
  const r = composeDictation("", long);
  assert.equal(r.text.length, 600);
  assert.equal(r.clipped, true);
  const edge = composeDictation("x".repeat(590), "y".repeat(20));
  assert.equal(edge.text.length, 600);
  assert.equal(edge.clipped, true);
  const exact = composeDictation("x".repeat(590), "y".repeat(9));
  assert.equal(exact.text.length, 600);
  assert.equal(exact.clipped, false);
  assert.equal(composeDictation("z".repeat(650), "").text.length, 600);
});

test("al recortar no deja a medias un carácter de dos unidades", () => {
  const text = "a".repeat(9) + "😀";
  const r = clipTo(text, 10);
  assert.equal(r.text, "a".repeat(9));
  assert.equal(r.clipped, true);
  assert.equal(clipTo(text, 11).clipped, false);
});

test("arma los tramos desde el evento del navegador y descarta los vacíos", () => {
  const results = [
    Object.assign([{ transcript: "hola" }], { isFinal: true }),
    Object.assign([], { isFinal: false }),
    Object.assign([{ transcript: "mundo" }], { isFinal: false }),
  ];
  assert.deepEqual(piecesFromEvent({ results: results as never }), [piece("hola", true), piece("mundo", false)]);
});

test("detecta soporte con el nombre estándar o con prefijo, y no falla sin la API", () => {
  class Fake {}
  assert.equal(hasSpeechSupport({ SpeechRecognition: Fake }), true);
  assert.equal(hasSpeechSupport({ webkitSpeechRecognition: Fake }), true);
  assert.equal(speechRecognitionCtor({ SpeechRecognition: Fake, webkitSpeechRecognition: class {} }), Fake);
  assert.equal(hasSpeechSupport({}), false);
  assert.equal(hasSpeechSupport({ SpeechRecognition: "no es una clase" }), false);
  assert.equal(hasSpeechSupport(null), false);
  assert.equal(hasSpeechSupport(undefined), false);
});

test("prueba es-419 primero y luego es-PE y es-MX", () => {
  assert.deepEqual([...DICTATION_LANGS], ["es-419", "es-PE", "es-MX"]);
  assert.equal(nextLang("es-419"), "es-PE");
  assert.equal(nextLang("es-PE"), "es-MX");
  assert.equal(nextLang("es-MX"), null);
  assert.equal(nextLang("en-US"), null);
});

test("cada error tiene un mensaje claro; un dictado detenido a propósito no dice nada", () => {
  assert.match(dictationError("not-allowed") ?? "", /permiso/);
  assert.equal(dictationError("service-not-allowed"), dictationError("not-allowed"));
  assert.match(dictationError("audio-capture") ?? "", /micrófono/);
  assert.match(dictationError("network") ?? "", /conexión/);
  assert.match(dictationError("no-speech") ?? "", /No te escuché/);
  assert.match(dictationError("language-not-supported") ?? "", /español/);
  assert.match(dictationError("algo-raro") ?? "", /falló/);
  assert.equal(dictationError("aborted"), null);
});

test("la ayuda sin dictado dice cómo activarlo en iPhone y en el resto", () => {
  const iphone = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1";
  const ipadAsMac = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15";
  const android = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Firefox/130.0 Mobile";
  assert.equal(isAppleTouch(iphone), true);
  assert.equal(isAppleTouch(ipadAsMac, 5), true);
  assert.equal(isAppleTouch(ipadAsMac, 0), false);
  assert.equal(isAppleTouch(android, 5), false);
  assert.match(dictationHelp(iphone), /^Toca el micrófono de tu teclado para dictar\./);
  assert.match(dictationHelp(iphone), /Ajustes → General → Teclado → Dictado/);
  assert.match(dictationHelp(android), /^Toca el micrófono de tu teclado para dictar\./);
  assert.doesNotMatch(dictationHelp(android), /General/);
});
