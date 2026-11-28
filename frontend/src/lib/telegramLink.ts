// El enlace de vinculación que emite el backend: https://t.me/<bot>?start=<token>. Sin React: se prueba con node:test.

/** El enlace tal cual si es un t.me/<bot> con token `start`; null si no sirve para abrir el bot. */
export function telegramHref(url: unknown): string | null {
  if (typeof url !== "string") return null;
  try {
    const u = new URL(url);
    const bot = u.pathname.replace(/^\/+|\/+$/g, "");
    if (u.protocol !== "https:" || u.hostname !== "t.me" || !bot || bot.includes("/")) return null;
    if (!u.searchParams.get("start")) return null;
    return u.toString();
  } catch {
    return null;
  }
}
