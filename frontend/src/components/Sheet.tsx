import { useEffect, useRef, type ReactNode } from "react";
import { useSheetViewport } from "../lib/useSheetViewport";
import { Button } from "./Button";

type SheetProps = {
  open: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
  footer?: ReactNode;
  /** Selector del elemento con foco inicial (la opción segura en confirmaciones). */
  initialFocus?: string;
};

/**
 * Modal inferior (móvil) o diálogo centrado (≥ 640). `<dialog>` nativo: trampa de foco, Esc y
 * devolución del foco al origen vienen del navegador.
 */
export function Sheet({ open, onClose, title, children, footer, initialFocus = "[data-autofocus]" }: SheetProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const opener = useRef<Element | null>(null);
  const openRef = useRef(open);
  openRef.current = open;
  useSheetViewport(ref, open);

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) {
      opener.current = document.activeElement;
      d.showModal();
      const target = d.querySelector<HTMLElement>(initialFocus);
      target?.focus();
    } else if (!open && d.open) d.close();
  }, [open, initialFocus]);

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    const handler = () => {
      (opener.current as HTMLElement | null)?.focus?.();
      if (openRef.current) onClose();
    };
    d.addEventListener("close", handler);
    return () => d.removeEventListener("close", handler);
  }, [onClose]);

  return (
    <dialog
      ref={ref}
      aria-label={title}
      className="sheet fixed inset-0 mx-auto mb-0 mt-auto w-full max-w-[440px] rounded-t-xl shadow-sheet sm:m-auto sm:max-w-[420px] sm:rounded-xl"
      onClick={(e) => {
        if (e.target === ref.current) onClose();
      }}
    >
      {open && (
        <>
          <div aria-hidden className="mx-auto mt-2 h-1 w-10 shrink-0 rounded-full bg-border-strong sm:hidden" />
          <div className="flex min-h-0 flex-1 flex-col">
            <h2 className="t-h2 shrink-0 px-5 pb-2 pt-4">{title}</h2>
            <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-4">{children}</div>
            {footer && <div className="safe-bottom flex shrink-0 gap-3 border-t border-border px-5 py-3">{footer}</div>}
          </div>
        </>
      )}
    </dialog>
  );
}

/** Confirmación: foco inicial en la opción segura, nunca `window.confirm`. */
export function ConfirmDialog({
  open,
  title,
  text,
  safeLabel,
  confirmLabel,
  onSafe,
  onConfirm,
}: {
  open: boolean;
  title: string;
  text?: string;
  safeLabel: string;
  confirmLabel: string;
  onSafe: () => void;
  onConfirm: () => void;
}) {
  return (
    <Sheet
      open={open}
      onClose={onSafe}
      title={title}
      footer={
        <>
          <Button data-autofocus className="flex-1" onClick={onSafe}>
            {safeLabel}
          </Button>
          <Button variant="primary" className="flex-1" onClick={onConfirm}>
            {confirmLabel}
          </Button>
        </>
      }
    >
      {text && <p className="t-body text-muted">{text}</p>}
    </Sheet>
  );
}
