import { useEffect, useState } from "react";
import { typingMsPerChar } from "../../lib/onboarding";
import { useReducedMotion } from "../../lib/useReducedMotion";

/**
 * El texto del globo «escribiéndose». Con `animate` false o con «reducir movimiento» sale completo al instante y sin
 * cursor. `delayMs` espera a que el globo termine de aparecer. El componente que lo usa se monta una vez por texto
 * (lleva `key`), así que no hay que reiniciar nada al cambiar de paso.
 */
export function useTypewriter(text: string, animate: boolean, delayMs = 0) {
  const reduced = useReducedMotion();
  const typing = animate && !reduced;
  const [chars, setChars] = useState(typing ? 0 : text.length);
  const [started, setStarted] = useState(!typing || delayMs === 0);

  useEffect(() => {
    if (!typing) return;
    let tick: number | undefined;
    const begin = window.setTimeout(() => {
      setStarted(true);
      const every = typingMsPerChar(text.length);
      let i = 0;
      tick = window.setInterval(() => {
        i += 1;
        setChars((c) => Math.max(c, i)); // tocar el globo lo completa: el contador nunca retrocede
        if (i >= text.length) window.clearInterval(tick);
      }, every);
    }, delayMs);
    return () => {
      window.clearTimeout(begin);
      window.clearInterval(tick);
    };
  }, [typing, text, delayMs]);

  return {
    shown: text.slice(0, chars),
    done: chars >= text.length,
    started,
    skip: () => setChars(text.length),
  };
}
