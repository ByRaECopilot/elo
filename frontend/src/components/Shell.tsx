import { Activity, ChartPie, FlaskConical, LayoutDashboard, LayoutList, LogOut, Settings, type LucideIcon } from "lucide-react";
import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import { useAuth } from "../auth/AuthContext";
import { showsSettingsTab, showsSimulationTab } from "../lib/simulation";
import { useRouter, type Path } from "../router";
import { useStore } from "../store/AppStore";
import { Button } from "./Button";
import { InstallInvite } from "./InstallInvite";
import { ConfirmDialog } from "./Sheet";

/* ---------- acciones de demo (un solo diálogo "¿Reiniciar la demo?") ---------- */

const DemoCtx = createContext<{ requestRestart: () => void }>({ requestRestart: () => {} });
export const useDemoActions = () => useContext(DemoCtx);

export function DemoActionsProvider({ children }: { children: ReactNode }) {
  const { restart } = useStore();
  const { go } = useRouter();
  const [confirm, setConfirm] = useState(false);
  const requestRestart = useCallback(() => setConfirm(true), []);

  return (
    <DemoCtx.Provider value={{ requestRestart }}>
      {children}
      <ConfirmDialog
        open={confirm}
        title="¿Reiniciar la demo?"
        text="Se borra lo simulado y vuelve a empezar."
        safeLabel="Cancelar"
        confirmLabel="Reiniciar"
        onSafe={() => setConfirm(false)}
        onConfirm={async () => {
          setConfirm(false);
          go("/panel");
          await restart();
        }}
      />
    </DemoCtx.Provider>
  );
}

/* ---------- banner de modo demo ---------- */

export function DemoBanner() {
  const { app } = useStore();
  const { kind, email, signOut } = useAuth();
  const [leaving, setLeaving] = useState(false);
  const real = app?.data_source === "belo_real";
  if (app && !app.simulated && !real) return null;
  const account = kind === "owner";
  return (
    <div className="sticky top-0 z-50 flex h-[52px] shrink-0 items-center gap-2 bg-inverse-bg px-4 text-inverse-fg">
      <span aria-hidden className="size-2 shrink-0 rounded-full bg-visto-bd" />
      <span className="min-w-0 flex-1 truncate t-small">
        <span className="md:hidden font-semibold">Elo · </span>
        {account ? (real ? "Tu cuenta · belo conectado" : "Tu cuenta") : "Modo demo · datos simulados"}
        {account && email && <span className="hidden sm:inline"> · {email}</span>}
      </span>
      {kind && (
        <Button
          compact
          variant="ghost"
          className="!text-inverse-fg hover:!bg-white/10"
          icon={<LogOut size={16} aria-hidden />}
          loading={leaving}
          loadingText="Saliendo…"
          onClick={() => {
            setLeaving(true);
            void signOut();
          }}
        >
          {account ? "Cerrar sesión" : "Salir"}
        </Button>
      )}
    </div>
  );
}

/* ---------- navegación (G3) ---------- */

const TABS: { path: Path; label: string; icon: LucideIcon }[] = [
  { path: "/panel", label: "Panel", icon: LayoutDashboard },
  { path: "/plan", label: "Plan", icon: LayoutList },
  { path: "/actividad", label: "Actividad", icon: Activity },
  { path: "/resumen", label: "Tu mes", icon: ChartPie },
  { path: "/simulacion", label: "Simulación", icon: FlaskConical },
  { path: "/configuracion", label: "Configuración", icon: Settings },
];

function useTabs() {
  const { path, go } = useRouter();
  const { app, hasRun, revealing } = useStore();
  const { kind } = useAuth();
  const pending = app?.pending_approvals ?? 0;
  const sim = showsSimulationTab(kind);
  const settings = showsSettingsTab(kind);
  return TABS.filter((t) => (t.path !== "/simulacion" || sim) && (t.path !== "/configuracion" || settings)).map((t) => {
    const active = path === t.path || (t.path === "/plan" && path === "/plan/cuentame");
    const badge = t.path === "/actividad" && pending > 0 ? pending : 0;
    const dot = t.path === "/resumen" && hasRun && !revealing && !active;
    return { ...t, active, badge, dot, go: () => go(t.path) };
  });
}

function TabBadge({ badge, dot }: { badge: number; dot: boolean }) {
  if (badge)
    return (
      <span
        aria-label={`${badge} OK pendiente${badge > 1 ? "s" : ""}`}
        className="absolute -right-6 -top-1.5 flex size-[18px] items-center justify-center rounded-full bg-visto-bd text-[11px] font-bold text-visto"
      >
        {badge}
      </span>
    );
  if (dot) return <span aria-label="Tu mes tiene novedades" className="absolute -right-1.5 -top-1 size-2 rounded-full bg-primary" />;
  return null;
}

export function TabBar() {
  const tabs = useTabs();
  return (
    <nav aria-label="Secciones" className="safe-bottom z-40 shrink-0 border-t border-border bg-surface md:hidden">
      <ul className="flex h-16">
        {tabs.map((t) => (
          <li key={t.path} className="flex-1">
            <button
              type="button"
              onClick={t.go}
              aria-current={t.active ? "page" : undefined}
              className={`flex h-full w-full flex-col items-center justify-center gap-0.5 t-caption transition-colors ${
                t.active ? "text-primary" : "text-muted"
              }`}
            >
              <span className="relative">
                <t.icon size={22} aria-hidden strokeWidth={t.active ? 2.4 : 2} />
                <TabBadge badge={t.badge} dot={t.dot} />
              </span>
              {t.label}
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}

/** En ≥ 768 la navegación pasa a una barra lateral: la app ocupa toda la pantalla como un dashboard. */
export function SideNav() {
  const tabs = useTabs();
  return (
    <aside className="hidden w-60 shrink-0 flex-col border-r border-border bg-surface px-3 py-6 md:flex">
      <div className="mb-8 px-3">
        <div className="t-h1">Elo</div>
        <p className="t-small text-muted">El agente que administra tu belo</p>
      </div>
      <nav aria-label="Secciones">
        <ul className="flex flex-col gap-1">
          {tabs.map((t) => (
            <li key={t.path}>
              <button
                type="button"
                onClick={t.go}
                aria-current={t.active ? "page" : undefined}
                className={`flex min-h-11 w-full items-center gap-3 rounded-md px-3 t-small font-semibold transition-colors ${
                  t.active ? "bg-primary-soft text-primary" : "text-muted hover:bg-surface-2 hover:text-text"
                }`}
              >
                <span className="relative">
                  <t.icon size={20} aria-hidden />
                  <TabBadge badge={0} dot={t.dot} />
                </span>
                {t.label}
                {t.badge > 0 && (
                  <span
                    aria-label={`${t.badge} OK pendiente${t.badge > 1 ? "s" : ""}`}
                    className="ml-auto flex size-[20px] items-center justify-center rounded-full bg-visto-bd text-[11px] font-bold text-visto"
                  >
                    {t.badge}
                  </span>
                )}
              </button>
            </li>
          ))}
        </ul>
      </nav>
    </aside>
  );
}

/* ---------- marco de la app ---------- */

export function Shell({ children }: { children: ReactNode }) {
  const { online } = useStore();
  const { path } = useRouter();
  const wizard = path.startsWith("/bienvenida"); // el asistente de Elo es de pantalla completa: sin barra lateral ni pestañas
  return (
    <div className="flex h-dvh w-full flex-col md:flex-row">
      {!wizard && <SideNav />}
      <div className="relative flex min-h-0 min-w-0 flex-1 flex-col bg-bg">
        <DemoBanner />
        {!online && (
          <div role="status" className="shrink-0 bg-visto-bg px-4 py-2 t-small text-visto">
            Sin conexión. Te muestro lo último que vi; no actuaré hasta que vuelva.
          </div>
        )}
        <main className="flex min-h-0 flex-1 flex-col">{children}</main>
        {!wizard && <InstallInvite />}
        {!wizard && <TabBar />}
      </div>
    </div>
  );
}

/**
 * Zona con scroll propio + pie fijo opcional (barra de acción: nunca tapa el contenido). El contenido se
 * centra en una columna legible; `wide` (el panel) usa todo el ancho disponible en escritorio.
 */
export function Screen({ children, footer, wide }: { children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  // El panel crece con la pantalla: 1240 px hasta 2xl (1536) y, de ahí, hasta 1680 px (a 1920 px deja ~120 px por lado).
  const width = wide ? "max-w-[1240px] 2xl:max-w-[1680px]" : "max-w-[760px]";
  return (
    <>
      <div data-scroll className="relative min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-6 pt-4 md:px-8 md:pt-6">
        <div className={`mx-auto w-full ${width}`}>{children}</div>
      </div>
      {footer && (
        <div className="safe-bottom shrink-0 border-t border-border bg-surface px-4 py-3 md:px-8">
          <div className={`mx-auto w-full ${width}`}>{footer}</div>
        </div>
      )}
    </>
  );
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: string; actions?: ReactNode }) {
  return (
    <header className="mb-4 flex items-start justify-between gap-3">
      <div className="min-w-0">
        <h1 className="t-h1">{title}</h1>
        {subtitle && <p className="t-body text-muted">{subtitle}</p>}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </header>
  );
}
