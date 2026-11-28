import { useCallback, useEffect, useRef, useState } from "react";
import {
  DICTATION_LANGS,
  LIMIT_TEXT,
  composeDictation,
  dictationError,
  dictationHelp,
  nextLang,
  piecesFromEvent,
  speechRecognitionCtor,
  spokenText,
  type RecognitionLike,
} from "../../lib/dictation";

type Options = {
  max: number;
  /** Recibe el texto completo de la caja en cada resultado, intermedio o final. */
  onText: (text: string) => void;
};

/**
 * Dictado con la Web Speech API. Escribe en la caja mientras la persona habla; nunca envía nada.
 * El navegador es quien captura el audio (en Chrome y Edge lo procesa su servicio de voz), por eso no hay nada que tocar en el servidor.
 */
export function useDictation({ max, onText }: Options) {
  const [Ctor] = useState(() => speechRecognitionCtor(typeof window === "undefined" ? null : window));
  const [listening, setListening] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [help, setHelp] = useState<string | null>(null);
  const live = useRef<RecognitionLike | null>(null);
  const onTextRef = useRef(onText);
  onTextRef.current = onText;

  const release = useCallback(() => {
    const rec = live.current;
    live.current = null;
    if (!rec) return;
    rec.onstart = rec.onresult = rec.onerror = rec.onend = null;
    rec.abort();
  }, []);

  useEffect(() => release, [release]);

  const launch = useCallback(
    (base: string, lang: string) => {
      if (!Ctor) return;
      const rec = new Ctor();
      rec.lang = lang;
      rec.continuous = true;
      rec.interimResults = true;
      rec.maxAlternatives = 1;
      let retryWith: string | null = null;
      let clipped = false;

      rec.onresult = (e) => {
        const next = composeDictation(base, spokenText(piecesFromEvent(e)), max);
        onTextRef.current(next.text);
        if (next.clipped && !clipped) {
          clipped = true;
          setNotice(LIMIT_TEXT);
          rec.stop();
        }
      };
      rec.onerror = (e) => {
        const alt = e.error === "language-not-supported" ? nextLang(lang) : null;
        if (alt) {
          retryWith = alt;
          return;
        }
        setError(dictationError(e.error));
      };
      rec.onend = () => {
        live.current = null;
        if (retryWith) {
          launch(base, retryWith);
          return;
        }
        setListening(false);
      };

      live.current = rec;
      try {
        rec.start();
        setListening(true);
      } catch {
        live.current = null;
        setListening(false);
        setError(dictationError("unknown"));
      }
    },
    [Ctor, max],
  );

  const stop = useCallback(() => {
    live.current?.stop();
  }, []);

  /** Un toque empieza; otro toque, para. Sin API, muestra la ayuda en lugar de fallar. */
  const toggle = useCallback(
    (currentText: string) => {
      if (listening) {
        stop();
        return;
      }
      setError(null);
      setNotice(null);
      if (!Ctor) {
        setHelp((h) => (h ? null : dictationHelp(navigator.userAgent, navigator.maxTouchPoints)));
        return;
      }
      launch(currentText, DICTATION_LANGS[0]);
    },
    [Ctor, launch, listening, stop],
  );

  return { supported: Ctor !== null, listening, error, notice, help, toggle, stop };
}
