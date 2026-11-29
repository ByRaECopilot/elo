import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from "react";

const Ctx = createContext<(msg: string) => void>(() => {});
export const useToast = () => useContext(Ctx);

const DismissCtx = createContext<() => void>(() => {});
/** Quita el toast que esté a la vista (al cambiar de pantalla un aviso de la anterior no debe quedarse). */
export const useDismissToast = () => useContext(DismissCtx);

/** Toast de 4 s, `role="status"`. Los errores no usan toast: se quedan en pantalla. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [msg, setMsg] = useState<{ id: number; text: string } | null>(null);
  const timer = useRef<number>(0);
  const dismiss = useCallback(() => {
    window.clearTimeout(timer.current);
    setMsg(null);
  }, []);
  const push = useCallback((text: string) => {
    window.clearTimeout(timer.current);
    setMsg({ id: Date.now(), text });
    timer.current = window.setTimeout(() => setMsg(null), 4000);
  }, []);

  return (
    <Ctx.Provider value={push}>
      <DismissCtx.Provider value={dismiss}>
      {children}
      <div className="pointer-events-none fixed inset-x-0 bottom-20 z-[60] flex justify-center px-4 md:bottom-10" role="status">
        {msg && (
          <div
            key={msg.id}
            className="anim-rise pointer-events-auto max-w-[400px] rounded-md bg-inverse-bg px-4 py-3 t-small text-inverse-fg shadow-card"
          >
            {msg.text}
          </div>
        )}
      </div>
      </DismissCtx.Provider>
    </Ctx.Provider>
  );
}
