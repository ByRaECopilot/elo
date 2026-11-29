// Borrado de cuenta (`DELETE /api/v1/account`). Vive aparte del cliente general: es una sola acción, irreversible.
import { ApiError } from "./http";
import { USE_FIXTURES } from "./index";

const BASE = "/api/v1";

async function errorOf(res: Response): Promise<ApiError> {
  let body: { error?: { code?: string; message?: string } } | null = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  return new ApiError(res.status, body?.error?.code ?? `HTTP_${res.status}`, body?.error?.message ?? "Algo salió mal.");
}

/**
 * Borra en el servidor todo lo de la cuenta de esta sesión. El token CSRF se pide a `GET /session` (se deriva de la
 * cookie, no se guarda en ningún lado). Con `MONEY_IN_FLIGHT` el mensaje del servidor ya explica qué esperar.
 */
export async function deleteAccount(): Promise<void> {
  if (USE_FIXTURES) return;
  let res: Response;
  try {
    const s = await fetch(`${BASE}/session`, { credentials: "same-origin", headers: { Accept: "application/json" } });
    if (!s.ok) throw await errorOf(s);
    const { csrf_token } = (await s.json()) as { csrf_token: string };
    res = await fetch(`${BASE}/account`, {
      method: "DELETE",
      credentials: "same-origin",
      headers: { Accept: "application/json", "Content-Type": "application/json", "X-CSRF-Token": csrf_token },
      body: JSON.stringify({ confirm: "BORRAR" }),
    });
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new ApiError(0, "NETWORK", "Sin conexión.");
  }
  if (!res.ok) throw await errorOf(res);
}
