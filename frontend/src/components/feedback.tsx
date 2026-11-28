import { CircleAlert, TrendingUpDown, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "./Button";

export function Skeleton({ className = "" }: { className?: string }) {
  return <div aria-hidden className={`skeleton ${className}`} />;
}

export function EmptyState({
  icon: Icon,
  title,
  text,
  action,
}: {
  icon: LucideIcon;
  title: string;
  text: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center gap-3 rounded-lg border border-border bg-surface p-8 text-center anim-fade">
      <Icon size={32} className="text-muted" aria-hidden />
      <h2 className="t-h3">{title}</h2>
      <p className="t-small text-muted">{text}</p>
      {action}
    </div>
  );
}

/** Error en humano + qué NO pasó con el dinero. Nunca mensajes técnicos. */
export function ErrorState({ title, safe, onRetry }: { title: string; safe: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-start gap-3 rounded-lg border border-bloq-bd bg-surface p-5">
      <CircleAlert size={24} className="text-bloq" aria-hidden />
      <div>
        <h2 className="t-h3">{title}</h2>
        <p className="t-small text-muted">{safe}</p>
      </div>
      {onRetry && <Button onClick={onRetry}>Reintentar</Button>}
    </div>
  );
}

/** La sesión de la demo ya no existe. No se siembra otro espacio en silencio: lo decide quien la usa. */
export function SessionLost({ onRestart }: { onRestart: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-start gap-3 rounded-lg border border-bloq-bd bg-surface p-5">
      <CircleAlert size={24} className="text-bloq" aria-hidden />
      <div>
        <h2 className="t-h3">Se perdió la conexión con tu sesión.</h2>
        <p className="t-small text-muted">
          Tu espacio de prueba ya no está disponible, así que lo que hiciste en él no se puede recuperar. No se movió
          nada de tu dinero. Empieza de nuevo para abrir una demo limpia.
        </p>
      </div>
      <Button variant="primary" onClick={onRestart}>
        Empezar de nuevo
      </Button>
    </div>
  );
}

export function YieldNote({ className = "" }: { className?: string }) {
  return (
    <p className={`flex items-start gap-1.5 t-caption text-muted ${className}`}>
      <TrendingUpDown size={14} className="mt-px shrink-0" aria-hidden />
      <span>Rendimiento variable: puede subir o bajar. No está garantizado.</span>
    </p>
  );
}

type Tone = "visto" | "bloq" | "neutral";
const TONE: Record<Tone, string> = {
  visto: "border-visto-bd bg-visto-bg text-visto",
  bloq: "border-bloq-bd bg-bloq-bg text-bloq",
  neutral: "border-border bg-surface-2 text-muted",
};

/** Franja de aviso en línea (no bloqueante). El color nunca va solo: lleva icono y texto. */
export function Notice({
  tone = "visto",
  icon: Icon,
  children,
  action,
  role,
}: {
  tone?: Tone;
  icon: LucideIcon;
  children: ReactNode;
  action?: ReactNode;
  role?: "status" | "alert";
}) {
  return (
    <div role={role} className={`flex items-start gap-2 rounded-md border p-3 t-small ${TONE[tone]}`}>
      <Icon size={18} className="mt-0.5 shrink-0" aria-hidden />
      <div className="min-w-0 flex-1 text-text">{children}</div>
      {action}
    </div>
  );
}

export function SectionTitle({ children }: { children: ReactNode }) {
  return <h2 className="t-h2 mb-3 mt-6 first:mt-0">{children}</h2>;
}
