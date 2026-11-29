import type { StepSlug } from "../../lib/onboarding";

/** Lo que Elo «escribe» en el globo de cada pantalla (máximo 2 frases). */
export const BUBBLE: Record<StepSlug, string> = {
  saludo: "Hola, soy Elo. Te ayudaré con la gestión de tus ingresos mensuales.",
  "como-opera": "Moveré lo que grabes en tu plan, en tus fechas y solo cuando tengas fondos disponibles.",
  "conecta-belo": ["En este paso tenemos 3 acciones:", "1. Toca Conectar.", "2. Aprueba en belo.", "3. Vuelve aquí y toca Pegar."].join("\n"),
  meta: "Primero, tu plan del mes. Aquí va tu meta de ingresos.",
  contactos: "Ahora dime a quién le envías dinero o le pagas.",
  pagos: "Sigamos con los montos. Un pago por línea: contacto, tipo y monto.",
  firma: "Último paso. ¿Desde qué monto te pido confirmación?",
  listo: "¡Listo! Tu plan está firmado. Desde hoy me encargo.",
};

/** Título de la tarjeta de cada pantalla (el foco va aquí al cambiar de paso). */
export const TITLE: Record<StepSlug, string> = {
  saludo: "Hola",
  "como-opera": "Así trabajo",
  "conecta-belo": "Conecta tu belo",
  meta: "Tu meta del mes",
  contactos: "Contactos",
  pagos: "Pagos",
  firma: "Tope y firma",
  listo: "Plan firmado",
};

export const SAVE_FAILED = "No pude guardar este paso. Tu avance anterior sigue ahí.";
export const LOAD_FAILED = "No pude cargar tu avance. No se movió nada de tu dinero.";
