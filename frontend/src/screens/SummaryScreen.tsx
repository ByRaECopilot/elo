import { Hand, Inbox } from "lucide-react";
import { Button } from "../components/Button";
import { EmptyState, ErrorState, Notice } from "../components/feedback";
import { ExpenseBreakdown, ExpenseList } from "../components/Expenses";
import { MonthSimple, YieldBlock } from "../components/MonthSimple";
import { PageHeader, Screen } from "../components/Shell";
import { monthTitle } from "../lib/format";
import { spoken } from "../lib/spoken";
import { useRouter } from "../router";
import { useStore } from "../store/AppStore";

/** Tu mes, en simple: la cuenta entró − pagos − apoyo − guardado − reserva − gastos = libre, con su frase, el apoyo por propósito y lo pagado con belo por categoría. */
export function SummaryScreen() {
  const { app, month, expenses, refreshMonth } = useStore();
  const { go } = useRouter();

  if (!app) return null;

  if (!month)
    return (
      <Screen>
        <PageHeader title="Tu mes en simple" />
        <ErrorState title="No pude armar tu mes." safe="Tus datos están intactos." onRetry={() => void refreshMonth()} />
      </Screen>
    );

  const title = `Tu mes en simple · ${monthTitle(month.month)}`;

  if (month.came_in.amount_minor === 0)
    return (
      <Screen>
        <PageHeader title={title} />
        <EmptyState
          icon={Inbox}
          title="Aún no hay nada que contar este mes."
          text="Aparecerá cuando entre un cobro."
          action={
            <Button variant="primary" onClick={() => go("/panel")}>
              Ir al Panel
            </Button>
          }
        />
      </Screen>
    );

  const pending = app.pending_approvals;
  return (
    <Screen>
      <PageHeader title={title} />

      {pending > 0 && (
        <div className="mb-4">
          <Notice
            icon={Hand}
            role="status"
            action={
              <Button compact onClick={() => go("/actividad")}>
                Ir a Actividad
              </Button>
            }
          >
            {pending === 1 ? "Falta 1 OK tuyo" : `Faltan ${pending} OK tuyos`} para completar el mes.
          </Notice>
        </div>
      )}

      <section className="rounded-lg border border-border bg-surface p-4 shadow-card anim-rise" aria-label="Lo que pasó este mes">
        <p className="t-h3 leading-7">{month.text}</p>
      </section>

      <section className="mt-3 rounded-lg border border-border bg-surface p-4 shadow-card md:p-5">
        <MonthSimple month={month} title="La cuenta" />
      </section>

      {(month.team_payments?.length ?? 0) > 0 && (
        <section className="mt-3 rounded-lg border border-border bg-surface p-4 shadow-card md:p-5">
          <h2 className="t-h3">Tu equipo</h2>
          <ul className="mt-2 divide-y divide-border">
            {month.team_payments?.map((s) => (
              <li key={`${s.beneficiary}-${s.purpose}`} className="flex items-start justify-between gap-3 py-3 t-small">
                <span className="sr-only">{spoken(s.beneficiary, s.purpose, s.debit.display)}</span>
                <span aria-hidden className="min-w-0">
                  <span className="block font-semibold">{s.beneficiary}</span>
                  <span className="block text-muted">{s.purpose}</span>
                </span>
                <span aria-hidden className="money shrink-0 text-right font-bold">
                  {s.debit.display}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {month.support_by_purpose.length > 0 && (
        <section className="mt-3 rounded-lg border border-border bg-surface p-4 shadow-card md:p-5">
          <h2 className="t-h3">A quién apoyaste</h2>
          <ul className="mt-2 divide-y divide-border">
            {month.support_by_purpose.map((s) => (
              <li key={`${s.beneficiary}-${s.purpose}`} className="flex items-start justify-between gap-3 py-3 t-small">
                <span className="sr-only">{spoken(s.beneficiary, s.purpose, s.debit.display, `equivale a ${s.pay.display}`)}</span>
                <span aria-hidden className="min-w-0">
                  <span className="block font-semibold">{s.beneficiary}</span>
                  <span className="block text-muted">{s.purpose}</span>
                </span>
                <span aria-hidden className="money shrink-0 text-right font-bold">
                  {s.debit.display}
                  <span className="block t-caption font-medium text-muted">≈ {s.pay.display}</span>
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {month.expenses_by_category.length > 0 && (
        <section className="mt-3 rounded-lg border border-border bg-surface p-4 shadow-card md:p-5">
          <ExpenseBreakdown totals={month.expenses_by_category} total={month.expenses.display} />
        </section>
      )}

      {expenses && expenses.expenses.length > 0 && (
        <section className="mt-3 rounded-lg border border-border bg-surface p-4 shadow-card md:p-5">
          <ExpenseList view={expenses} />
        </section>
      )}

      {month.yield && <YieldBlock y={month.yield} className="mt-3" />}
    </Screen>
  );
}
