import { X } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Button, IconButton } from "../../components/Button";
import { Skeleton } from "../../components/feedback";
import { useDismissToast } from "../../components/Toast";
import {
  SLUGS,
  isSlug,
  neighbour,
  resumeText,
  slugOfNext,
  type StepSlug,
} from "../../lib/onboarding";
import { hasSeen, markExited, markSeen } from "../../lib/onboardingSession";
import { useRouter } from "../../router";
import { useStore } from "../../store/AppStore";
import { ContactsStep } from "./ContactsStep";
import { BUBBLE, LOAD_FAILED, TITLE } from "./copy";
import { EloStage } from "./EloStage";
import { FooterSlot } from "./Footer";
import { PaymentsStep } from "./PaymentsStep";
import { DoneStep, SignStep } from "./SignStep";
import { StepProgress } from "./StepProgress";
import { StepBelo, StepComoOpera, StepMeta, StepSaludo, type StepCtx } from "./Steps";
import { useOnboarding } from "./useOnboarding";

const WIZARD = "/bienvenida/";

/** La tarjeta de contenido de un paso: entra deslizando según el sentido, y el foco va a su título al llegar. */
function StepCard({ slug, dir, children }: { slug: StepSlug; dir: "fwd" | "back"; children: ReactNode }) {
  const title = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    title.current?.focus({ preventScroll: true });
  }, []);
  return (
    <section className={`rounded-lg border border-border bg-surface p-4 shadow-card md:p-5 ${dir === "fwd" ? "step-fwd" : "step-back"}`}>
      <h2 ref={title} tabIndex={-1} className="t-h2 mb-3 outline-none">
        {TITLE[slug]}
      </h2>
      {children}
    </section>
  );
}

/**
 * El asistente de Elo (O1-O7): pantalla completa con un escenario fijo (avatar y globo) y la tarjeta del paso. La URL manda:
 * `#/bienvenida/<paso>`; `#/bienvenida` abre donde quedó. Cada paso se guarda en el servidor al continuar.
 */
export function OnboardingScreen() {
  const { path, go } = useRouter();
  const { refreshState } = useStore();
  const ob = useOnboarding();
  const dismissToast = useDismissToast();
  const { view } = ob;
  const [footer, setFooter] = useState<HTMLElement | null>(null);
  const slug = path.startsWith(WIZARD) && isSlug(path.slice(WIZARD.length)) ? (path.slice(WIZARD.length) as StepSlug) : null;

  // dirección del último cambio de paso, para deslizar la tarjeta hacia el lado correcto
  const last = useRef<StepSlug | null>(null);
  const dir: "fwd" | "back" = slug && last.current && SLUGS.indexOf(slug) < SLUGS.indexOf(last.current) ? "back" : "fwd";
  // si se abre en un paso avanzado, el primer globo saluda de nuevo en vez de repetir el guion
  const firstSlug = useRef<StepSlug | null>(null);
  if (slug && firstSlug.current === null) firstSlug.current = slug;

  const beloDone = view?.steps.find((s) => s.key === "belo")?.done ?? false;
  const completed = view?.completed ?? false;
  const target = view ? (completed ? null : slugOfNext(view.next_step)) : null;

  // `#/bienvenida` sin paso, y las rutas que ya no corresponden, llevan a donde la persona quedó (o al Panel con el plan firmado)
  useEffect(() => {
    if (!view) return;
    if (slug === null) go(target ? `${WIZARD}${target}` : "/panel");
    else if (completed && slug !== "listo") go("/panel");
    else if (!completed && slug === "listo") go(`${WIZARD}${target ?? "saludo"}`);
  }, [view, slug, completed, target, go]);

  useEffect(() => {
    if (slug) last.current = slug;
    dismissToast(); // el aviso de un paso («Persona registrada.») no sigue a la pantalla siguiente
  }, [slug, dismissToast]);

  const exit = useCallback(() => {
    markExited();
    void refreshState().catch(() => {});
    go("/panel");
  }, [go, refreshState]);

  // Esc = Salir, salvo que haya una ventana abierta (ella ya consume Esc)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !document.querySelector("dialog[open]")) exit();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [exit]);

  const goSlug = useCallback((s: StepSlug) => go(`${WIZARD}${s}`), [go]);

  // el globo se escribe solo la primera vez que se ve el paso en esta pestaña; la decisión se toma una vez por visita al paso
  // (si se recalculara en cada render, marcar el paso como visto cortaría el tipeo a la mitad)
  const animate = useRef<Record<string, boolean>>({});
  if (slug && !(slug in animate.current)) animate.current[slug] = !hasSeen(slug);
  const animateText = slug !== null && animate.current[slug] === true;
  useEffect(() => {
    if (!slug) return;
    markSeen(slug);
    return () => {
      delete animate.current[slug];
    };
  }, [slug]);

  if (ob.loadFailed)
    return (
      <Shellless footerSetter={setFooter}>
        <div role="alert" className="mx-auto max-w-[520px] rounded-lg border border-bloq-bd bg-surface p-5">
          <p className="t-body font-medium">{LOAD_FAILED}</p>
          <Button className="mt-3" onClick={() => void ob.load()}>
            Reintentar
          </Button>
        </div>
      </Shellless>
    );

  if (!view || !slug)
    return (
      <Shellless footerSetter={setFooter}>
        <div className="space-y-3" aria-busy="true" aria-label="Cargando tu avance">
          <Skeleton className="h-[140px]" />
          <Skeleton className="h-40" />
        </div>
      </Shellless>
    );

  const ctx: StepCtx = {
    view,
    save: ob.save,
    saving: ob.saving,
    saveError: ob.saveError,
    clearError: ob.clearError,
    reload: ob.load,
    goNext: () => {
      const next = neighbour(slug, 1, beloDone);
      if (next) goSlug(next);
    },
    goBack: () => {
      ob.clearError();
      const prev = neighbour(slug, -1, beloDone);
      if (prev) goSlug(prev);
    },
    goSlug,
  };

  const resumed = slug === firstSlug.current && slug !== "saludo" && view.intro_seen && slug !== "listo";
  const text = resumed ? resumeText(slug) : BUBBLE[slug];

  return (
    <FooterSlot.Provider value={footer}>
      <Shellless slug={slug} onExit={exit} footerSetter={setFooter}>
        <div className="md:grid md:grid-cols-[2fr_3fr] md:items-start md:gap-12">
          <EloStage slug={slug} text={text} animateText={animateText} celebrate={slug === "listo"} />
          {/* el saludo es solo el globo de Elo: sin tarjeta debajo */}
          {slug === "saludo" ? (
            <StepSaludo ctx={ctx} />
          ) : (
          <div className="mt-4 min-w-0 md:mt-0">
            <StepCard key={slug} slug={slug} dir={dir}>
              {slug === "como-opera" && <StepComoOpera ctx={ctx} />}
              {slug === "conecta-belo" && <StepBelo ctx={ctx} />}
              {slug === "meta" && <StepMeta ctx={ctx} />}
              {slug === "contactos" && <ContactsStep ctx={ctx} />}
              {slug === "pagos" && <PaymentsStep ctx={ctx} />}
              {slug === "firma" && <SignStep ctx={ctx} />}
              {slug === "listo" && <DoneStep />}
            </StepCard>
          </div>
          )}
        </div>
      </Shellless>
    </FooterSlot.Provider>
  );
}

/** Marco de pantalla completa: cabecera con progreso y Salir, cuerpo con scroll y pie fijo (donde cada paso pone sus botones). */
function Shellless({
  slug,
  onExit,
  footerSetter,
  children,
}: {
  slug?: StepSlug;
  onExit?: () => void;
  footerSetter: (el: HTMLElement | null) => void;
  children: ReactNode;
}) {
  return (
    <div className="flex min-h-0 flex-1 flex-col" data-onboarding>
      <header className="flex h-14 shrink-0 items-center justify-between px-4 md:h-16 md:px-8">
        {slug ? <StepProgress slug={slug} /> : <span />}
        {onExit && (
          <IconButton label="Salir. Tu avance queda guardado" onClick={onExit}>
            <X size={20} aria-hidden />
          </IconButton>
        )}
      </header>
      <div data-scroll className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-6 pt-2 md:px-8">
        <div className="mx-auto w-full max-w-[960px]">{children}</div>
      </div>
      <footer ref={footerSetter} className="safe-bottom shrink-0 border-t border-border bg-surface px-4 py-3 md:px-8" />
    </div>
  );
}

