// Lo que el onboarding recuerda en ESTA pestaña (sessionStorage) y en este navegador (localStorage). Nada de esto es
// el avance del plan: ese vive en el servidor. Sin almacenamiento disponible, todo degrada a «no recuerda».
const EXITED = "elo.onb.exited";
const SEEN = "elo.onb.seen";
const CELEBRATE = "elo.onb.celebrate";
const COLLAPSED = "elo.firstSteps.collapsed";

const read = (store: () => Storage, key: string): string | null => {
  try {
    return store().getItem(key);
  } catch {
    return null;
  }
};
const write = (store: () => Storage, key: string, value: string | null) => {
  try {
    if (value === null) store().removeItem(key);
    else store().setItem(key, value);
  } catch {
    /* sin almacenamiento */
  }
};
const session = () => sessionStorage;
const local = () => localStorage;

/** La persona salió del asistente con la X: en esta sesión no se vuelve a abrir solo. */
export const markExited = () => write(session, EXITED, "1");
export const hasExited = () => read(session, EXITED) === "1";

/** La persona pidió «Importar de belo» sin tener belo conectado: al volver conectada, el asistente abre la importación. */
const IMPORT = "elo.onb.import";
export const markImportIntent = () => write(session, IMPORT, "1");
export const hasImportIntent = () => read(session, IMPORT) === "1";
export const clearImportIntent = () => write(session, IMPORT, null);

/** Pasos cuyo globo ya se escribió en esta pestaña: al volver aparece completo, sin tipeo. */
export const hasSeen = (slug: string): boolean => (read(session, SEEN) ?? "").split(",").includes(slug);
export const markSeen = (slug: string) => {
  const seen = new Set((read(session, SEEN) ?? "").split(",").filter(Boolean));
  seen.add(slug);
  write(session, SEEN, [...seen].join(","));
};

/** Al firmar, la tarjeta del Panel se muestra una vez como «¡Todo listo!». */
export const setCelebrate = () => write(session, CELEBRATE, "1");
export const isCelebrating = () => read(session, CELEBRATE) === "1";
export const clearCelebrate = () => write(session, CELEBRATE, null);

export const isCardCollapsed = () => read(local, COLLAPSED) === "1";
export const setCardCollapsed = (collapsed: boolean) => write(local, COLLAPSED, collapsed ? "1" : null);

/** Al cerrar sesión (o borrar la cuenta) se olvida todo lo de esta pestaña: la siguiente cuenta empieza sin recuerdos. */
export const clearOnboardingSession = () => {
  for (const key of [EXITED, SEEN, CELEBRATE, IMPORT]) write(session, key, null);
};
