// Separación de los contactos dictados en el paso de contactos. Corre con `npm test` (node:test).
import assert from "node:assert/strict";
import { test } from "node:test";
import { MAX_NAMES, MAX_NAME_LEN, parseDictatedContacts, splitDictatedNames } from "../src/lib/dictatedNames.ts";

test("separa por comas y por «y», saca la relación del «mi …» y pone mayúscula", () => {
  assert.deepEqual(parseDictatedContacts("mi mamá Rosa, mi hermano Luis y la señora del alquiler"), [
    { name: "Rosa", relationship: "Mamá", channel: null },
    { name: "Luis", relationship: "Hermano", channel: null },
    { name: "La señora del alquiler", relationship: "", channel: null },
  ]);
});

test("separa por «e» y tolera la «y» después de la coma", () => {
  assert.deepEqual(splitDictatedNames("Ana e Isabel, y Pedro"), ["Ana", "Isabel", "Pedro"]);
});

test("sin separadores es un solo nombre; una «y» dentro de una palabra no corta", () => {
  assert.deepEqual(splitDictatedNames("  Yolanda   Reyes "), ["Yolanda Reyes"]);
  assert.deepEqual(splitDictatedNames("Eugenia"), ["Eugenia"]);
});

test("ignora vacíos y repetidos, sin importar mayúsculas", () => {
  assert.deepEqual(splitDictatedNames(",, Rosa , rosa,  y  ,Luis."), ["Rosa", "Luis"]);
  assert.deepEqual(splitDictatedNames(""), []);
  assert.deepEqual(splitDictatedNames("  y  "), []);
});

test("respeta el largo de un nombre y la cantidad de contactos", () => {
  assert.equal(splitDictatedNames("a".repeat(100))[0].length, MAX_NAME_LEN);
  const many = Array.from({ length: 30 }, (_, i) => `Persona ${i}`).join(", ");
  assert.equal(splitDictatedNames(many).length, MAX_NAMES);
});

test("el ejemplo de la pantalla: nombre, relación y por dónde recibe", () => {
  const spoken =
    "1. María, es mi mamá, recibe en su cuenta de banco. 2. Luis, mi hermano, recibe en su celular. 3. Ana, la del alquiler, recibe en su belo.";
  assert.deepEqual(parseDictatedContacts(spoken), [
    { name: "María", relationship: "Mamá", channel: "bank_account" },
    { name: "Luis", relationship: "Hermano", channel: "phone" },
    { name: "Ana", relationship: "Alquiler", channel: "belo_tag" },
  ]);
});

test("acepta «uno… dos… tres…» y «primero… segundo…» como separadores", () => {
  assert.deepEqual(splitDictatedNames("uno María dos Luis tres Ana"), ["María", "Luis", "Ana"]);
  assert.deepEqual(parseDictatedContacts("primero Rosa es mi tía, segundo Pedro recibe en su celular"), [
    { name: "Rosa", relationship: "Tía", channel: null },
    { name: "Pedro", relationship: "", channel: "phone" },
  ]);
});

test("una sola enumeración no cuenta: «uno» suelto no parte el texto", () => {
  assert.deepEqual(splitDictatedNames("Juan Uno Pérez"), ["Juan Uno Pérez"]);
});

test("lo que no se reconoce queda vacío, nunca inventado", () => {
  assert.deepEqual(parseDictatedContacts("Carlos, recibe por transferencia"), [{ name: "Carlos", relationship: "", channel: null }]);
  assert.deepEqual(parseDictatedContacts("Marta recibe en belo"), [{ name: "Marta", relationship: "", channel: "belo_tag" }]);
  assert.deepEqual(parseDictatedContacts("Luis es mi hermano"), [{ name: "Luis", relationship: "Hermano", channel: null }]);
});

test("si dicta una orden, se queda con a quién va", () => {
  const got = parseDictatedContacts("Quiero enviar un dólar a mi mamá");
  assert.equal(got.length, 1);
  assert.notEqual(got[0].name.toLowerCase().includes("quiero"), true);
  assert.equal(got[0].name.toLowerCase().includes("mam"), true);
});
