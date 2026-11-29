/**
 * ¿Qué se ve al abrir la app? La landing es la cara de la raíz (`/`, sin hash): se muestra SIEMPRE primero, aunque haya
 * una sesión guardada (demo o real), y nunca entra sola a la demo. Cualquier ruta profunda (`#/panel`, `#/bienvenida/…`)
 * salta la landing. La PWA instalada abre en `/#/panel` (ver `start_url` en vite.config.ts), así que tampoco la ve.
 */
export function isLandingHash(hash: string): boolean {
  const h = hash.replace(/^#/, "").split("?")[0];
  return h === "" || h === "/";
}

/** `#/privacidad` es pública: se resuelve antes de la puerta de acceso y de la landing, con o sin sesión. */
export function isPrivacyHash(hash: string): boolean {
  return hash.replace(/^#/, "").split("?")[0] === "/privacidad";
}
