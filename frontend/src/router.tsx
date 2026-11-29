import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { ConfirmDialog } from "./components/Sheet";
import { isSlug, type StepSlug } from "./lib/onboarding";

/** `/bienvenida` abre el asistente de Elo donde quedó; `/bienvenida/<paso>` abre ese paso. */
export type Path = "/panel" | "/plan" | "/plan/cuentame" | "/actividad" | "/resumen" | "/simulacion" | "/configuracion" | "/bienvenida" | `/bienvenida/${StepSlug}`;
const PATHS: string[] = ["/panel", "/plan", "/plan/cuentame", "/actividad", "/resumen", "/simulacion", "/configuracion", "/bienvenida"];
const WIZARD = "/bienvenida/";

const isPath = (h: string): h is Path => PATHS.includes(h) || (h.startsWith(WIZARD) && isSlug(h.slice(WIZARD.length)));

const read = (): Path => {
  const h = location.hash.replace(/^#/, "").split("?")[0];
  return isPath(h) ? h : "/panel";
};

type Router = { path: Path; go: (p: Path) => void; setDirty: (d: boolean, key?: string) => void };
const Ctx = createContext<Router>({ path: "/panel", go: () => {}, setDirty: () => {} });
export const useRouter = () => useContext(Ctx);

/**
 * Rutas por hash (sin servidor de rutas). El aviso "¿Descartar cambios?" vive aquí, una sola vez: lo
 * disparan Cancelar, Regresar, el botón Atrás y el cambio de pestaña mientras una página reporta cambios.
 */
export function RouterProvider({ children }: { children: ReactNode }) {
  const [path, setPath] = useState<Path>(read);
  const [pending, setPending] = useState<Path | null>(null);
  // cada sección con cambios sin guardar se anota con su clave: una no borra el aviso de otra
  const dirtyKeys = useRef(new Set<string>());
  const dirty = { get current() { return dirtyKeys.current.size > 0; } };
  const current = useRef(path);
  current.current = path;

  const apply = useCallback((p: Path) => {
    if (location.hash !== `#${p}`) history.pushState(null, "", `${location.search}#${p}`);
    setPath(p);
    window.scrollTo(0, 0);
  }, []);

  const go = useCallback(
    (p: Path) => {
      if (p === current.current) return;
      if (dirty.current) setPending(p);
      else apply(p);
    },
    [apply],
  );

  useEffect(() => {
    const onPop = () => {
      const next = read();
      if (next === current.current) return;
      if (dirty.current) {
        history.pushState(null, "", `${location.search}#${current.current}`);
        setPending(next);
      } else setPath(next);
    };
    window.addEventListener("popstate", onPop);
    window.addEventListener("hashchange", onPop);
    return () => {
      window.removeEventListener("popstate", onPop);
      window.removeEventListener("hashchange", onPop);
    };
  }, []);

  const setDirty = useCallback((d: boolean, key = "main") => {
    if (d) dirtyKeys.current.add(key);
    else dirtyKeys.current.delete(key);
  }, []);

  return (
    <Ctx.Provider value={{ path, go, setDirty }}>
      {children}
      <ConfirmDialog
        open={pending !== null}
        title="¿Descartar cambios?"
        text="Tienes cambios sin guardar. Si sales ahora, se pierden."
        safeLabel="Seguir editando"
        confirmLabel="Descartar cambios"
        onSafe={() => setPending(null)}
        onConfirm={() => {
          const p = pending;
          dirtyKeys.current.clear();
          setPending(null);
          if (p) apply(p);
        }}
      />
    </Ctx.Provider>
  );
}
