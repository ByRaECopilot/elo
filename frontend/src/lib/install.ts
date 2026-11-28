/** Detección de plataforma/estado de instalación para la invitación a instalar la PWA (F-16). */

export type InstallPlatform = "android" | "ios-safari" | "ios-other" | "desktop";

const DISMISS_KEY = "apoyo:install-dismissed";

/** iPhone/iPad/iPod. iPadOS 13+ se presenta como "Macintosh" con pantalla táctil. */
function isIos(ua: string, touchPoints: number): boolean {
  return /iPhone|iPad|iPod/i.test(ua) || (/Macintosh/i.test(ua) && touchPoints > 1);
}

/** En iOS solo Safari "de verdad" ofrece el menú Compartir → Añadir a inicio con este flujo. */
function isIosSafari(ua: string): boolean {
  return !/CriOS|FxiOS|EdgiOS|OPiOS|OPT\/|GSA\/|DuckDuckGo|FBAN|FBAV|FB_IAB|Instagram|Line\/|MicroMessenger|Snapchat|TikTok|Twitter|LinkedInApp/i.test(
    ua,
  );
}

export function detectPlatform(ua: string, touchPoints: number): InstallPlatform {
  if (isIos(ua, touchPoints)) return isIosSafari(ua) ? "ios-safari" : "ios-other";
  if (/Android/i.test(ua)) return "android";
  return "desktop";
}

/** Ya abierta como app instalada (Android/escritorio: display-mode; iOS: navigator.standalone). */
export function isStandalone(): boolean {
  try {
    if (window.matchMedia("(display-mode: standalone)").matches) return true;
    if (window.matchMedia("(display-mode: fullscreen)").matches) return true;
    return (navigator as Navigator & { standalone?: boolean }).standalone === true;
  } catch {
    return false;
  }
}

export function isInviteDismissed(): boolean {
  try {
    return localStorage.getItem(DISMISS_KEY) === "1";
  } catch {
    return false;
  }
}

export function dismissInviteForever(): void {
  try {
    localStorage.setItem(DISMISS_KEY, "1");
  } catch {
    /* almacenamiento bloqueado (modo privado): la invitación vuelve en la próxima visita */
  }
}
