// «Permitir que Elo opere»: lo que la ventana le dice a la persona sobre el permiso de escritura. Sin React: se prueba con node:test.
//
// El servidor decide todo (compuerta, scope mínimo, validación de lo concedido); esto solo traduce los permisos a palabras
// y decide qué botón ofrecer a partir del estado que devuelve `GET /belo/write/status`.

export type BeloWriteStatus = {
  /** La compuerta del servidor pasa: email permitido, vínculo de lectura y transferencias o cambios encendidos. */
  available: boolean;
  linked: boolean;
  expired: boolean;
  scope: string[];
  wanted: string[];
  enabled: { transfers: boolean; swaps: boolean };
};

export const SCOPE_WORDS: Record<string, string> = {
  "account:read": "ver tu saldo y los datos de tu cuenta",
  "transactions:read": "ver tus movimientos",
  "transfers:read": "ver tus transferencias",
  "transfers:initiate": "preparar transferencias a usuarios de belo",
  "swaps:execute": "preparar cambios entre dólares digitales y soles",
};

/** Los permisos en palabras, en el orden recibido; un permiso desconocido se muestra tal cual (nunca se oculta). */
export function describeScope(scope: string[]): string[] {
  return scope.map((s) => SCOPE_WORDS[s] ?? s);
}

/** Qué prepara Elo con el permiso, según lo que está encendido (los permisos que habilitan cada función). */
export function writeWhat(scope: string[]): string {
  const transfers = scope.includes("transfers:initiate");
  const swaps = scope.includes("swaps:execute");
  if (transfers && swaps) return "cambios y transferencias";
  if (transfers) return "transferencias";
  if (swaps) return "cambios";
  return "operaciones";
}

/** La promesa de la ventana y la tarjeta: nombra solo lo que de verdad se enciende. */
export function writePromise(scope: string[]): string {
  return `Este permiso deja que Elo prepare ${writeWhat(scope)}; cada uno lo apruebas tú en la app de belo.`;
}

/** Códigos estables de `POST /belo/write/paste` tras los que la conexión en curso ya no sirve: hay que pedir una nueva. */
export const WRITE_RESTART_CODES = new Set([
  "BELO_WRITE_STATE_INVALID",
  "BELO_WRITE_EXCHANGE_FAILED",
  "BELO_WRITE_SCOPE_REJECTED",
  "BELO_WRITE_ACCOUNT_MISMATCH",
  "BELO_WRITE_ACCOUNT_EMPTY",
]);

/**
 * Lo que deja el callback del servidor en `?belo=`: `ok`/`error` es la lectura; `write_ok`/`write_error` es el permiso de
 * escritura en modo redirect (belo vuelve al dominio de Elo). Cualquier otro valor no es una vuelta de belo.
 */
export type ReturnFlag = "ok" | "error" | "write_ok" | "write_error";

export function parseReturnFlag(value: string | null): ReturnFlag | null {
  return value === "ok" || value === "error" || value === "write_ok" || value === "write_error" ? value : null;
}

export type WriteOffer = "none" | "ask" | "revoke_only" | "granted";

/** Qué se muestra en la tarjeta: pedir el permiso, o ya concedido (con su botón de quitarlo); quitar nunca depende de la compuerta. */
export function writeOffer(status: BeloWriteStatus | null): WriteOffer {
  if (status === null) return "none";
  if (status.linked) return status.available ? "granted" : "revoke_only";
  return status.available ? "ask" : "none";
}
