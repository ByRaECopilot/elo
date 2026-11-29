// «Si el corte fuera ahora»: dos columnas (Requerido / Proyectado); el proyectado avisa solo si no alcanza.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { isShort, previewRows, shortfallLine } from "../src/lib/cutPreview.ts";

const usd = (amount_minor: number) => ({ amount_minor, currency: "USD", display: `USD ${amount_minor}` });

test("sin recorte lo proyectado es lo requerido y no hay aviso", () => {
  assert.equal(isShort(usd(5143), usd(5143)), false);
});

test("con recorte lo proyectado queda por debajo y avisa", () => {
  assert.equal(isShort(usd(5143), usd(2000)), true);
  assert.equal(isShort(usd(30000), usd(0)), true);
});

test("el panel muestra las dos columnas y ya no lleva el mensaje de recorte", () => {
  const src = readFileSync(new URL("../src/screens/PanelScreen.tsx", import.meta.url), "utf8");
  assert.match(src, /Requerido/);
  assert.match(src, /Proyectado/);
  assert.match(src, /Es solo una vista previa: todavía no se mueve nada\./);
  assert.doesNotMatch(src, /No alcanzaría para todo el apoyo/);
  assert.doesNotMatch(src, /preview\.trimmed/);
});

test("las columnas son una grilla de 3 y encabezados y montos comparten sus columnas", () => {
  const src = readFileSync(new URL("../src/screens/PanelScreen.tsx", import.meta.url), "utf8");
  assert.match(src, /grid-cols-\[minmax\(0,1fr\)_6\.25rem_6\.25rem\]/);
  assert.equal((src.match(/\$\{PREVIEW_GRID\}/g) ?? []).length, 2); // encabezado y fila
});

const move = (key: string, kind: string, debit: number, required = debit, team = false) =>
  ({ move_key: key, kind, label: key, debit: usd(debit), required: usd(required), team }) as never;
const pv = (over = {}) =>
  ({ option_key: "x", moves: [], buffer_reserved: usd(0), buffer_required: usd(12000), trimmed: false, ...over }) as never;

test("las filas siguen el priority_order del plan: reserva, pagos, apoyo, ahorro", () => {
  const rows = previewRows(
    pv({ moves: [move("ob", "own_payment", 100), move("sup:a", "support_transfer", 50), move("sav", "savings_conversion", 10)] }),
    ["buffer", "obligations", "team", "support", "savings"],
  );
  assert.deepEqual(rows.map((r) => r.key), ["buffer", "ob", "sup:a", "sav"]);
});

test("las filas sin un centavo y la reserva se ordenan igual, y dentro de un cubo manda el orden del servidor", () => {
  const rows = previewRows(
    pv({ moves: [move("sup:a", "support_transfer", 5, 100)], unfunded: [{ move_key: "sup:b", label: "b", required: usd(300) }] }),
    ["obligations", "team", "support", "buffer", "savings"],
  );
  assert.deepEqual(rows.map((r) => r.key), ["sup:a", "sup:b", "buffer"]);
  assert.equal(rows[1].projected.amount_minor, 0);
  assert.equal(rows[1].required.amount_minor, 300);
});

test("sin orden dado se usa el de siempre, con la reserva después del apoyo", () => {
  const rows = previewRows(pv({ moves: [move("sup:a", "support_transfer", 5)] }));
  assert.deepEqual(rows.map((r) => r.key), ["sup:a", "buffer"]);
});

const share = (id: string, required: number, projected: number) => ({ beneficiary_id: id, required: usd(required), projected: usd(projected) });
const period = (by_mode: unknown) => ({ collected: usd(2734), preview: pv({ by_mode }) }) as never;
const name = (id: string) => ({ rosa: "Rosa", luis: "Luis" })[id] ?? id;

test("la línea inteligente dice qué pasaría hoy con cada forma de repartir", () => {
  const p = period([
    { option_key: "support_prorata", support: [share("rosa", 1000, 250), share("luis", 3000, 750)] },
    { option_key: "support_by_priority", support: [share("rosa", 1000, 1000), share("luis", 3000, 0)] },
    { option_key: "support_hold", support: [share("rosa", 1000, 0), share("luis", 3000, 0)] },
  ]);
  assert.match(shortfallLine("support_prorata", p, name), /cada persona recibiría el 25 % de su monto/);
  assert.equal(shortfallLine("support_by_priority", p, name), "Con lo cobrado hoy (USD 2734), Rosa recibiría USD 1000 y Luis nada.");
  assert.match(shortfallLine("support_hold", p, name), /nadie recibiría apoyo/);
});

test("sin faltante o sin cobros la línea no inventa cifras", () => {
  assert.match(shortfallLine("support_prorata", period(undefined), name), /alcanza para todo el apoyo/);
  assert.match(shortfallLine("support_hold", { preview: null } as never, name), /no envío apoyo/);
});
