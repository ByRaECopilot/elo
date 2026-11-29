import { CalendarClock, ChevronRight, Hand, Pause, PiggyBank } from "lucide-react";
import { useState } from "react";
import type { AppState, Money, PeriodView } from "../api/types";
import { Button } from "../components/Button";
import { useSecondsUntil } from "../components/Countdown";
import { ErrorState, Notice, Skeleton } from "../components/feedback";
import { MonthSimple, YieldBlock } from "../components/MonthSimple";
import { OrderBox } from "../components/OrderBox";
import { BagCard } from "../components/Bag";
import { BeloCard } from "../components/BeloCard";
import { FirstStepsCard } from "../components/FirstStepsCard";
import { CobraEnBelo } from "../components/CobraEnBelo";
import { ShortfallCard } from "../components/ShortfallCard";
import { TelegramCard } from "../components/TelegramCard";
import { PageHeader, Screen } from "../components/Shell";
import { isShort, previewRows } from "../lib/cutPreview";
import { fmtCountdown } from "../lib/format";
import { useAuth } from "../auth/AuthContext";
import { useRouter } from "../router";
import { useStore } from "../store/AppStore";

const card = "rounded-lg border border-border bg-surface p-4 shadow-card md:p-5";

function Bar({ label, ratio, tone = "bg-primary" }: { label: string; ratio: number; tone?: string }) {
  const pct = Math.max(0, Math.min(100, ratio * 100));
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(pct)}
      className="h-2 overflow-hidden rounded-full bg-surface-2"
    >
      <div className={`h-full rounded-full ${tone} transition-[width] duration-[var(--dur-slow)]`} style={{ width: `${pct}%` }} />
    </div>
  );
}

/** Fracción de `part` sobre `whole` a partir de `amount_minor` (solo para dibujar la barra; el texto es `display`). */
const ratio = (part: number, whole: number) => (whole > 0 ? part / whole : 0);

function NextCutCard({ period, app }: { period: PeriodView; app: AppState }) {
  const { go } = useRouter();
  const { cutDeadlineMs, revealing, mandate } = useStore();
  const left = useSecondsUntil(cutDeadlineMs);
  const next = period.next_cut;
  const mp = period.month_progress;
  // La barra existe desde el primer día: el período empieza en el último corte o, sin cortes, en el inicio del mes
  // o la firma del plan (lo calcula el servidor en `period_start`).
  const startMs = Date.parse(period.period_start);
  const dueMs = next ? Date.parse(next.scheduled_for) : null;
  const elapsed = dueMs !== null && dueMs > startMs ? ratio(Date.now() - startMs, dueMs - startMs) : null;

  return (
    <section aria-label="Próximo corte" className={card}>
      <div className="flex items-start justify-between gap-3">
        <h2 className="t-h3 flex items-center gap-2">
          <CalendarClock size={20} aria-hidden className="text-muted" /> Próximo corte
        </h2>
        {next && (
          <span className="inline-flex h-6 items-center rounded-full border border-border-strong px-2 t-caption font-semibold text-muted">
            {next.trigger === "demo" ? "Corte de prueba" : "Según tu plan"}
          </span>
        )}
      </div>

      {next ? (
        <>
          <div className="mt-2 flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <span className="t-amount-lg money">{next.scheduled_local}</span>
            <span role="timer" aria-live="off" className="t-body text-muted">
              {revealing || (left !== null && left <= 0) ? "Elo está repartiendo…" : left === null ? "" : `faltan ${fmtCountdown(left)}`}
            </span>
          </div>
          {elapsed !== null && (
            <div className="mt-3 space-y-1">
              <Bar label="Avance del período" ratio={elapsed} tone="bg-border-strong" />
              <p className="t-caption text-muted">
                {period.last_cut_at ? "Avance del período, desde el último corte." : "Avance del período, desde que empezó."}
              </p>
            </div>
          )}
        </>
      ) : (
        <div className="mt-3">
          <Notice
            icon={Hand}
            action={
              <Button compact variant="primary" onClick={() => go("/plan/cuentame")}>
                Firmar mi plan
              </Button>
            }
          >
            Falta tu firma. Sin plan firmado, Elo no programa cortes.
          </Notice>
        </div>
      )}

      <div className="mt-5 grid gap-5 lg:grid-cols-2">
        <div>
          <h3 className="t-small font-semibold text-muted">Cobrado en este período</h3>
          <div className="money t-amount-lg">{period.collected.display}</div>
          {period.collections.length === 0 ? (
            <p className="mt-1 t-small text-muted">Todavía no entró ningún cobro. Cuando entre, Elo lo guarda hasta el corte.</p>
          ) : (
            <ul className="mt-2 divide-y divide-border">
              {period.collections.map((c) => (
                <li key={c.movement_id} className="flex items-start justify-between gap-3 py-2 t-small">
                  <span className="min-w-0">
                    <span className="block font-medium">{c.payer_label ?? "Cobro"}</span>
                    <span className="block text-muted">{c.occurred_local}</span>
                  </span>
                  <span className="money shrink-0 font-semibold">{c.amount.display}</span>
                </li>
              ))}
            </ul>
          )}
          <div className="mt-4 space-y-1">
            <Bar label="Cobrado del mes frente a lo esperado" ratio={ratio(mp.collected_month.amount_minor, mp.expected_month.amount_minor)} />
            <p className="t-small">
              {mp.collected_month.display} de {mp.expected_month.display} esperados este mes
            </p>
            <p className="t-caption text-muted">
              Pagos propios cubiertos: {mp.obligations_covered} de {mp.obligations_total}
            </p>
          </div>
        </div>

        <div>
          <h3 className="t-small font-semibold text-muted">Si el corte fuera ahora</h3>
          {period.preview ? (
            <>
              <div className={`mt-1 ${PREVIEW_GRID} t-caption text-muted`} aria-hidden="true">
                <span />
                <span className="text-right">Requerido</span>
                <span className="text-right">Proyectado</span>
              </div>
              <ul className="divide-y divide-border">
                {previewRows(period.preview, mandate?.mandate?.rules.priority_order).map((r) => (
                  <PreviewRow key={r.key} label={r.label} required={r.required} projected={r.projected} />
                ))}
              </ul>
              <p className="mt-2 t-caption text-muted">Es solo una vista previa: todavía no se mueve nada.</p>
            </>
          ) : (
            <p className="mt-1 t-small text-muted">
              {period.collections.length === 0
                ? "Cuando entre un cobro, aquí verás cómo lo repartiría Elo."
                : "No hay nada para repartir todavía."}
            </p>
          )}
        </div>
      </div>
      {app.paused && (
        <p className="mt-4 t-small font-medium text-visto" role="status">
          El asistente está en pausa: en el corte no se moverá nada.
        </p>
      )}
    </section>
  );
}

function GoalCard({ app }: { app: AppState }) {
  const g = app.balances.goal;
  return (
    <section aria-label={`Meta ${g.name}`} className={card}>
      <h2 className="t-h3 flex items-center gap-2">
        <PiggyBank size={20} aria-hidden className="text-muted" /> {g.name}
      </h2>
      <div className="mt-2 money t-amount-lg">{g.amount.display}</div>
      <p className="t-small text-muted">de {g.target.display} · {Math.round(g.progress_bps / 100)} %</p>
      <div className="mt-3">
        <Bar label={`Avance de ${g.name}`} ratio={g.progress_bps / 10000} />
      </div>
      {g.yield_month ? (
        <YieldBlock y={g.yield_month} className="mt-4" />
      ) : (
        <p className="mt-4 t-small text-muted">Todavía no hay rendimiento este mes.</p>
      )}
    </section>
  );
}

export function PanelScreen() {
  const { app, period, month, mandate, refreshPeriod, refreshMonth, setPaused } = useStore();
  const { go } = useRouter();
  const { kind } = useAuth();
  const [welcome, setWelcome] = useState(() => localStorage.getItem("apoyo.bienvenida") !== "1");
  if (!app) return null;
  const first = app.persona.display_name.split(" ")[0];

  return (
    <Screen wide>
      <PageHeader title={`Hola, ${first}`} subtitle="Elo propone y tú decides." />

      {welcome && (
        <div className="mb-4 rounded-lg border border-primary/30 bg-primary-soft p-4 anim-rise">
          <p className="t-small">
            <strong>Así funciona.</strong> Elo es el agente que administra tu belo: junta lo que cobras, propone el reparto en
            cada corte y te pide tu OK para lo grande.
          </p>
          <Button
            compact
            className="mt-3"
            onClick={() => {
              localStorage.setItem("apoyo.bienvenida", "1");
              setWelcome(false);
            }}
          >
            Entendido
          </Button>
        </div>
      )}

      <div className="mb-4 space-y-3 empty:hidden">
        {app.paused && (
          <Notice
            icon={Pause}
            tone="neutral"
            role="status"
            action={
              <Button compact variant="primary" onClick={() => void setPaused(false)}>
                Reanudar
              </Button>
            }
          >
            Asistente en pausa: no muevo nada hasta que lo reanudes.
          </Notice>
        )}
        {app.pending_approvals > 0 && (
          <Notice
            icon={Hand}
            role="status"
            action={
              <Button compact variant="primary" onClick={() => go("/actividad")}>
                Ir a Actividad
              </Button>
            }
          >
            {app.pending_approvals === 1 ? "Falta 1 OK tuyo" : `Faltan ${app.pending_approvals} OK tuyos`} para enviar apoyo.
          </Notice>
        )}
      </div>

      <FirstStepsCard />

      <ShortfallCard notices={period?.shortfall ?? []} />

      {/* En escritorio: izquierda = corte, mes y guía; derecha = meta y Telegram, que abarca las dos filas para no
          dejar huecos bajo el corte cuando la columna derecha es más alta. En móvil el orden es el de siempre. */}
      <div className="grid gap-4 lg:grid-cols-12">
        <div className="lg:col-span-7 lg:col-start-1">
          {period ? (
            <NextCutCard period={period} app={app} />
          ) : (
            <ErrorState title="No pude cargar tu próximo corte." safe="No se movió nada de tu dinero." onRetry={() => void refreshPeriod()} />
          )}
        </div>
        <div className="space-y-4 lg:col-span-5 lg:col-start-8 lg:row-span-2 lg:row-start-1">
          <GoalCard app={app} />
          <BagCard />
          {kind === "demo" && <TelegramCard />}
          <BeloCard />
          <CobraEnBelo />
        </div>
        <div className="space-y-4 lg:col-span-7 lg:col-start-1">
          <OrderBox />
          <section aria-label="Tu mes, en simple" className={card}>
            {month ? (
              <>
                <MonthSimple month={month} />
                <Button variant="ghost" compact className="mt-3" onClick={() => go("/resumen")}>
                  Ver el detalle <ChevronRight size={16} aria-hidden />
                </Button>
              </>
            ) : mandate ? (
              <ErrorState title="No pude armar tu mes." safe="Tus datos están intactos." onRetry={() => void refreshMonth()} />
            ) : (
              <Skeleton className="h-48" />
            )}
          </section>
        </div>
      </div>
    </Screen>
  );
}

/** Grilla de 3 columnas (concepto | requerido | proyectado): encabezados y montos comparten columna y caben en 375 px. */
const PREVIEW_GRID = "grid grid-cols-[minmax(0,1fr)_6.25rem_6.25rem] items-baseline gap-x-2";

function PreviewRow({ label, required, projected }: { label: string; required: Money; projected: Money }) {
  return (
    <li className={`${PREVIEW_GRID} py-2 t-small`}>
      <span className="min-w-0">{label}</span>
      <span className="money text-right">
        <span className="sr-only">Requerido: </span>
        {required.display}
      </span>
      <span className={`money text-right font-semibold ${isShort(required, projected) ? "text-visto" : ""}`}>
        <span className="sr-only">Proyectado: </span>
        {projected.display}
      </span>
    </li>
  );
}
