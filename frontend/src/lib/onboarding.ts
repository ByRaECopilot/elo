// Lógica pura del onboarding de Elo (F-32): rutas por paso, tarjeta «Tus primeros pasos» y tiempos del globo.
// Sin React ni DOM: se prueba con node:test.
import type { OnboardingNext, OnboardingView, PaymentRow } from "../api/types";

/** Pasos del asistente, en el orden de las pantallas (la URL manda: `#/bienvenida/<paso>`). */
export const SLUGS = ["saludo", "como-opera", "conecta-belo", "meta", "contactos", "pagos", "firma", "listo"] as const;
export type StepSlug = (typeof SLUGS)[number];
export const isSlug = (s: string): s is StepSlug => (SLUGS as readonly string[]).includes(s);

/** Segmentos de la barra de progreso: todas las pantallas menos la celebración, que no es un paso. */
export const PROGRESS_SEGMENTS = SLUGS.length - 1;
export const progressIndex = (slug: StepSlug): number => Math.min(SLUGS.indexOf(slug) + 1, PROGRESS_SEGMENTS);

/** El paso del backend (`next_step`) → la pantalla donde se retoma. `null` = no hay nada que retomar. */
export function slugOfNext(next: OnboardingNext): StepSlug | null {
  switch (next) {
    case "intro":
      return "saludo";
    case "belo":
      return "conecta-belo";
    case "income_goal":
      return "meta";
    case "contacts":
      return "contactos";
    case "payments":
      return "pagos";
    case "approval_threshold":
    case "sign":
      return "firma";
    default:
      return null;
  }
}

export const nextSlug = (slug: StepSlug): StepSlug | null => SLUGS[SLUGS.indexOf(slug) + 1] ?? null;
export const prevSlug = (slug: StepSlug): StepSlug | null => SLUGS[SLUGS.indexOf(slug) - 1] ?? null;

/**
 * La pantalla vecina en un sentido (1 = Continuar, -1 = Regresar). Con belo ya resuelto (conectado, omitido o que no aplica)
 * «Conecta tu belo» se salta en los dos sentidos: ni se repite al avanzar ni atrapa a quien regresa.
 */
export function neighbour(slug: StepSlug, dir: 1 | -1, beloDone: boolean): StepSlug | null {
  const step = dir === 1 ? nextSlug : prevSlug;
  const target = step(slug);
  return target === "conecta-belo" && beloDone ? step(target) : target;
}

/** Saludo, cómo opera, conectar belo y la celebración llevan al avatar de cuerpo entero; las pantallas de formulario, un chip. */
export const isFullStage = (slug: StepSlug): boolean =>
  slug === "saludo" || slug === "como-opera" || slug === "conecta-belo" || slug === "listo";

/* ---------------- tarjeta «Tus primeros pasos» (C1) ---------------- */

/**
 * `later`: el paso se dejó para después (omitido): cuenta en el avance pero NO se pinta como hecho y lleva a Configuración.
 * `na`: belo no está disponible en esta cuenta o servidor: cuenta en el avance, sin acción.
 */
export type CardNote = "later" | "na";
export type CardRow = { n: number; slug: StepSlug; done: boolean; doneText: string; todoText: string; hint: string; note?: CardNote };

const CARD: Record<OnboardingView["steps"][number]["key"], Omit<CardRow, "done" | "n">> = {
  belo: { slug: "conecta-belo", doneText: "Conectaste tu belo", todoText: "Conecta tu belo", hint: "Para traer tus contactos" },
  income_goal: { slug: "meta", doneText: "Pusiste tu meta del mes", todoText: "Pon tu meta del mes", hint: "Cuánto esperas ingresar" },
  contacts: { slug: "contactos", doneText: "Agregaste tus contactos", todoText: "Agrega tus contactos", hint: "A quién envías o pagas" },
  payments: { slug: "pagos", doneText: "Asignaste tus montos", todoText: "Asigna tus montos", hint: "Un pago por contacto" },
  approval_threshold: {
    slug: "firma",
    doneText: "Fijaste tu tope de confirmación",
    todoText: "Fija tu tope de confirmación",
    hint: "Desde qué monto te pido OK",
  },
  sign: { slug: "firma", doneText: "Firmaste tu plan", todoText: "Firma tu plan", hint: "Elo empieza a moverlo" },
};

const BELO_LATER = "Omitido — conéctalo cuando quieras";
const BELO_NA = "belo no está disponible en esta cuenta";

/**
 * Los pasos de la tarjeta, uno por paso del servidor: conectar belo, meta, contactos, montos, tope y firma (el saludo no
 * cuenta). Un plan firmado los deja todos hechos. El paso de belo solo dice «Conectaste tu belo» si belo está conectado:
 * omitirlo o que no esté disponible avanzan el conteo pero se muestran como lo que son.
 */
export function cardRows(view: Pick<OnboardingView, "completed" | "steps" | "belo_state">): CardRow[] {
  return view.steps.map((s, i) => {
    const row = CARD[s.key];
    const done = view.completed || s.done;
    const base: CardRow = { ...row, n: i + 1, done };
    if (s.key !== "belo" || view.belo_state === "connected") return base;
    if (view.belo_state === "unavailable") return { ...base, note: "na", doneText: BELO_NA };
    // «pendiente» con el paso ya dado por hecho solo pasa con el plan firmado: belo sigue sin conectarse.
    return done ? { ...base, note: "later", doneText: BELO_LATER } : base;
  });
}

export const cardCount = (rows: CardRow[]): number => rows.filter((r) => r.done).length;

/** El primer paso sin hacer (el «siguiente» destacado), o null con todos hechos. */
export const nextRow = (rows: CardRow[]): CardRow | null => rows.find((r) => !r.done) ?? null;

/** Qué ofrece el paso de contactos según belo: traer los contactos (con vínculo), invitar a conectar (cuenta propia que podría) o nada. */
export function beloOffer(o: { connected: boolean; owner: boolean; canRead: boolean }): "bring" | "connect" | null {
  if (o.connected) return "bring";
  return o.owner && o.canRead ? "connect" : null;
}

/* ---------------- globo ---------------- */

/** Milisegundos por carácter: un globo de 90 caracteres tarda ≈ 1,6 s y ninguno pasa de 1,8 s. */
export const typingMsPerChar = (chars: number): number => Math.min(28, Math.max(12, 1600 / Math.max(1, chars)));

const RESUME: Record<StepSlug, string> = {
  saludo: "Hola de nuevo. Empecemos.",
  "como-opera": "Hola de nuevo. Te cuento cómo opero.",
  "conecta-belo": "Hola de nuevo. Sigamos con tu belo.",
  meta: "Hola de nuevo. Seguimos con tu meta del mes.",
  contactos: "Hola de nuevo. Seguimos con tus contactos.",
  pagos: "Hola de nuevo. Seguimos con tus montos.",
  firma: "Hola de nuevo. Solo falta tu tope de confirmación y la firma.",
  listo: "¡Listo! Tu plan está firmado. Desde hoy me encargo.",
};
export const resumeText = (slug: StepSlug): string => RESUME[slug];

/* ---------------- filas de pago ---------------- */

export const KIND_LABEL: Record<PaymentRow["kind"], string> = { support: "Apoyo", obligation: "Pago", team: "Equipo" };

/** La línea de detalle de una fila de pago, según su tipo. */
export function paymentDetail(p: Pick<PaymentRow, "kind" | "due_day" | "project">): string {
  if (p.kind === "support") return "Lo envío en cada corte";
  if (p.kind === "obligation") return `El día ${p.due_day ?? "—"} de cada mes`;
  return `Cuando cobras «${p.project ?? ""}»`;
}

/** Id nuevo de fila (el backend exige `^[a-z0-9-]{1,40}$`). */
export const newRowId = (taken: readonly string[]): string => {
  let n = taken.length + 1;
  while (taken.includes(`p-${n}`)) n += 1;
  return `p-${n}`;
};
