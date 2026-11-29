// El formulario de la pestaña Plan nace del plan firmado (la meta firmada en el asistente se ve, no «sin definir») y
// junta pagos propios, equipo y apoyo en una sola lista. Corre con `npm test` (node:test).
import assert from "node:assert/strict";
import { test } from "node:test";
import type { MandateRules, PaymentRow } from "../src/api/types.ts";
import { draftToForm, formPayments, formToRules, paymentIds, removePayment, rulesToForm, upsertPayment } from "../src/screens/tell/model.ts";
import { signIssues } from "../src/screens/tell/signing.ts";

/** Lo que firma el asistente: meta USD 1.200, reserva 10 % de la meta, ahorro del sobrante 0 %, tope de apoyo 100 %. */
const signed = (): MandateRules => ({
  base_currency: "USD",
  expected_monthly_income_minor: 120_000,
  priority_order: ["obligations", "team", "support", "buffer", "savings"],
  obligations: [{ key: "p-1", label: "Alquiler", destination_id: "d-rent", pay_amount_minor: 40_000, pay_currency: "USD", due_day: 5 }],
  support: [{ beneficiary_id: "b-mama", destination_id: "d-mama", purpose: "apoyo", pay_amount_minor: 15_000, pay_currency: "USD" }],
  team: [{ beneficiary_id: "b-ana", destination_id: "d-ana", project: "Agencia", pay_amount_minor: 20_000, pay_currency: "USD" }],
  support_cap_income_bps: 10_000,
  buffer_target_minor: 12_000,
  savings: { goal_name: "Mi meta", goal_target_minor: 120_000, surplus_bps: 0, target_asset: "USDT" },
  approval_threshold_minor: 10_000,
  per_move_cap_minor: 120_000,
  cut_schedule: { rules: [{ kind: "month_end", time: "18:00" }] },
  approval_window_minutes: 15,
});

test("la meta firmada en el asistente (USD 1.200) aparece en el formulario del plan, no «sin definir»", () => {
  const f = rulesToForm(signed());
  assert.equal(f.income, "1200");
  assert.equal(f.goalTarget, "1200");
  assert.equal(f.buffer, "120");
  assert.equal(f.threshold, "100");
});

test("el plan firmado por el asistente no deja reclamos para firmar de nuevo (ahorro del sobrante 0 % vale)", () => {
  const f = rulesToForm(signed());
  assert.equal(f.surplusPct, "0");
  assert.deepEqual(signIssues(f), []);
});

test("volver a firmar sin tocar nada conserva las reglas firmadas", () => {
  const base = signed();
  const again = formToRules(rulesToForm(base), base, null);
  assert.equal(again.expected_monthly_income_minor, 120_000);
  assert.deepEqual(again.obligations, base.obligations);
  assert.deepEqual(again.support, base.support);
  assert.deepEqual(again.team, base.team);
  assert.deepEqual(again.savings, base.savings);
  assert.equal(again.buffer_target_minor, 12_000);
  assert.equal(again.approval_threshold_minor, 10_000);
  assert.deepEqual(again.priority_order, base.priority_order);
});

test("los cortes salen del formulario: sin tocar se conservan y al elegir otro se firman esos", () => {
  const base = signed();
  const f = rulesToForm(base);
  assert.deepEqual(formToRules(f, base, null).cut_schedule, base.cut_schedule);
  const twice = formToRules({ ...f, cuts: { ...f.cuts!, choice: "twice_monthly" } }, base, null);
  assert.deepEqual(twice.cut_schedule.rules, [
    { kind: "monthly_day", day: 15, time: "18:00" },
    { kind: "month_end", time: "18:00" },
  ]);
  const on7 = formToRules({ ...f, cuts: { ...f.cuts!, choice: "monthly_day", day: 7 } }, base, null);
  assert.deepEqual(on7.cut_schedule.rules, [{ kind: "monthly_day", day: 7, time: "18:00" }]);
});

test("un plan con cortes personalizados los conserva al volver a firmar", () => {
  const base = { ...signed(), cut_schedule: { rules: [{ kind: "weekly" as const, weekday: 5, time: "18:00" }] } };
  const f = rulesToForm(base);
  assert.equal(f.cuts?.choice, "custom");
  assert.deepEqual(formToRules(f, base, null).cut_schedule, base.cut_schedule);
});

test("«Preparar mi plan» no pierde la meta, la reserva ni el tope firmados cuando el texto no los menciona", () => {
  const base = signed();
  const view = {
    mandate: { rules: base },
    beneficiaries: [],
    own_destinations: [],
    timezone: "America/Lima",
    latest_draft: null,
    threshold_change_available_at: null,
  } as unknown as Parameters<typeof draftToForm>[1];
  const { form: f, suggested } = draftToForm({ rules: {}, missing: [], warnings: [] }, view);
  assert.equal(f.income, "1200");
  assert.equal(f.buffer, "120");
  assert.equal(f.threshold, "100");
  assert.equal(f.goalName, "Mi meta");
  assert.equal(suggested.has("threshold"), false);
});

test("«Tus pagos» es una sola lista con el tipo de cada pago", () => {
  const items = formPayments(rulesToForm(signed()));
  assert.deepEqual(
    items.map((i) => [i.row.kind, i.row.amount_minor, i.pending]),
    [
      ["obligation", 40_000, null],
      ["team", 20_000, null],
      ["support", 15_000, null],
    ],
  );
  assert.equal(items[0].row.due_day, 5);
  assert.equal(items[1].row.project, "Agencia");
});

test("un apoyo sin persona registrada sale pendiente y sin monto inventado", () => {
  const f = rulesToForm(signed());
  const pending = { ...f, support: [{ ...f.support[0], beneficiary_id: "", destination_id: "", amount: "" }] };
  const item = formPayments(pending).find((i) => i.row.kind === "support");
  assert.equal(item?.row.amount_minor, 0);
  assert.equal(item?.row.beneficiary_id, null);
  assert.ok(item?.pending);
});

const newRow = (over: Partial<PaymentRow>): PaymentRow => ({
  id: "p-9",
  kind: "support",
  beneficiary_id: "b-luis",
  destination_id: "d-luis",
  amount_minor: 5_000,
  currency: "USD",
  ...over,
});

test("«Nuevo pago» entra a la lista de su tipo y no repite ids", () => {
  const f = rulesToForm(signed());
  const next = upsertPayment(f, newRow({ purpose: "" }), "Luis");
  assert.equal(next.support.length, 2);
  assert.equal(next.support[1].purpose, "apoyo");
  assert.equal(next.support[1].amount, "50");
  assert.equal(new Set(paymentIds(next)).size, paymentIds(next).length);
});

test("editar un pago propio conserva su clave y su lugar; el rótulo sin descripción es el nombre del contacto", () => {
  const f = rulesToForm(signed());
  const id = f.obligations[0].id;
  const next = upsertPayment(f, newRow({ id, kind: "obligation", beneficiary_id: null, destination_id: "d-rent", due_day: 8, label: null }), "Alquiler casa");
  assert.equal(next.obligations.length, 1);
  assert.equal(next.obligations[0].key, "p-1");
  assert.equal(next.obligations[0].due_day, "8");
  assert.equal(next.obligations[0].label, "Alquiler casa");
});

test("cambiar el tipo de un pago lo pasa a la lista que corresponde", () => {
  const f = rulesToForm(signed());
  const id = f.support[0].id;
  const next = upsertPayment(f, newRow({ id, kind: "team", project: "Estudio", beneficiary_id: "b-mama" }), "Mamá");
  assert.equal(next.support.length, 0);
  assert.equal(next.team.length, 2);
  assert.equal(next.team[1].project, "Estudio");
});

test("quitar un pago lo saca de su lista", () => {
  const f = rulesToForm(signed());
  assert.equal(removePayment(f, f.team[0].id).team.length, 0);
});
