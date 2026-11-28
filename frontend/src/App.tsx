import { AuthGate } from "./auth/AuthContext";
import { ErrorState, SessionLost, Skeleton } from "./components/feedback";
import { DemoActionsProvider, Screen, Shell } from "./components/Shell";
import { ToastProvider } from "./components/Toast";
import { RouterProvider, useRouter } from "./router";
import { ActivityScreen } from "./screens/ActivityScreen";
import { PanelScreen } from "./screens/PanelScreen";
import { PlanScreen } from "./screens/PlanScreen";
import { SummaryScreen } from "./screens/SummaryScreen";
import { TellPlanScreen } from "./screens/TellPlanScreen";
import { AppStoreProvider, useStore } from "./store/AppStore";

function Booting() {
  return (
    <Screen>
      <div className="space-y-3" aria-busy="true" aria-label="Cargando">
        <Skeleton className="h-8 w-40" />
        <Skeleton className="h-28" />
        {[0, 1, 2, 3].map((n) => (
          <Skeleton key={n} className="h-[72px]" />
        ))}
      </div>
    </Screen>
  );
}

function Routes() {
  const { phase, reload, sessionLost, restart } = useStore();
  const { path } = useRouter();
  if (sessionLost)
    return (
      <Screen>
        <SessionLost onRestart={() => void restart()} />
      </Screen>
    );
  if (phase === "booting") return <Booting />;
  if (phase === "error")
    return (
      <Screen>
        <ErrorState title="No pude cargar tu panel." safe="No se movió nada de tu dinero." onRetry={() => void reload()} />
      </Screen>
    );
  switch (path) {
    case "/panel":
      return <PanelScreen key={path} />;
    case "/plan":
      return <PlanScreen key={path} />;
    case "/plan/cuentame":
      return <TellPlanScreen key={path} />;
    case "/actividad":
      return <ActivityScreen key={path} />;
    case "/resumen":
      return <SummaryScreen key={path} />;
    default:
      return null;
  }
}

export default function App() {
  return (
    <ToastProvider>
      <RouterProvider>
        <AuthGate>
          <AppStoreProvider>
            <DemoActionsProvider>
              <Shell>
                <Routes />
              </Shell>
            </DemoActionsProvider>
          </AppStoreProvider>
        </AuthGate>
      </RouterProvider>
    </ToastProvider>
  );
}
