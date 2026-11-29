// Conectar belo pegando la dirección de vuelta. Sin React: se prueba con node:test.
//
// belo solo admite como vuelta una dirección loopback (http://127.0.0.1:<puerto>/callback). Al aprobar, esa página no
// carga y la persona copia la dirección de la barra. Aquí se decide qué hacer con lo copiado; el servidor vuelve a
// validar todo (puerto, ruta, `state` vigente y de esta sesión): esto solo da un mensaje claro antes de enviar.

export type PasteReason = "empty" | "not_belo" | "no_code" | "denied";
export type PasteCheck = { ok: true; url: string } | { ok: false; reason: PasteReason };

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost"]);

/** ¿Lo copiado parece la dirección de vuelta de belo? Nunca se muestra ni se registra lo copiado. */
export function checkPasted(text: unknown): PasteCheck {
  // Se quitan los caracteres invisibles (ancho cero, marcas bidireccionales, BOM) que un copiado puede arrastrar.
  const cleaned = typeof text === "string" ? text.replace(/\p{Cf}/gu, "").trim() : "";
  // Safari en iPhone copia la barra de direcciones sin el «http://»: se le devuelve antes de validar
  const raw = /^(127\.0\.0\.1|localhost):\d+\//i.test(cleaned) ? `http://${cleaned}` : cleaned;
  if (!raw) return { ok: false, reason: "empty" };
  let u: URL;
  try {
    u = new URL(raw);
  } catch {
    return { ok: false, reason: "not_belo" };
  }
  if (u.protocol !== "http:" || !LOOPBACK_HOSTS.has(u.hostname) || u.pathname !== "/callback") {
    return { ok: false, reason: "not_belo" };
  }
  if (u.searchParams.get("error")) return { ok: false, reason: "denied" };
  if (!u.searchParams.get("code") || !u.searchParams.get("state")) return { ok: false, reason: "no_code" };
  return { ok: true, url: raw };
}

/** Qué pasó al leer el portapapeles: una dirección válida, un portapapeles que no se pudo leer (permiso o navegador) o un contenido que no sirve. */
export type ClipboardOutcome = { kind: "ok"; url: string } | { kind: "unreadable" } | { kind: "invalid"; reason: PasteReason };

/**
 * «Pegar»: lee el portapapeles (necesita un gesto de la persona) y decide. `unreadable` e `invalid` caen al campo de texto
 * con su mensaje; solo `ok` completa la conexión sola. Lo leído nunca se guarda ni se muestra.
 */
export async function readPasted(read: (() => Promise<string>) | undefined): Promise<ClipboardOutcome> {
  if (!read) return { kind: "unreadable" };
  let text: string;
  try {
    text = await read();
  } catch {
    return { kind: "unreadable" };
  }
  const check = checkPasted(text);
  return check.ok ? { kind: "ok", url: check.url } : { kind: "invalid", reason: check.reason };
}

export const PASTE_REASON_MESSAGE: Record<Exclude<PasteReason, "empty">, string> = {
  not_belo:
    "Eso no es la dirección de belo. Es la de la barra de direcciones de la pestaña de belo, después de aprobar: empieza con http://127.0.0.1. Tócala, selecciónala toda y cópiala.",
  no_code: "La dirección está incompleta. Vuelve a la pestaña de belo, toca la barra de direcciones y copia todo el texto.",
  denied: "belo no autorizó la conexión. Si fue un error, vuelve a conectar y aprueba en belo.",
};

/** Códigos estables de `POST /belo/paste` tras los que la conexión en curso ya no sirve: hay que pedir una nueva. */
export const RESTART_CODES = new Set(["BELO_PASTE_STATE_INVALID", "BELO_PASTE_EXCHANGE_FAILED"]);

// Los pasos de la ventana: abrir belo, volver a Elo y pegar.
export type Step = "intro" | "opened" | "back";
export type StepEvent = "open" | "returned" | "reset";

/** `returned` (la pestaña de Elo vuelve a ser visible) solo cuenta si ya se abrió belo. */
export function nextStep(step: Step, event: StepEvent): Step {
  if (event === "reset") return "intro";
  if (event === "open") return "opened";
  if (step === "intro") return step;
  return "back";
}
