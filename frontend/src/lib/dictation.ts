// Lógica pura del dictado por voz de «Cuéntame tu plan» (sin React ni DOM, se prueba con node:test).
// La captura de audio la hace el navegador con la Web Speech API; aquí solo se arma el texto y se decide qué decir.

/** Tope de la caja de texto del plan (el servidor aplica el suyo: el dictado pasa por las mismas defensas que lo escrito). */
export const MAX_PLAN_CHARS = 600;

/** Idiomas en orden de preferencia: la API no dice cuáles soporta, avisa con `language-not-supported` y se prueba el siguiente. */
export const DICTATION_LANGS = ["es-419", "es-PE", "es-MX"] as const;

/** Un tramo reconocido: `isFinal` es false mientras el navegador todavía puede corregirlo. */
export type SpeechPiece = { transcript: string; isFinal: boolean };

/** Lo mínimo que usamos de la Web Speech API (TypeScript no la trae en lib.dom). */
export interface RecognitionResultLike {
  readonly isFinal: boolean;
  readonly length: number;
  readonly [index: number]: { readonly transcript: string };
}
export interface RecognitionEventLike {
  readonly results: { readonly length: number; readonly [index: number]: RecognitionResultLike };
}
export interface RecognitionErrorLike {
  readonly error: string;
}
export interface RecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  onstart: (() => void) | null;
  onresult: ((e: RecognitionEventLike) => void) | null;
  onerror: ((e: RecognitionErrorLike) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}
export type RecognitionCtor = new () => RecognitionLike;
export type SpeechScope = { SpeechRecognition?: unknown; webkitSpeechRecognition?: unknown };

/** El constructor disponible (estándar o con prefijo de WebKit/Blink), o null si el navegador no dicta. */
export function speechRecognitionCtor(scope: object | null | undefined): RecognitionCtor | null {
  const s = scope as SpeechScope | null | undefined;
  const found = s?.SpeechRecognition ?? s?.webkitSpeechRecognition;
  return typeof found === "function" ? (found as RecognitionCtor) : null;
}

export const hasSpeechSupport = (scope: object | null | undefined): boolean => speechRecognitionCtor(scope) !== null;

/** Une tramos con un solo espacio entre ellos, sin espacios sobrantes en los bordes ni tramos vacíos. */
export function joinSpoken(...parts: string[]): string {
  return parts
    .map((p) => p.replace(/\s+/g, " ").trim())
    .filter(Boolean)
    .join(" ");
}

/** Separa lo ya confirmado de lo provisional. Los tramos se leen en orden: lo provisional va siempre al final. */
export function splitPieces(pieces: readonly SpeechPiece[]): { final: string; interim: string } {
  const final = joinSpoken(...pieces.filter((p) => p.isFinal).map((p) => p.transcript));
  const interim = joinSpoken(...pieces.filter((p) => !p.isFinal).map((p) => p.transcript));
  return { final, interim };
}

/** Texto hablado completo (confirmado + provisional) a partir de los tramos del navegador. */
export const spokenText = (pieces: readonly SpeechPiece[]): string => {
  const { final, interim } = splitPieces(pieces);
  return joinSpoken(final, interim);
};

/** Recorta a `max` unidades sin dejar a medias un carácter de dos unidades (emoji). */
export function clipTo(text: string, max: number): { text: string; clipped: boolean } {
  if (text.length <= max) return { text, clipped: false };
  let cut = text.slice(0, Math.max(0, max));
  const last = cut.charCodeAt(cut.length - 1);
  if (last >= 0xd800 && last <= 0xdbff) cut = cut.slice(0, -1);
  return { text: cut, clipped: true };
}

/** Lo que muestra la caja: lo que ya había antes de dictar, un espacio si hace falta, y lo dictado, con el tope respetado. */
export function composeDictation(base: string, spoken: string, max: number = MAX_PLAN_CHARS): { text: string; clipped: boolean } {
  if (!spoken) return { text: base.slice(0, max), clipped: base.length > max };
  const sep = base === "" || /\s$/.test(base) ? "" : " ";
  return clipTo(`${base}${sep}${spoken}`, max);
}

/** Arma los tramos desde el evento del navegador. */
export function piecesFromEvent(e: RecognitionEventLike): SpeechPiece[] {
  const out: SpeechPiece[] = [];
  for (let i = 0; i < e.results.length; i++) {
    const r = e.results[i];
    if (r && r.length > 0) out.push({ transcript: r[0].transcript, isFinal: r.isFinal });
  }
  return out;
}

/** El idioma que sigue si el actual no está soportado, o null si ya no quedan. */
export function nextLang(current: string): string | null {
  const i = DICTATION_LANGS.indexOf(current as (typeof DICTATION_LANGS)[number]);
  return i >= 0 && i + 1 < DICTATION_LANGS.length ? DICTATION_LANGS[i + 1] : null;
}

/** Mensaje para la persona según el código de error de la Web Speech API. null = no hay nada que decir. */
export function dictationError(code: string): string | null {
  switch (code) {
    case "not-allowed":
    case "service-not-allowed":
      return "No puedo usar tu micrófono. Dale permiso a este sitio en tu navegador, o escribe tu plan.";
    case "audio-capture":
      return "No encuentro un micrófono. Revisa que esté conectado, o escribe tu plan.";
    case "network":
      return "No pude conectarme al servicio de voz de tu navegador. Revisa tu conexión, o escribe tu plan.";
    case "no-speech":
      return "No te escuché. Toca «Dictar mi plan» y habla de nuevo.";
    case "language-not-supported":
      return "Tu navegador no entiende español para dictar. Escribe tu plan o usa el micrófono de tu teclado.";
    case "aborted":
      return null;
    default:
      return "El dictado falló. Intenta de nuevo o escribe tu plan.";
  }
}

/** Avisos fijos del dictado. */
export const LISTENING_TEXT = "Escuchando…";
export const LIMIT_TEXT = `Llegaste al tope de ${MAX_PLAN_CHARS} caracteres. Revisa tu texto antes de prepararlo.`;

/** iPhone, iPad e iPod; los iPad recientes se anuncian como Mac, y se distinguen por la pantalla táctil. */
export function isAppleTouch(userAgent: string, maxTouchPoints = 0): boolean {
  return /iPhone|iPad|iPod/i.test(userAgent) || (/Macintosh/i.test(userAgent) && maxTouchPoints > 1);
}

/** Ayuda cuando el navegador no dicta: el dictado del teclado del teléfono sirve igual, el texto queda en la caja. */
export function dictationHelp(userAgent: string, maxTouchPoints = 0): string {
  const base = "Toca el micrófono de tu teclado para dictar.";
  return isAppleTouch(userAgent, maxTouchPoints)
    ? `${base} Si no lo ves, actívalo en Ajustes → General → Teclado → Dictado.`
    : `${base} Si no lo ves, actívalo en los ajustes de tu teclado.`;
}
