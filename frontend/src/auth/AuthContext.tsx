import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "../api";
import { setAuthBridge } from "../api/http";
import type { SessionKind } from "../api/types";
import { LoginScreen } from "../screens/LoginScreen";
import {
  appleEnabled,
  authEnabled,
  AuthFlowError,
  currentEmail,
  firebaseSignOut,
  idToken,
  restoredUser,
  sendReset,
  signInWithApple,
  signInWithEmail,
  signInWithGoogle,
  signUpWithEmail,
} from "./firebase";

type Status = "checking" | "out" | "in";

export type Auth = {
  kind: SessionKind | null;
  email: string | null;
  appleEnabled: boolean;
  /** Entra a la demo de Lucía: un espacio de ejemplo nuevo para este visitante, sin cuenta. */
  enterDemo: () => Promise<void>;
  signInGoogle: () => Promise<void>;
  signInApple: () => Promise<void>;
  signIn: (email: string, password: string) => Promise<void>;
  /** Cuenta nueva: empieza con un espacio vacío, sin Lucía. */
  signUp: (email: string, password: string) => Promise<void>;
  resetPassword: (email: string) => Promise<void>;
  signOut: () => Promise<void>;
};

const Ctx = createContext<Auth | null>(null);
export const useAuth = () => {
  const a = useContext(Ctx);
  if (!a) throw new Error("useAuth fuera de AuthGate");
  return a;
};

/**
 * Puerta de entrada: sin sesión muestra la pantalla de acceso; con ella, la app. Sin config de Firebase (o con
 * fixtures) no hay puerta: la app abre la demo sola, como siempre.
 */
export function AuthGate({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status>(authEnabled ? "checking" : "in");
  const [kind, setKind] = useState<SessionKind | null>(() => api.sessionKind());
  const [email, setEmail] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const alive = useRef(true);

  const enter = useCallback((k: SessionKind) => {
    setKind(k);
    setEmail(k === "owner" ? currentEmail() : null);
    setNotice(null);
    setStatus("in");
  }, []);

  /** Canjea la cuenta de Firebase vigente por la sesión del backend. */
  const exchange = useCallback(async () => {
    const token = await idToken();
    if (!token) throw new AuthFlowError("No pude confirmar tu cuenta. Vuelve a intentar.");
    try {
      await api.loginWithFirebase(token);
    } catch {
      await firebaseSignOut().catch(() => {});
      throw new AuthFlowError("No pude abrir tu espacio. No se movió nada de tu dinero. Intenta de nuevo en un momento.");
    }
    enter("owner");
  }, [enter]);

  useEffect(() => {
    alive.current = true;
    if (!authEnabled) return;
    setAuthBridge(idToken, () => {
      if (!alive.current) return;
      setNotice("Tu sesión caducó. Entra de nuevo.");
      setStatus("out");
    });
    void (async () => {
      const k = api.sessionKind();
      if (k) return enter(k);
      try {
        if (await restoredUser()) await exchange();
        else setStatus("out");
      } catch (e) {
        if (!alive.current) return;
        setNotice(e instanceof AuthFlowError ? e.message : null);
        setStatus("out");
      }
    })();
    return () => {
      alive.current = false;
    };
  }, [enter, exchange]);

  const value = useMemo<Auth>(
    () => ({
      kind,
      email,
      appleEnabled,
      async enterDemo() {
        await firebaseSignOut().catch(() => {});
        await api.enterDemo();
        enter("demo");
      },
      async signInGoogle() {
        if (await signInWithGoogle()) await exchange();
      },
      async signInApple() {
        if (await signInWithApple()) await exchange();
      },
      async signIn(mail, password) {
        if (await signInWithEmail(mail, password)) await exchange();
      },
      async signUp(mail, password) {
        if (await signUpWithEmail(mail, password)) await exchange();
      },
      async resetPassword(mail) {
        await sendReset(mail);
      },
      async signOut() {
        await Promise.all([firebaseSignOut().catch(() => {}), api.logout()]);
        setKind(null);
        setEmail(null);
        setNotice(null);
        setStatus("out");
        location.hash = "";
      },
    }),
    [kind, email, enter, exchange],
  );

  if (status === "checking") return <div aria-busy="true" aria-label="Cargando" className="h-dvh bg-bg" />;
  if (status === "out")
    return (
      <Ctx.Provider value={value}>
        <LoginScreen notice={notice} />
      </Ctx.Provider>
    );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
