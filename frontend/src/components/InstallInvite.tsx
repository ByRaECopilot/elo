import { EllipsisVertical, Share, SquarePlus, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { detectPlatform, dismissInviteForever, isInviteDismissed, isStandalone, type InstallPlatform } from "../lib/install";
import { Button } from "./Button";

/** Evento no estándar de Chromium: no está en lib.dom. */
type BeforeInstallPromptEvent = Event & {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
};

/** Espera al evento nativo antes de caer a los pasos manuales del menú ⋮ (Android sin soporte). */
const ANDROID_FALLBACK_MS = 3000;
/** Que la invitación no compita con la primera carga ni con el arranque de la demo. */
const SHOW_DELAY_MS = 1200;

function Step({ n, children }: { n: number; children: ReactNode }) {
  return (
    <li className="flex items-start gap-3">
      <span aria-hidden className="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary-soft t-caption text-primary">
        {n}
      </span>
      <span className="t-small text-muted">{children}</span>
    </li>
  );
}

function Inline({ children }: { children: ReactNode }) {
  return <span className="inline-flex translate-y-[3px] items-center text-text">{children}</span>;
}

/**
 * Invitación a instalar la app (F-16). Tarjeta en el flujo, encima de la barra de pestañas: no tapa
 * el contenido, ni el Toast (z-60), ni el narrador. No aparece si ya está instalada o si el usuario
 * eligió "No volver a mostrar".
 */
export function InstallInvite() {
  const [platform] = useState<InstallPlatform>(() => detectPlatform(navigator.userAgent, navigator.maxTouchPoints ?? 0));
  const [visible, setVisible] = useState(false);
  const [native, setNative] = useState(false);
  const deferred = useRef<BeforeInstallPromptEvent | null>(null);
  const card = useRef<HTMLDivElement>(null);
  const shown = useRef(false);

  const hide = useCallback(() => setVisible(false), []);

  useEffect(() => {
    if (isStandalone() || isInviteDismissed()) return;
    const timers: number[] = [];
    const reveal = () => {
      if (shown.current) return;
      shown.current = true;
      setVisible(true);
    };

    const onPrompt = (e: Event) => {
      e.preventDefault();
      deferred.current = e as BeforeInstallPromptEvent;
      setNative(true);
      // Escritorio: solo si el navegador lo ofrece. En móvil, `reveal` es idempotente.
      timers.push(window.setTimeout(reveal, SHOW_DELAY_MS));
    };
    const onInstalled = () => {
      deferred.current = null;
      setVisible(false);
    };
    window.addEventListener("beforeinstallprompt", onPrompt);
    window.addEventListener("appinstalled", onInstalled);

    if (platform === "ios-safari" || platform === "ios-other") {
      timers.push(window.setTimeout(reveal, SHOW_DELAY_MS));
    } else if (platform === "android") {
      // Sin evento nativo tras la espera: pasos manuales del menú ⋮.
      timers.push(window.setTimeout(() => !deferred.current && reveal(), ANDROID_FALLBACK_MS));
    }

    return () => {
      timers.forEach((t) => window.clearTimeout(t));
      window.removeEventListener("beforeinstallprompt", onPrompt);
      window.removeEventListener("appinstalled", onInstalled);
    };
  }, [platform]);

  // Foco al aparecer (sin scroll) y Escape para cerrar, salvo que haya un diálogo modal abierto.
  useEffect(() => {
    if (!visible) return;
    card.current?.focus({ preventScroll: true });
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !document.querySelector("dialog[open]")) hide();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [visible, hide]);

  if (!visible) return null;

  const install = async () => {
    const ev = deferred.current;
    if (!ev) return;
    deferred.current = null;
    try {
      await ev.prompt();
      const { outcome } = await ev.userChoice;
      if (outcome === "accepted") dismissInviteForever();
    } catch {
      /* el navegador rechazó mostrar el diálogo: la tarjeta se cierra igual */
    }
    hide();
  };

  const never = () => {
    dismissInviteForever();
    hide();
  };

  let body: ReactNode;
  if (native) {
    body = <p className="t-small text-muted">Tenla a un toque en tu pantalla de inicio, como cualquier app.</p>;
  } else if (platform === "ios-safari") {
    body = (
      <ol className="space-y-2">
        <Step n={1}>
          Toca <Inline><Share size={16} aria-hidden /></Inline> <strong className="text-text">Compartir</strong>, en la barra de Safari.
        </Step>
        <Step n={2}>
          Elige <Inline><SquarePlus size={16} aria-hidden /></Inline> <strong className="text-text">Añadir a pantalla de inicio</strong>.
        </Step>
        <Step n={3}>
          Toca <strong className="text-text">Añadir</strong>. Listo.
        </Step>
      </ol>
    );
  } else if (platform === "ios-other") {
    body = (
      <p className="t-small text-muted">
        Desde este navegador no se puede instalar. Copia el enlace y ábrelo en <strong className="text-text">Safari</strong>; ahí te
        muestro los pasos.
      </p>
    );
  } else {
    body = (
      <ol className="space-y-2">
        <Step n={1}>
          Abre el menú <Inline><EllipsisVertical size={16} aria-hidden /></Inline> del navegador.
        </Step>
        <Step n={2}>
          Toca <strong className="text-text">Instalar app</strong> o <strong className="text-text">Añadir a pantalla de inicio</strong>.
        </Step>
      </ol>
    );
  }

  return (
    <div
      ref={card}
      role="dialog"
      aria-modal="false"
      aria-labelledby="install-invite-title"
      tabIndex={-1}
      data-testid="install-invite"
      className="anim-rise relative z-30 max-h-[55dvh] shrink-0 overflow-y-auto border-t border-border bg-surface px-4 py-3 shadow-sheet outline-none"
    >
      <div className="flex items-start justify-between gap-3">
        <h2 id="install-invite-title" className="t-h3">
          {platform === "ios-other" ? "Ábrela en Safari para instalarla" : "Instala la app"}
        </h2>
        <button
          type="button"
          aria-label="Cerrar invitación"
          onClick={hide}
          className="-mr-2 -mt-1.5 inline-flex size-10 shrink-0 items-center justify-center rounded-md text-muted hover:bg-surface-2"
        >
          <X size={18} aria-hidden />
        </button>
      </div>
      <div className="mt-1">{body}</div>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {native && (
          <Button variant="primary" compact onClick={() => void install()}>
            Instalar
          </Button>
        )}
        <Button compact onClick={hide}>
          Ahora no
        </Button>
        <Button variant="ghost" compact onClick={never}>
          No volver a mostrar
        </Button>
      </div>
    </div>
  );
}
