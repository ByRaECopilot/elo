import { useTypewriter } from "./useTypewriter";

type Props = {
  text: string;
  /** Primera vez que se ve este paso: el globo rebota al aparecer y el texto se escribe. */
  animate: boolean;
  /** Tres puntos «pensando» antes de escribir (solo el saludo). */
  thinking?: boolean;
};

const APPEAR_MS = 350; // el globo entra después del rebote del avatar
const THINK_MS = 280;

/**
 * El globo de Elo. Ocupa su alto final desde el inicio (un nodo gemelo invisible con el texto completo), así que no hay
 * saltos de layout mientras se escribe. El lector de pantalla recibe el texto completo UNA vez en una región `status`;
 * lo que se ve va `aria-hidden`.
 */
export function SpeechBubble({ text, animate, thinking }: Props) {
  const wait = animate ? APPEAR_MS + (thinking ? THINK_MS : 0) : 0;
  const { shown, done, started, skip } = useTypewriter(text, animate, wait);

  return (
    <div className={`relative min-w-0 flex-1 ${animate ? "bubble-enter" : ""}`}>
      <button
        type="button"
        tabIndex={-1}
        onClick={skip}
        className="relative block w-full cursor-default rounded-lg border border-border bg-surface px-4 py-3 text-left shadow-card"
      >
        <span
          aria-hidden
          className="absolute -left-1.5 top-5 size-3 rotate-45 border-b border-l border-border bg-surface md:-top-1.5 md:left-10 md:border-b-0 md:border-l md:border-t"
        />
        <span aria-hidden className="invisible block whitespace-pre-line t-body">
          {text}
        </span>
        <span aria-hidden className="absolute inset-x-4 top-3 block whitespace-pre-line t-body">
          {thinking && animate && !started ? (
            <span className="flex h-6 items-center gap-1.5">
              {[0, 1, 2].map((n) => (
                <span key={n} className="think-dot" style={{ animationDelay: `${n * 90}ms` }} />
              ))}
            </span>
          ) : (
            shown
          )}
          {started && !done && <span className="caret" />}
        </span>
      </button>
      <span role="status" aria-live="polite" className="sr-only">
        {text}
      </span>
    </div>
  );
}
