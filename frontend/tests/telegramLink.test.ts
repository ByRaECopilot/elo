// El botón «Abrir Telegram» solo existe con un enlace t.me del bot que trae el token de vinculación.
import assert from "node:assert/strict";
import { test } from "node:test";
import { telegramHref } from "../src/lib/telegramLink.ts";

test("un enlace t.me del bot con token se usa tal cual", () => {
  assert.equal(telegramHref("https://t.me/EloBot?start=abc123"), "https://t.me/EloBot?start=abc123");
});

test("sin token, otro host, otro protocolo o basura no hay enlace", () => {
  assert.equal(telegramHref("https://t.me/EloBot"), null);
  assert.equal(telegramHref("https://t.me/EloBot?start="), null);
  assert.equal(telegramHref("https://t.me/?start=abc"), null);
  assert.equal(telegramHref("https://evil.example/EloBot?start=abc"), null);
  assert.equal(telegramHref("http://t.me/EloBot?start=abc"), null);
  assert.equal(telegramHref("javascript:alert(1)"), null);
  assert.equal(telegramHref(""), null);
  assert.equal(telegramHref(undefined), null);
});
