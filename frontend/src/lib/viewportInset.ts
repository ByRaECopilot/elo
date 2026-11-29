// Hoja inferior y teclado virtual: el teclado achica el viewport VISUAL, pero (iOS Safari, Chrome Android
// por defecto) no el de layout, así que un `<dialog>` anclado abajo queda debajo del teclado. Esta función
// pura calcula cuánto subir la hoja y cuánta altura visible le queda.

export type ViewportMetrics = {
  /** `window.innerHeight` (viewport de layout). */
  innerHeight: number;
  /** `visualViewport.height`. */
  height: number;
  /** `visualViewport.offsetTop`. */
  offsetTop: number;
  /** `visualViewport.scale`; con pellizco de zoom no se compensa nada. */
  scale: number;
};

export type ViewportInset = {
  /** Distancia a subir desde el borde inferior del layout (px). 0 = sin teclado. */
  bottom: number;
  /** Altura visible máxima para la hoja (px), o null si no hay que limitarla. */
  maxHeight: number | null;
};

/** Menos que esto es redondeo o barra de URL que se pliega, no un teclado. */
const KEYBOARD_MIN = 80;

export function viewportInset(m: ViewportMetrics): ViewportInset {
  const none: ViewportInset = { bottom: 0, maxHeight: null };
  const all = [m.innerHeight, m.height, m.offsetTop, m.scale];
  if (!all.every(Number.isFinite) || m.height <= 0) return none;
  if (Math.abs(m.scale - 1) > 0.01) return none; // zoom del usuario: el viewport visual no es el teclado
  const bottom = Math.round(m.innerHeight - m.height - m.offsetTop);
  if (bottom < KEYBOARD_MIN) return none;
  return { bottom, maxHeight: Math.round(m.height) };
}
