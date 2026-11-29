import { useEffect, useRef, useState } from "react";
import { AuthGate, useAuth } from "./auth/AuthContext";
import { ErrorState, SessionLost, Skeleton } from "./components/feedback";
import { DemoActionsProvider, Screen, Shell } from "./components/Shell";
import { ToastProvider } from "./components/Toast";
import { RouterProvider, useRouter } from "./router";
import { ActivityScreen } from "./screens/ActivityScreen";
import { parseReturnFlag } from "./lib/beloWrite";
import { isPrivacyHash } from "./lib/landing";
import { PrivacyScreen } from "./screens/PrivacyScreen";
import { showsSettingsTab, showsSimulationTab } from "./lib/simulation";
import { clearImportIntent, hasExited, hasImportIntent } from "./lib/onboardingSession";
import { OnboardingScreen } from "./screens/onboarding/OnboardingScreen";
import { PanelScreen } from "./screens/PanelScreen";
import { PlanScreen } from "./screens/PlanScreen";
import { SettingsScreen } from "./screens/SettingsScreen";
import { SimulationScreen } from "./screens/SimulationScreen";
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
  const { phase, reload, sessionLost, restart, app } = useStore();
  const { path, go } = useRouter();
  const { kind } = useAuth();

  // Una cuenta que aún no firmó su plan entra directo al asistente, donde quedó. Se decide una vez al abrir la app: quien
  // sale con la X (o prefiere «Cuéntame tu plan») no vuelve a ser llevado de regreso en esta sesión.
  const decided = useRef(false);
  useEffect(() => {
    if (phase !== "ready" || !app || decided.current) return;
    decided.current = true;
    if (app.onboarding && !app.onboarding.completed && !hasExited() && (path === "/panel" || path === "/plan")) go("/bienvenida");
  }, [phase, app, path, go]);

  // Simulación es solo de la demo y Configuración solo de cuentas reales: por URL, quien no corresponde vuelve al Panel.
  const simulationAllowed = showsSimulationTab(kind);
  const settingsAllowed = showsSettingsTab(kind);
  useEffect(() => {
    if (phase !== "ready" || !app) return;
    if ((path === "/simulacion" && !simulationAllowed) || (path === "/configuracion" && !settingsAllowed)) go("/panel");
  }, [phase, app, path, simulationAllowed, settingsAllowed, go]);

  // Al volver de belo (`?belo=…`) el resultado se muestra donde se conecta: en el asistente si está a medias, si no en Configuración.
  // Quien pidió «Importar de belo» en el asistente vuelve al asistente (que abre la importación), no a Configuración.
  useEffect(() => {
    if (phase !== "ready") return;
    const url = new URL(location.href);
    const flag = parseReturnFlag(url.searchParams.get("belo"));
    if (flag === null) return;
    if (hasImportIntent() && flag === "ok") {
      url.searchParams.delete("belo");
      window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
      go("/bienvenida/contactos");
      return;
    }
    clearImportIntent();
    // Con el asistente a medias, se vuelve a él: conectado sigue al paso siguiente; si no, al paso de belo para reintentar u omitir.
    if (app?.onboarding && !app.onboarding.completed) {
      if (flag === "ok") {
        url.searchParams.delete("belo");
        window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
        go("/bienvenida");
      } else go("/bienvenida/conecta-belo");
      return;
    }
    if (settingsAllowed) go("/configuracion");
  }, [phase, app?.onboarding, settingsAllowed, go]);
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
    case "/simulacion":
      return simulationAllowed ? <SimulationScreen key={path} /> : null;
    case "/configuracion":
      return settingsAllowed ? <SettingsScreen key={path} /> : null;
    default:
      return path.startsWith("/bienvenida") ? <OnboardingScreen /> : null;
  }
}

export default function App() {
  // La política de privacidad se resuelve antes que la puerta de acceso y la landing: se lee sin sesión.
  const [privacy, setPrivacy] = useState(() => isPrivacyHash(location.hash));
  useEffect(() => {
    const sync = () => setPrivacy(isPrivacyHash(location.hash));
    window.addEventListener("hashchange", sync);
    window.addEventListener("popstate", sync);
    return () => {
      window.removeEventListener("hashchange", sync);
      window.removeEventListener("popstate", sync);
    };
  }, []);
  if (privacy) return <PrivacyScreen />;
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
