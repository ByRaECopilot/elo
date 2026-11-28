import { useState } from "react";
import { CircleHelp } from "lucide-react";
import type { ExpenseCategory, ExpenseCategoryTotal, ExpensesView, ExpenseView } from "../api/types";
import { countPagos, spoken } from "../lib/spoken";
import { useStore } from "../store/AppStore";

const field = "min-h-11 rounded-md border border-border-strong bg-surface px-3 t-small placeholder:text-faint";

/** Lo pagado con belo, por categoría: USD (lo que resta de libre) y, debajo, lo que se pagó en su moneda. */
export function ExpenseBreakdown({ totals, total }: { totals: ExpenseCategoryTotal[]; total: string }) {
  return (
    <div>
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="t-h3">Gastos con belo</h2>
        <span className="money t-amount-lg">{total}</span>
      </div>
      <p className="mt-1 t-caption text-muted">Elo los trae de tu cuenta y los categoriza. Se restan de tu libre; no mueven dinero.</p>
      <ul className="mt-2 divide-y divide-border">
        {totals.map((c) => (
          <li key={c.category} className="flex items-baseline justify-between gap-3 py-2 t-body">
            <span className="sr-only">
              {spoken(c.label, countPagos(c.count), c.amount.display, c.original.map((o) => o.display).join(", "))}
            </span>
            <span aria-hidden className="min-w-0">
              {c.label}
              <span className="ml-2 t-caption text-muted">{countPagos(c.count)}</span>
            </span>
            <span aria-hidden className="money shrink-0 text-right font-semibold">
              {c.amount.display}
              <span className="block t-caption font-medium text-muted">{c.original.map((o) => o.display).join(" · ")}</span>
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Los pagos del mes con su categoría editable y un detalle opcional. */
export function ExpenseList({ view }: { view: ExpensesView }) {
  return (
    <div>
      <h2 className="t-h3">Tus pagos del mes</h2>
      <ul className="mt-2 divide-y divide-border">
        {view.expenses.map((e) => (
          <ExpenseRow key={e.id} e={e} categories={view.categories} />
        ))}
      </ul>
    </div>
  );
}

function ExpenseRow({ e, categories }: { e: ExpenseView; categories: ExpensesView["categories"] }) {
  const { labelExpense } = useStore();
  const [note, setNote] = useState(e.note ?? "");
  const [saving, setSaving] = useState(false);

  const saveNote = async () => {
    const next = note.trim();
    if (next === (e.note ?? "")) return;
    setSaving(true);
    const ok = await labelExpense(e.id, { note: next || null });
    if (!ok) setNote(e.note ?? "");
    setSaving(false);
  };
  const pick = async (category: ExpenseCategory) => {
    if (category === e.category && !e.doubtful) return;
    setSaving(true);
    await labelExpense(e.id, { category });
    setSaving(false);
  };

  return (
    <li className="py-3">
      <div className="flex items-start justify-between gap-3">
        <span className="sr-only">
          {spoken(e.merchant, e.occurred_local, e.amount.display, e.amount.currency !== "USD" && `equivale a ${e.usd.display}`)}
        </span>
        <span aria-hidden className="min-w-0">
          <span className="block t-body font-semibold">{e.merchant}</span>
          <span className="block t-caption text-muted">{e.occurred_local}</span>
        </span>
        <span aria-hidden className="money shrink-0 text-right font-bold">
          {e.amount.display}
          {e.amount.currency !== "USD" && <span className="block t-caption font-medium text-muted">≈ {e.usd.display}</span>}
        </span>
      </div>
      {e.doubtful && (
        <p className="mt-1 flex items-center gap-1.5 t-caption text-visto" role="status">
          <CircleHelp size={14} aria-hidden /> Elo no sabe en qué categoría va. Elígela tú.
        </p>
      )}
      <div className="mt-2 grid gap-2 sm:grid-cols-[minmax(0,12rem)_1fr]">
        <select
          aria-label={`Categoría de ${e.merchant}`}
          className={field}
          value={e.category}
          disabled={saving}
          onChange={(ev) => void pick(ev.target.value as ExpenseCategory)}
        >
          {categories.map((c) => (
            <option key={c.key} value={c.key}>
              {c.label}
            </option>
          ))}
        </select>
        <input
          aria-label={`Detalle de ${e.merchant}`}
          className={field}
          type="text"
          maxLength={60}
          placeholder="Agrega un detalle (opcional)"
          value={note}
          disabled={saving}
          onChange={(ev) => setNote(ev.target.value)}
          onBlur={() => void saveNote()}
          onKeyDown={(ev) => {
            if (ev.key === "Enter") ev.currentTarget.blur();
          }}
        />
      </div>
    </li>
  );
}
