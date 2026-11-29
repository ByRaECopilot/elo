import { CircleAlert, Pencil, Plus, Trash2 } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import type { PaymentRow } from "../../api/types";
import { Button, IconButton } from "../../components/Button";
import { Skeleton } from "../../components/feedback";
import { fmtMinor } from "../../lib/format";
import { KIND_LABEL, newRowId, paymentDetail } from "../../lib/onboarding";
import {
  contactError,
  contactOfRow,
  contactsOf,
  contactsWithPayments,
  issueText,
  rowOfValues,
  valuesOfRow,
  type Contact,
} from "../../lib/onboardingPayments";
import { useStore } from "../../store/AppStore";
import { EditSheet, type Field } from "../tell/EditSheet";
import { isDay, isPositive } from "../tell/numbers";
import { required } from "../tell/Register";
import { Footer } from "./Footer";
import type { StepCtx } from "./Steps";

const positive = (msg: string) => (v: string) => (isPositive(v) ? null : msg);
const CURRENCIES = [
  { value: "USD", label: "Dólares (USD)" },
  { value: "PEN", label: "Soles (S/)" },
  { value: "ARS", label: "Pesos argentinos (ARS)" },
];
const KINDS = [
  { value: "support", label: "Apoyo" },
  { value: "obligation", label: "Pago" },
  { value: "team", label: "Equipo" },
];
const KIND_HELP = "Apoyo: envío a tu familia o remesas. Pago: algo fijo, como el alquiler. Equipo: a quien trabaja contigo.";

/** Una fila de pago: contacto · tipo, cuándo, monto y sus acciones. La comparten el asistente y la pestaña Plan. */
export function PaymentListLine({
  name,
  kind,
  when,
  amount,
  problem,
  fresh,
  onEdit,
  onRemove,
}: {
  name: string;
  kind: PaymentRow["kind"];
  when: string;
  amount: string;
  problem: string | null;
  fresh: boolean;
  onEdit: () => void;
  onRemove: () => void;
}) {
  return (
    <li className={`flex min-h-[72px] items-center gap-2 px-1 py-2 ${fresh ? "row-new anim-rise" : ""}`}>
      <div className="min-w-0 flex-1">
        <div className="truncate t-small font-medium">
          {name} · {KIND_LABEL[kind]}
        </div>
        <div className="t-caption text-muted">{when}</div>
        {problem && (
          <div className="mt-0.5 inline-flex items-center gap-1 rounded-full border border-visto-bd bg-visto-bg px-2 t-caption font-semibold text-visto">
            <CircleAlert size={12} aria-hidden /> {problem}
          </div>
        )}
      </div>
      <span className="money shrink-0 t-small font-semibold">{amount}</span>
      <IconButton label={`Editar pago a ${name}`} onClick={onEdit}>
        <Pencil size={18} aria-hidden />
      </IconButton>
      <IconButton label={`Quitar pago a ${name}`} onClick={onRemove}>
        <Trash2 size={18} aria-hidden />
      </IconButton>
    </li>
  );
}

function PaymentLine({ row, contact, problem, fresh, onEdit, onRemove }: { row: PaymentRow; contact?: Contact; problem: string | null; fresh: boolean; onEdit: () => void; onRemove: () => void }) {
  return (
    <PaymentListLine
      name={contact?.name ?? "Contacto"}
      kind={row.kind}
      when={paymentDetail(row)}
      amount={fmtMinor(row.amount_minor, row.currency)}
      problem={problem}
      fresh={fresh}
      onEdit={onEdit}
      onRemove={onRemove}
    />
  );
}

/* ---------------- O5 · Pagos ---------------- */
export function PaymentsStep({ ctx }: { ctx: StepCtx }) {
  const { mandate } = useStore();
  const contacts = useMemo(() => contactsOf(mandate), [mandate]);
  const rows = ctx.view.draft.payments;
  const initial = useRef(new Set(rows.map((r) => r.id)));
  const [editing, setEditing] = useState<{ row: PaymentRow | null } | null>(null);
  const done = ctx.view.steps.find((s) => s.key === "payments")?.done ?? false;
  const without = contacts.filter((c) => !contactsWithPayments(contacts, rows).has(c.key) && c.kind !== "biller");

  async function remove(row: PaymentRow) {
    await ctx.save({ payments: rows.filter((r) => r.id !== row.id) });
  }

  return (
    <>
      {!mandate ? (
        <Skeleton className="h-[72px]" />
      ) : rows.length === 0 ? (
        <p className="py-3 t-small text-muted">Aún no hay pagos. Agrega el primero.</p>
      ) : (
        <ul className="divide-y divide-border">
          {rows.map((r) => (
            <PaymentLine
              key={r.id}
              row={r}
              contact={contactOfRow(contacts, r)}
              problem={issueText(ctx.view.issues, r.id)}
              fresh={!initial.current.has(r.id)}
              onEdit={() => setEditing({ row: r })}
              onRemove={() => void remove(r)}
            />
          ))}
        </ul>
      )}
      {without.length > 0 && rows.length > 0 && (
        <p className="mt-2 t-caption text-muted">Sin pago aún: {without.map((c) => c.name).join(", ")}.</p>
      )}
      <Button compact className="mt-3" icon={<Plus size={16} aria-hidden />} onClick={() => setEditing({ row: null })}>
        Nuevo pago
      </Button>

      <PaymentSheet
        key={editing?.row?.id ?? (editing ? "nuevo" : "cerrado")}
        open={editing !== null}
        row={editing?.row ?? null}
        contacts={contacts}
        taken={rows.map((r) => r.id)}
        error={ctx.saveError}
        saving={ctx.saving}
        onClose={() => {
          setEditing(null);
          ctx.clearError();
        }}
        onSave={async (next) => {
          const payments = editing?.row ? rows.map((r) => (r.id === next.id ? next : r)) : [...rows, next];
          if (await ctx.save({ payments })) setEditing(null);
        }}
      />

      <Footer
        onBack={ctx.goBack}
        onNext={ctx.goNext}
        nextDisabled={!done}
        note={!done ? (rows.length === 0 ? "Agrega al menos un pago." : "Revisa los pagos marcados.") : null}
        error={editing ? null : ctx.saveError}
      />
    </>
  );
}

/* ---------------- S2 · Nuevo pago / Editar pago ---------------- */
export function PaymentSheet({
  open,
  row,
  contacts,
  taken,
  error,
  saving,
  onClose,
  onSave,
}: {
  open: boolean;
  row: PaymentRow | null;
  contacts: Contact[];
  taken: string[];
  error: string | null;
  saving: boolean;
  onClose: () => void;
  onSave: (row: PaymentRow) => void;
}) {
  const fields: Field[] = [
    {
      name: "contact",
      label: "Contacto",
      kind: "select",
      options: contacts.map((c) => ({ value: c.key, label: `${c.name} (${c.relationship})` })),
      validate: (v, all) => contactError(contacts, v, all.kind),
    },
    { name: "kind", label: "Tipo", kind: "select", options: KINDS, hint: KIND_HELP, validate: required("Elige el tipo.") },
    { name: "amount", label: "Monto", kind: "text", inputMode: "decimal", validate: positive("Escribe un monto mayor que cero.") },
    { name: "currency", label: "Moneda", kind: "select", options: CURRENCIES, validate: required("Elige la moneda.") },
    {
      name: "due_day",
      label: "Día del mes (1 a 28)",
      kind: "text",
      inputMode: "numeric",
      showWhen: (all) => all.kind === "obligation",
      validate: (v) => (isDay(v) ? null : "Elige un día entre 1 y 28."),
    },
    {
      name: "purpose",
      label: "Para qué (opcional)",
      kind: "text",
      showWhen: (all) => all.kind === "support" || all.kind === "obligation",
      validate: () => null,
    },
    {
      name: "project",
      label: "Se le paga cuando cobras (proyecto o pagador)",
      kind: "text",
      showWhen: (all) => all.kind === "team",
      validate: required("Escribe el proyecto o el pagador, por ejemplo «Proyecto con agencia»."),
    },
  ];
  const initial = row ? valuesOfRow(contacts, row) : { contact: "", kind: "", amount: "", currency: "USD", due_day: "", purpose: "", project: "" };

  return (
    <EditSheet
      open={open}
      title={row ? "Editar pago" : "Nuevo pago"}
      fields={fields}
      initial={initial}
      error={error}
      saving={saving}
      onClose={onClose}
      onSave={(values) => {
        const next = rowOfValues(contacts, values, row?.id ?? newRowId(taken));
        if (next) onSave(next);
      }}
    />
  );
}
