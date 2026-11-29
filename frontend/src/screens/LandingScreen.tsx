import { CalendarClock, MessageCircle, Target, FlaskConical, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { Button } from "../components/Button";
import { EloAvatar } from "../components/EloAvatar";
import { useAuth } from "../auth/AuthContext";

const POINTS: { icon: LucideIcon; title: string; text: string }[] = [
  { icon: Target, title: "Arma tu plan del mes", text: "Con la meta de ingresos que tú fijes." },
  { icon: CalendarClock, title: "Procesa tus pagos", text: "En las fechas que indiques, cuando hay fondos." },
  { icon: MessageCircle, title: "Te pide confirmación", text: "Por Telegram, desde el monto que elijas." },
];

/** Portada de la raíz: marca, qué hace Elo y dos salidas, Entrar o probar la demo de Lucía. */
export function LandingScreen({ onEnter }: { onEnter: () => void }) {
  const auth = useAuth();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function demo() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await auth.enterDemo(); // el AuthGate cierra la landing al entrar
    } catch {
      setError("No pude preparar la demo. Intenta de nuevo en un momento.");
      setBusy(false);
    }
  }

  return (
    <main className="flex min-h-dvh w-full justify-center overflow-y-auto bg-bg px-4 py-8 md:items-center md:px-8">
      <div className="grid w-full max-w-[920px] items-center gap-6 md:grid-cols-2 md:gap-12">
        <section aria-label="Elo" className="anim-rise flex flex-col items-center justify-end rounded-lg bg-primary-soft pt-6 md:min-h-[420px]">
          <EloAvatar variant="figure" priority />
        </section>

        <div className="anim-rise flex flex-col gap-6" style={{ animationDelay: "120ms" }}>
          <header>
            <div className="mb-3 flex items-center gap-3">
              <img src="/icon.svg" alt="" width={44} height={44} className="size-11 rounded-md" />
              <h1 className="t-h1">Elo</h1>
            </div>
            <p className="t-h2">El agente que administra tu belo</p>
          </header>

          <ul className="space-y-3" aria-label="Qué hace Elo">
            {POINTS.map(({ icon: Icon, title, text }, i) => (
              <li
                key={title}
                className="anim-rise flex items-start gap-3 rounded-lg border border-border bg-surface p-3 shadow-card"
                style={{ animationDelay: `${240 + i * 90}ms` }}
              >
                <span aria-hidden className="inline-flex size-9 shrink-0 items-center justify-center rounded-md bg-primary-soft text-primary">
                  <Icon size={18} />
                </span>
                <div>
                  <div className="t-body font-semibold">{title}</div>
                  <div className="t-small text-muted">{text}</div>
                </div>
              </li>
            ))}
          </ul>

          <div className="flex flex-col gap-2">
            <Button variant="primary" full onClick={onEnter} disabled={busy}>
              Entrar
            </Button>
            <p className="t-small mb-2 text-center text-muted">
              Inicia sesión y conecta tu belo: Elo trabaja con tu cuenta real y todas sus funciones.{" "}
              <span className="font-semibold text-bloq">Aquí tienes un asistente que te guía en el proceso.</span>
            </p>
            <Button full icon={<FlaskConical size={18} aria-hidden />} loading={busy} loadingText="Preparando la demo…" onClick={() => void demo()}>
              Probar la demo
            </Button>
            <p className="t-small text-center text-muted">Con datos simulados, sin conectar nada.</p>
            {error && (
              <p role="alert" className="t-small font-medium text-bloq">
                {error}
              </p>
            )}
          </div>

          <p className="t-small font-semibold text-primary">Elo propone. Tú decides.</p>
          <a href="#/privacidad" className="-mt-3 inline-flex min-h-11 items-center self-start t-caption text-muted underline">
            Privacidad y términos
          </a>
        </div>
      </div>
    </main>
  );
}
