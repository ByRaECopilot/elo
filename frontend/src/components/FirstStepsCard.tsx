import { Check, ChevronDown, ChevronRight, Link2, Pencil, ShieldCheck, Signature, Users, WalletCards, type LucideIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../api";
import type { OnboardingView } from "../api/types";
import { cardCount, cardRows, nextRow, type CardRow } from "../lib/onboarding";
import { clearCelebrate, isCardCollapsed, isCelebrating, setCardCollapsed } from "../lib/onboardingSession";
import { useRouter } from "../router";
import { useStore } from "../store/AppStore";
import { Skeleton } from "./feedback";
import { ProgressRing } from "./ProgressRing";

// un icono por paso, en el orden de la tarjeta: belo, meta, contactos, montos, tope y firma
const ICONS: LucideIcon[] = [Link2, Pencil, Users, WalletCards, ShieldCheck, Signature];

function Row({ row, next, onOpen }: { row: CardRow; next: boolean; onOpen: () => void }) {
  const Icon = ICONS[row.n - 1] ?? Check;
  const base = "flex w-full items-center gap-3 px-4 text-left transition-colors hover:brightness-[0.98]";
  if (row.done && row.note) {
    // Dejado para después o no disponible: cuenta en el avance pero no se pinta como hecho.
    const inner = (
      <>
        <span className="flex size-10 shrink-0 items-center justify-center rounded-full border border-border-strong text-muted">
          <Icon size={20} aria-hidden />
        </span>
        <span className="min-w-0 flex-1 t-small font-medium">{row.doneText}</span>
        {row.note === "later" && <ChevronRight size={20} aria-hidden className="shrink-0 text-primary" />}
      </>
    );
    return (
      <li>
        {row.note === "later" ? (
          <button type="button" onClick={onOpen} className={`${base} min-h-14 text-muted`}>
            {inner}
          </button>
        ) : (
          <div className={`${base} min-h-14 text-muted`}>{inner}</div>
        )}
      </li>
    );
  }
  if (row.done)
    return (
      <li>
        <button type="button" onClick={onOpen} className={`${base} min-h-14 text-muted`}>
          <span className="flex size-10 shrink-0 items-center justify-center rounded-full border border-auto-bd bg-auto-bg text-auto">
            <Check size={20} aria-hidden className="anim-pop" />
          </span>
          <span className="t-small font-medium">{row.doneText}</span>
        </button>
      </li>
    );
  if (next)
    return (
      <li>
        <button type="button" onClick={onOpen} className={`${base} min-h-[72px] bg-primary-soft`}>
          <span className="flex size-10 shrink-0 items-center justify-center rounded-full bg-primary text-on-primary">
            <Icon size={20} aria-hidden />
          </span>
          <span className="min-w-0 flex-1">
            <span className="block t-body font-semibold">{row.todoText}</span>
            <span className="block t-small text-muted">{row.hint}</span>
          </span>
          <ChevronRight size={20} aria-hidden className="shrink-0 text-primary" />
        </button>
      </li>
    );
  return (
    <li>
      <button type="button" onClick={onOpen} className={`${base} min-h-14`}>
        <span className="flex size-10 shrink-0 items-center justify-center rounded-full border border-border-strong text-muted t-small font-semibold">
          {row.n}
        </span>
        <span className="t-small font-medium">{row.todoText}</span>
      </button>
    </li>
  );
}

/**
 * «Tus primeros pasos»: el avance N/5 del onboarding, arriba del Panel. Nunca rompe el Panel: si no puede leer el
 * avance, se oculta. Con el plan firmado desaparece, salvo la visita en que se firmó, que dice «¡Todo listo!».
 */
export function FirstStepsCard() {
  const { app } = useStore();
  const { go } = useRouter();
  const [celebrate] = useState(isCelebrating);
  const [view, setView] = useState<OnboardingView | "loading" | "failed">("loading");
  const [collapsed, setCollapsed] = useState(isCardCollapsed);
  const wanted = app?.onboarding != null && (!app.onboarding.completed || celebrate);
  // El avance de `/state` cambia (p. ej. al desconectar belo en Configuración): la tarjeta lo relee en el acto.
  const progressKey = `${app?.onboarding?.steps_done}:${app?.onboarding?.next_step}`;

  useEffect(() => () => clearCelebrate(), []); // la visita siguiente ya no la muestra

  useEffect(() => {
    if (!wanted) return;
    let live = true;
    api
      .getOnboarding()
      .then((v) => live && setView(v))
      .catch(() => live && setView("failed"));
    return () => {
      live = false;
    };
  }, [wanted, progressKey]);

  if (!wanted || view === "failed") return null;
  if (view === "loading") return <Skeleton className="mb-4 h-[72px]" />;

  const rows = cardRows(view);
  const done = cardCount(rows);
  const next = nextRow(rows);
  const finished = done === rows.length;
  const open = (row: CardRow) => go(row.note === "later" ? "/configuracion" : `/bienvenida/${row.slug}`);
  const toggle = () => {
    setCollapsed(!collapsed);
    setCardCollapsed(!collapsed);
  };

  return (
    <section aria-label="Tus primeros pasos" className="mb-4 overflow-hidden rounded-lg border border-border bg-surface shadow-card anim-rise">
      <div className="flex min-h-[72px] items-center gap-3 px-4 py-3">
        <ProgressRing done={done} total={rows.length} label={`${done} de ${rows.length} pasos hechos`} />
        <div className="min-w-0 flex-1">
          <h2 className="t-h3">{finished ? "¡Todo listo!" : "Tus primeros pasos"}</h2>
          <p className="t-small text-muted">{finished ? "Elo ya trabaja con tu plan." : "Deja listo tu plan con Elo"}</p>
        </div>
        <button
          type="button"
          aria-expanded={!collapsed}
          aria-label={collapsed ? "Mostrar los pasos" : "Ocultar los pasos"}
          onClick={toggle}
          className="inline-flex size-11 shrink-0 items-center justify-center rounded-md border border-border-strong bg-surface hover:bg-surface-2"
        >
          <ChevronDown size={20} aria-hidden className={`transition-transform duration-[var(--dur)] ${collapsed ? "-rotate-90" : ""}`} />
        </button>
      </div>
      <div className="fold" data-closed={collapsed}>
        <div {...(collapsed ? ({ inert: "" } as object) : {})}>
          <ul className="divide-y divide-border border-t border-border">
            {rows.map((row) => (
              <Row key={row.n} row={row} next={next?.n === row.n} onOpen={() => open(row)} />
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}
