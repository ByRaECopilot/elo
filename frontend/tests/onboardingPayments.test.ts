import { strict as assert } from "node:assert";
import { test } from "node:test";
import type { Beneficiary, Destination, PaymentRow } from "../src/api/types.ts";
import {
  contactError,
  contactOfRow,
  contactsOf,
  contactsWithPayments,
  issueText,
  rowOfValues,
  valuesOfRow,
} from "../src/lib/onboardingPayments.ts";

const dest = (id: string, label: string, kind: Destination["kind"], beneficiary_id: string | null): Destination => ({
  id,
  beneficiary_id,
  kind,
  label,
  masked_address: "",
  provenance: "user_registered",
  replaces_destination_id: null,
  verification: { status: "pending_verification", status_since: "", failed_attempts_24h: 0, max_failed_attempts: 5, held_reason: null },
});
const ben = (id: string, name: string, relationship: string, destinations: Destination[]): Beneficiary => ({
  id,
  display_name: name,
  relationship,
  telegram_linked: false,
  destinations,
});

const view = {
  beneficiaries: [
    ben("b1", "Graciela", "mamá", [dest("d1", "Graciela · cuenta", "bank_account", "b1")]),
    ben("b2", "Arjun", "colaborador", [dest("d2", "Arjun · belo", "belo_tag", "b2")]),
    ben("b3", "Tomás", "hermano", []),
  ],
  own_destinations: [dest("d9", "Alquiler · Lima", "biller", null), dest("g", "Mi meta", "own_goal", null)],
};
const contacts = contactsOf(view);

test("los contactos son personas, colaboradores y servicios; la meta del sistema no cuenta", () => {
  assert.deepEqual(
    contacts.map((c) => [c.name, c.kind, c.destinationId]),
    [
      ["Graciela", "person", "d1"],
      ["Arjun", "team", "d2"],
      ["Tomás", "person", null],
      ["Alquiler · Lima", "biller", "d9"],
    ],
  );
  assert.deepEqual(contactsOf(null), []);
});

test("cada tipo de pago admite solo su tipo de contacto, y el contacto necesita cuenta", () => {
  assert.equal(contactError(contacts, "p:b1", "support"), null);
  assert.equal(contactError(contacts, "b:d9", "obligation"), null);
  assert.equal(contactError(contacts, "p:b2", "team"), null);
  assert.equal(contactError(contacts, "b:d9", "support"), "Para un apoyo elige a una persona.");
  assert.equal(contactError(contacts, "p:b1", "obligation"), "Para un pago elige un servicio o proveedor.");
  assert.equal(contactError(contacts, "p:b1", "team"), "Para el equipo elige a un colaborador.");
  assert.equal(contactError(contacts, "p:b3", "support"), "Primero agrega su cuenta de destino.");
  assert.equal(contactError(contacts, "", "support"), "Elige un contacto.");
});

test("un apoyo lleva persona, cuenta y propósito opcional; el monto se guarda en unidades mínimas", () => {
  const row = rowOfValues(contacts, { contact: "p:b1", kind: "support", amount: "90000", currency: "ARS", purpose: " luz y gas " }, "p-1");
  assert.deepEqual(row, {
    id: "p-1",
    kind: "support",
    beneficiary_id: "b1",
    destination_id: "d1",
    amount_minor: 9_000_000,
    currency: "ARS",
    purpose: "luz y gas",
  });
});

test("un pago no lleva persona y exige un día de 1 a 28", () => {
  const ok = rowOfValues(contacts, { contact: "b:d9", kind: "obligation", amount: "1800,50", currency: "PEN", due_day: "5", purpose: "" }, "p-2");
  assert.deepEqual(ok, {
    id: "p-2",
    kind: "obligation",
    beneficiary_id: null,
    destination_id: "d9",
    amount_minor: 180_050,
    currency: "PEN",
    due_day: 5,
  });
  assert.equal(rowOfValues(contacts, { contact: "b:d9", kind: "obligation", amount: "10", currency: "PEN", due_day: "29" }, "p-2"), null);
  assert.equal(rowOfValues(contacts, { contact: "b:d9", kind: "obligation", amount: "10", currency: "PEN", due_day: "" }, "p-2"), null);
});

test("el pago al equipo exige el proyecto", () => {
  const base = { contact: "p:b2", kind: "team", amount: "300", currency: "USD" };
  assert.equal(rowOfValues(contacts, { ...base, project: "  " }, "p-3"), null);
  assert.equal(rowOfValues(contacts, { ...base, project: "Agencia" }, "p-3")?.project, "Agencia");
});

test("montos o monedas inválidos no producen fila", () => {
  const base = { contact: "p:b1", kind: "support", amount: "100", currency: "ARS" };
  assert.ok(rowOfValues(contacts, base, "p-1"));
  assert.equal(rowOfValues(contacts, { ...base, amount: "0" }, "p-1"), null);
  assert.equal(rowOfValues(contacts, { ...base, amount: "abc" }, "p-1"), null);
  assert.equal(rowOfValues(contacts, { ...base, currency: "EUR" }, "p-1"), null);
  assert.equal(rowOfValues(contacts, { ...base, contact: "p:b3" }, "p-1"), null);
});

test("editar una fila devuelve los mismos valores que la crearon", () => {
  const values = { contact: "b:d9", kind: "obligation", amount: "1800", currency: "PEN", due_day: "5", purpose: "Alquiler", project: "" };
  const row = rowOfValues(contacts, values, "p-2") as PaymentRow;
  assert.deepEqual(valuesOfRow(contacts, row), values);
});

test("una fila se liga a su contacto por persona o por servicio", () => {
  const rows: PaymentRow[] = [
    { id: "p-1", kind: "support", beneficiary_id: "b1", destination_id: "d1", amount_minor: 1, currency: "USD" },
    { id: "p-2", kind: "obligation", beneficiary_id: null, destination_id: "d9", amount_minor: 1, currency: "USD", due_day: 5 },
  ];
  assert.equal(contactOfRow(contacts, rows[0])?.name, "Graciela");
  assert.equal(contactOfRow(contacts, rows[1])?.name, "Alquiler · Lima");
  assert.deepEqual([...contactsWithPayments(contacts, rows)].sort(), ["b:d9", "p:b1"]);
});

test("los problemas del servidor salen en humano y por fila", () => {
  const issues = [{ row_id: "p-1", path: "destination_id:x", code: "UNREGISTERED_DESTINATION" }];
  assert.equal(issueText(issues, "p-1"), "Su cuenta ya no está registrada.");
  assert.equal(issueText(issues, "p-2"), null);
  assert.equal(issueText([{ row_id: "p-3", path: "x", code: "OTRO" }], "p-3"), "Revisa este pago.");
});
