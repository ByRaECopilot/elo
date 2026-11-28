import { Apple, FlaskConical, Info } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useAuth } from "../auth/AuthContext";
import { AuthFlowError } from "../auth/firebase";
import { Button } from "../components/Button";
import { Notice } from "../components/feedback";

type Mode = "signin" | "signup" | "reset";

const input =
  "min-h-12 w-full rounded-md border border-border-strong bg-surface px-3 t-body placeholder:text-faint";

const TITLE: Record<Mode, string> = {
  signin: "Entra a tu cuenta",
  signup: "Crea tu cuenta",
  reset: "Recupera tu contraseña",
};
const SUBMIT: Record<Mode, [string, string]> = {
  signin: ["Entrar", "Entrando…"],
  signup: ["Crear cuenta", "Creando tu cuenta…"],
  reset: ["Enviar enlace", "Enviando…"],
};

function GoogleMark() {
  return (
    <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden>
      <path fill="#EA4335" d="M24 9.5c3.5 0 6.6 1.2 9.1 3.6l6.8-6.8C35.8 2.4 30.3 0 24 0 14.6 0 6.5 5.4 2.6 13.2l7.9 6.1C12.4 13.6 17.7 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.5 24.5c0-1.6-.1-3.1-.4-4.5H24v9h12.7c-.6 3-2.3 5.5-4.8 7.2l7.7 6c4.5-4.2 6.9-10.3 6.9-17.7z" />
      <path fill="#FBBC05" d="M10.5 28.7a14.5 14.5 0 0 1 0-9.4l-7.9-6.1a24 24 0 0 0 0 21.6l7.9-6.1z" />
      <path fill="#34A853" d="M24 48c6.5 0 11.9-2.1 15.9-5.8l-7.7-6c-2.1 1.4-4.9 2.3-8.2 2.3-6.3 0-11.6-4.1-13.5-9.8l-7.9 6.1C6.5 42.6 14.6 48 24 48z" />
    </svg>
  );
}

/** Pantalla de entrada: Google, correo y contraseña, o la demo de Lucía sin cuenta. */
export function LoginScreen({ notice }: { notice: string | null }) {
  const auth = useAuth();
  const [mode, setMode] = useState<Mode>("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState<"form" | "google" | "apple" | "demo" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState(false);

  async function attempt(kind: NonNullable<typeof busy>, fn: () => Promise<void>) {
    if (busy) return;
    setBusy(kind);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof AuthFlowError ? e.message : "No pude entrar ahora. No se movió nada de tu dinero.");
    } finally {
      setBusy(null);
    }
  }

  function change(next: Mode) {
    setMode(next);
    setError(null);
    setSent(false);
    setPassword("");
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!email.trim()) return setError("Escribe tu correo.");
    if (mode === "reset")
      return void attempt("form", async () => {
        await auth.resetPassword(email);
        setSent(true);
      });
    if (!password) return setError("Escribe tu contraseña.");
    void attempt("form", () => (mode === "signup" ? auth.signUp(email, password) : auth.signIn(email, password)));
  }

  const [submitLabel, submitBusy] = SUBMIT[mode];
  const providers = (
    <div className="flex flex-col gap-2">
      <Button
        full
        icon={<GoogleMark />}
        loading={busy === "google"}
        loadingText="Abriendo Google…"
        disabled={busy !== null}
        onClick={() => void attempt("google", auth.signInGoogle)}
      >
        Continuar con Google
      </Button>
      {auth.appleEnabled && (
        <Button
          full
          icon={<Apple size={18} aria-hidden />}
          loading={busy === "apple"}
          loadingText="Abriendo Apple…"
          disabled={busy !== null}
          onClick={() => void attempt("apple", auth.signInApple)}
        >
          Continuar con Apple
        </Button>
      )}
    </div>
  );

  return (
    <main className="flex min-h-dvh w-full items-start justify-center overflow-y-auto bg-bg px-4 py-8 md:items-center md:px-8">
      <div className="w-full max-w-[440px] anim-rise">
        <header className="mb-6">
          <div className="t-h1">Elo</div>
          <p className="t-body text-muted">El agente que administra tu belo</p>
        </header>

        <section aria-label={TITLE[mode]} className="rounded-lg border border-border bg-surface p-5 shadow-card">
          <h1 className="t-h2 mb-4">{TITLE[mode]}</h1>

          {notice && (
            <div className="mb-4">
              <Notice icon={Info} tone="neutral" role="status">
                {notice}
              </Notice>
            </div>
          )}

          {mode !== "reset" && (
            <>
              {providers}
              <div className="my-4 flex items-center gap-3 t-caption text-muted" aria-hidden>
                <span className="h-px flex-1 bg-border" />o con tu correo
                <span className="h-px flex-1 bg-border" />
              </div>
            </>
          )}

          <form className="space-y-3" onSubmit={submit} noValidate>
            <div>
              <label htmlFor="login-email" className="mb-1 block t-small font-semibold">
                Correo
              </label>
              <input
                id="login-email"
                className={input}
                type="email"
                autoComplete="email"
                inputMode="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            {mode !== "reset" && (
              <div>
                <label htmlFor="login-password" className="mb-1 block t-small font-semibold">
                  Contraseña
                </label>
                <input
                  id="login-password"
                  className={input}
                  type="password"
                  autoComplete={mode === "signup" ? "new-password" : "current-password"}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>
            )}
            {error && (
              <p role="alert" className="t-small font-medium text-bloq">
                {error}
              </p>
            )}
            {sent && (
              <Notice icon={Info} tone="neutral" role="status">
                Si hay una cuenta con ese correo, te enviamos un enlace para elegir una contraseña nueva.
              </Notice>
            )}
            <Button type="submit" variant="primary" full loading={busy === "form"} loadingText={submitBusy} disabled={busy !== null}>
              {submitLabel}
            </Button>
          </form>

          <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
            {mode === "signin" ? (
              <>
                <Button variant="ghost" compact onClick={() => change("reset")}>
                  Olvidé mi contraseña
                </Button>
                <Button variant="ghost" compact onClick={() => change("signup")}>
                  Crear cuenta
                </Button>
              </>
            ) : (
              <Button variant="ghost" compact onClick={() => change("signin")}>
                {mode === "signup" ? "Ya tengo cuenta" : "Regresar a Entrar"}
              </Button>
            )}
          </div>
        </section>

        <section aria-label="Probar sin cuenta" className="mt-4 rounded-lg border border-border bg-surface-2 p-4">
          <Button
            full
            icon={<FlaskConical size={18} aria-hidden />}
            loading={busy === "demo"}
            loadingText="Preparando la demo…"
            disabled={busy !== null}
            onClick={() => void attempt("demo", auth.enterDemo)}
          >
            Entrar a la demo de Lucía
          </Button>
          <p className="mt-2 t-caption text-muted">Probar sin cuenta: un espacio de ejemplo solo para ti, con datos simulados.</p>
        </section>
      </div>
    </main>
  );
}
