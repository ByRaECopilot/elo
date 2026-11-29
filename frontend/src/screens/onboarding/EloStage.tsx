import { EloAvatar } from "../../components/EloAvatar";
import { isFullStage, type StepSlug } from "../../lib/onboarding";
import { SpeechBubble } from "./SpeechBubble";

type Props = {
  slug: StepSlug;
  text: string;
  /** Escribir el texto y rebotar el globo (primera vez que se ve el paso). */
  animateText: boolean;
  celebrate?: boolean;
};

/**
 * El escenario fijo del asistente: Elo y su globo. En pantallas de formulario, el avatar pasa en móvil a un chip circular
 * para dejar espacio al formulario y al teclado; en escritorio hay lugar y se queda entero. La figura y el chip son los
 * mismos elementos entre pasos (solo cambia su visibilidad), así que el avatar no se vuelve a montar ni a rebotar.
 */
export function EloStage({ slug, text, animateText, celebrate }: Props) {
  const full = isFullStage(slug);
  return (
    <section aria-label="Elo" className="md:sticky md:top-6">
      <div className={`flex gap-3 md:flex-col md:items-start md:gap-4 ${full ? "items-end" : "items-center"}`}>
        <div className={`shrink-0 ${full ? "" : "max-md:hidden"}`}>
          <EloAvatar variant="figure" nodKey={slug} jump={celebrate} priority={slug === "saludo"} />
        </div>
        {!full && (
          <div className="md:hidden">
            <EloAvatar variant="chip" />
          </div>
        )}
        <SpeechBubble key={slug} text={text} animate={animateText} thinking={slug === "saludo"} />
      </div>
    </section>
  );
}
