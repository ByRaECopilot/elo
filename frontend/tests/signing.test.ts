// Qué falta para firmar, qué apoyos quedan pendientes y a quién se refiere el texto. Corre con `npm test` (node:test).
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Beneficiary, Destination } from "../src/api/types.ts";
import { matchBeneficiary, matchBiller } from "../src/screens/tell/matching.ts";
import type { Form, SupRow } from "../src/screens/tell/model.ts";
import { isPct, isPositive } from "../src/screens/tell/numbers.ts";
import { draftToForm, formToRules } from "../src/screens/tell/model.ts";
import {
  nothingToSign,
  obligationPendingReason,
  pendingSupportNames,
  isSupportReady,
  unsignedNames,
  signIssues,
  signableSupport,
  supportPendingReason,
} from "../src/screens/tell/signing.ts";

const form = (over: Partial<Form> = {}): Form => ({
  obligations: [
    { id: "o1", key: "alquiler", label: "Alquiler", due_day: "5", amount: "1800", currency: "PEN", destination_id: "d-rent" },
  ],
  team: [],
  support: [],
  capPct: "15",
  buffer: "300",
  goalName: "Viaje a Rosario",
  goalTarget: "1200",
  surplusPct: "30",
  threshold: "100",
  income: "2000",
  ...over,
});
const sup = (over: Partial<SupRow> = {}): SupRow => ({
  id: "s1",
  beneficiary_id: "b-graciela",
  purpose: "luz y gas",
  amount: "90000",
  currency: "ARS",
  destination_id: "d-graciela",
  ...over,
});

const dest = (id: string, label: string, kind: Destination["kind"] = "biller"): Destination => ({
  id,
  beneficiary_id: null,
  kind,
  label,
  masked_address: "",
  provenance: "user_registered",
  replaces_destination_id: null,
  verification: { status: "verified", status_since: "", failed_attempts_24h: 0, max_failed_attempts: 5, held_reason: null },
});
const person = (id: string, display_name: string, relationship: string): Beneficiary => ({
  id,
  display_name,
  relationship,
  telegram_linked: false,
  destinations: [],
});

test("un plan completo no tiene nada pendiente y se puede firmar", () => {
  const f = form({ support: [sup(), sup({ id: "s2", beneficiary_id: "b-tomas", destination_id: "d-tomas", amount: "200000" })] });
  assert.deepEqual(signIssues(f), []);
  assert.equal(signableSupport(f).length, 2);
  assert.deepEqual(pendingSupportNames(f, () => undefined), []);
});

test("el caso del dueño: dos apoyos a personas sin registrar no impiden firmar, y se avisa quiénes quedan fuera", () => {
  const f = form({
    support: [
      sup({ id: "s1", beneficiary_id: "", destination_id: "", amount: "", hint_name: "mamá", purpose: "ayuda" }),
      sup({ id: "s2", beneficiary_id: "", destination_id: "", amount: "", hint_name: "hermano", purpose: "" }),
    ],
    threshold: "50",
    buffer: "100",
  });
  assert.deepEqual(signIssues(f), []);
  assert.deepEqual(signableSupport(f), []);
  assert.deepEqual(pendingSupportNames(f, () => undefined), ["mamá", "hermano"]);
  assert.equal(supportPendingReason(f.support[0]), "Pendiente: registra a esta persona para incluirla");
});

test("un apoyo sin monto, sin cuenta o sin propósito no se firma, aunque la persona esté registrada", () => {
  assert.equal(isSupportReady(sup()), true);
  assert.equal(isSupportReady(sup({ amount: "" })), false);
  assert.equal(isSupportReady(sup({ amount: "0" })), false);
  assert.equal(isSupportReady(sup({ destination_id: "" })), false);
  assert.equal(isSupportReady(sup({ purpose: "  " })), false);
  assert.equal(supportPendingReason(sup({ amount: "" })), "Pendiente: falta el monto para incluirla");
  assert.equal(supportPendingReason(sup({ destination_id: "" })), "Pendiente: registra su cuenta de destino para incluirla");
  assert.equal(supportPendingReason(sup()), null);
  const f = form({ support: [sup({ amount: "" })] });
  assert.deepEqual(pendingSupportNames(f, (s) => (s.beneficiary_id === "b-graciela" ? "Graciela" : undefined)), ["Graciela"]);
});

test("un plan sin ningún pago se puede firmar: hay meses sin nada que pagar", () => {
  const f = form({ obligations: [], support: [sup({ beneficiary_id: "" })] });
  assert.deepEqual(signIssues(f).map((i) => i.text), []);
});

test("lo demás sigue siendo obligatorio y cada pendiente lleva a su campo", () => {
  const f = form({
    obligations: [{ id: "o9", key: "luz", label: "Luz", due_day: "", amount: "", currency: "PEN", destination_id: "d-luz" }],
    capPct: "",
    buffer: "0",
    goalTarget: "",
    threshold: "",
  });
  const issues = signIssues(f);
  assert.deepEqual(issues.map((i) => i.target), [
    { type: "obl", id: "o9" },
    { type: "cap" },
    { type: "buffer" },
    { type: "savings" },
    { type: "threshold" },
  ]);
  assert.equal(issues[0].text, "«Luz»: falta el día (1 a 28) y el monto");
  assert.equal(issues[3].text, "Ahorro: falta cuánto quieres juntar");
});

const orphan = (id: string, label: string): Form["obligations"][number] => ({
  id,
  key: id,
  label,
  due_day: "5",
  amount: "1800",
  currency: "PEN",
  destination_id: "",
});

test("cuenta vacía: alquiler y celular sin destino de pago no bloquean, no se firman y se avisa", () => {
  const f = form({ obligations: [orphan("o1", "alquiler"), orphan("o2", "celular"), form().obligations[0]] });
  assert.deepEqual(signIssues(f), []);
  assert.equal(obligationPendingReason(f.obligations[0]), "Pendiente: registra el destino de pago para incluirlo");
  assert.equal(obligationPendingReason(f.obligations[2]), null);
  assert.deepEqual(unsignedNames(f, () => undefined), ["alquiler", "celular"]);
  const rules = formToRules(f, null, null);
  assert.deepEqual(rules.obligations.map((o) => o.destination_id), ["d-rent"], "el backend nunca recibe un pago sin destino");
});

test("si ningún pago tiene destino, igual se firma: esos pagos quedan pendientes", () => {
  const f = form({ obligations: [orphan("o1", "alquiler"), orphan("o2", "celular")] });
  assert.equal(nothingToSign(f), true);
  assert.deepEqual(signIssues(f).map((i) => i.text), []);
  assert.equal(nothingToSign(form({ obligations: [orphan("o1", "alquiler")], support: [sup()] })), false);
});

test("un pago con destino pero sin monto o día sigue bloqueando", () => {
  const f = form({ obligations: [{ ...form().obligations[0], amount: "", due_day: "" }] });
  assert.equal(signIssues(f)[0].text, "«Alquiler»: falta el día (1 a 28) y el monto");
});

test("el pago al equipo incompleto bloquea, como antes", () => {
  const f = form({ team: [{ id: "t1", beneficiary_id: "", project: "", amount: "250", currency: "USD", destination_id: "" }] });
  assert.equal(signIssues(f)[0].text, "Pago al equipo: falta el colaborador, el proyecto o pagador y su cuenta de destino");
});

test("«mamá» o «Graciela» se emparejan con la persona registrada solo si es una sola", () => {
  const people = [person("g", "Graciela", "mamá"), person("t", "Tomás", "hermano"), person("a", "Arjun", "colaborador")];
  assert.equal(matchBeneficiary("mamá", people)?.id, "g");
  assert.equal(matchBeneficiary("Graciela", people)?.id, "g");
  assert.equal(matchBeneficiary("mi mamá Graciela", people)?.id, "g");
  assert.equal(matchBeneficiary("Tomás", people)?.id, "t");
  assert.equal(matchBeneficiary("hermano", people)?.id, "t");
  assert.equal(matchBeneficiary("Arjun", people), null, "un colaborador no es apoyo familiar");
  assert.equal(matchBeneficiary("mi tía", people), null);
  assert.equal(matchBeneficiary("", people), null);
  assert.equal(matchBeneficiary(undefined, people), null);
  assert.equal(matchBeneficiary("mamá", []), null, "sin personas registradas no hay a quién elegir");
  assert.equal(matchBeneficiary("mamá", [...people, person("g2", "Rosa", "mamá")]), null, "dos mamás: lo elige la persona");
});

test("«alquiler» o «celular e internet» se emparejan con su destino de pago registrado", () => {
  const dests = [dest("r", "Alquiler · Lima"), dest("p", "Celular e internet"), dest("m", "Viaje a Rosario", "own_goal")];
  assert.equal(matchBiller("alquiler", dests)?.id, "r");
  assert.equal(matchBiller("Celular e internet", dests)?.id, "p");
  assert.equal(matchBiller("celular + internet", dests)?.id, "p");
  assert.equal(matchBiller("viaje", dests), null, "solo destinos de pago");
  assert.equal(matchBiller("gimnasio", dests), null);
  assert.equal(matchBiller("a", dests), null);
  assert.equal(matchBiller("alquiler", [dest("r", "Alquiler · Lima"), dest("r2", "Alquiler · Cusco")]), null, "dos alquileres: lo elige la persona");
  assert.equal(matchBiller("alquiler", []), null);
});

test("los números se leen con coma o punto y los porcentajes llegan hasta 100", () => {
  assert.equal(isPositive("12,5"), true);
  assert.equal(isPositive("0"), false);
  assert.equal(isPct("100"), true);
  assert.equal(isPct("101"), false);
});

const rulesOf = (over: Partial<Form> = {}, base: Parameters<typeof formToRules>[1] = null, draft: Parameters<typeof formToRules>[2] = null) =>
  formToRules(form(over), base, draft);

test("en una cuenta nueva el tope por envío es el mayor entre el umbral y la meta, nunca el umbral solo", () => {
  const r = rulesOf({ threshold: "100", income: "2000" });
  assert.equal(r.approval_threshold_minor, 10_000);
  assert.equal(r.per_move_cap_minor, 200_000);
  assert.ok(r.per_move_cap_minor > r.approval_threshold_minor);
  assert.equal(rulesOf({ threshold: "500", income: "200" }).per_move_cap_minor, 50_000);
});

test("el tope por envío del plan vigente se conserva", () => {
  const base = { ...rulesOf(), per_move_cap_minor: 25_000, expected_monthly_income_minor: 150_000 };
  assert.equal(rulesOf({}, base).per_move_cap_minor, 25_000);
});

test("la meta de ingresos que se firma es la del formulario, no un 0", () => {
  assert.equal(rulesOf({ income: "2000" }).expected_monthly_income_minor, 200_000);
  assert.equal(rulesOf({ income: "1.234,5".replace(".", "") }).expected_monthly_income_minor, 123_450);
});

test("si el modelo no extrae la meta, el formulario se la pide a la persona en vez de firmar con 0", () => {
  const view = { mandate: null, beneficiaries: [], own_destinations: [], timezone: "America/Lima", latest_draft: null };
  const { form: f, suggested } = draftToForm({ rules: { approval_threshold_minor: 10_000 }, missing: [], warnings: [] }, view);
  assert.equal(f.income, "");
  assert.equal(suggested.has("income"), false);
  const issue = signIssues({ ...f, obligations: form().obligations }).find((i) => i.target?.type === "income");
  assert.equal(issue?.text, "Meta de ingresos: escribe cuánto esperas cobrar este mes");
  assert.deepEqual(signIssues(form({ income: "2000" })).filter((i) => i.target?.type === "income"), []);
});

test("si el modelo sí trae la meta, entra sugerida al formulario", () => {
  const view = { mandate: null, beneficiaries: [], own_destinations: [], timezone: "America/Lima", latest_draft: null };
  const { form: f, suggested } = draftToForm({ rules: { expected_monthly_income_minor: 250_000 }, missing: [], warnings: [] }, view);
  assert.equal(f.income, "2500");
  assert.equal(suggested.has("income"), true);
});
