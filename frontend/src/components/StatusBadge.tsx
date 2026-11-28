import { CircleCheck, Hand, Hourglass, Lightbulb, Loader, ShieldAlert, TimerOff, Zap, type LucideIcon } from "lucide-react";

export type BadgeStatus = "auto" | "visto" | "bloqueado" | "hecho" | "caducado" | "no-enviado" | "en-proceso" | "propuesta" | "pendiente" | "en-revision";

const STYLE: Record<BadgeStatus, { label: string; icon: LucideIcon; cls: string }> = {
  auto: { label: "Automático", icon: Zap, cls: "text-auto bg-auto-bg border-auto-bd" },
  visto: { label: "Necesita tu OK", icon: Hand, cls: "text-visto bg-visto-bg border-visto-bd" },
  bloqueado: { label: "Bloqueado", icon: ShieldAlert, cls: "text-bloq bg-bloq-bg border-bloq-bd" },
  hecho: { label: "Hecho", icon: CircleCheck, cls: "text-hecho bg-hecho-bg border-hecho-bd" },
  caducado: { label: "Caducó", icon: TimerOff, cls: "text-caduc bg-caduc-bg border-caduc-bd" },
  "no-enviado": { label: "No enviado", icon: TimerOff, cls: "text-caduc bg-caduc-bg border-caduc-bd" },
  propuesta: { label: "Propuesta", icon: Lightbulb, cls: "text-muted bg-surface-2 border-border-strong" },
  pendiente: { label: "Pendiente", icon: Loader, cls: "text-muted bg-surface-2 border-border" },
  "en-revision": { label: "En revisión", icon: Hourglass, cls: "text-visto bg-visto-bg border-visto-bd" },
  "en-proceso": { label: "En camino", icon: Loader, cls: "text-muted bg-surface-2 border-border" },
};

/** Icono + etiqueta + color: el estado nunca depende solo del color (design-system §2.2). */
export function StatusBadge({ status }: { status: BadgeStatus }) {
  const s = STYLE[status];
  const Icon = s.icon;
  return (
    <span
      className={`inline-flex h-6 items-center gap-1 rounded-full border px-2 t-caption font-semibold whitespace-nowrap ${s.cls}`}
    >
      <Icon size={14} aria-hidden className={status === "en-proceso" ? "anim-spin" : ""} />
      {s.label}
    </span>
  );
}
