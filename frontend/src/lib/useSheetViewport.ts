import { useEffect, type RefObject } from "react";
import { viewportInset } from "./viewportInset";

const isField = (el: Element | null): el is HTMLElement =>
  el instanceof HTMLElement && (el.matches("input, textarea, select") || el.isContentEditable);

/**
 * Mantiene la hoja por encima del teclado virtual: sincroniza `--sheet-bottom` y `--sheet-vh` (leídas en
 * `dialog.sheet`) con `visualViewport` y lleva a la vista el campo enfocado. Efecto legítimo: sincroniza
 * con una API del navegador y limpia sus listeners.
 */
export function useSheetViewport(ref: RefObject<HTMLDialogElement | null>, active: boolean) {
  useEffect(() => {
    const d = ref.current;
    const vv = window.visualViewport;
    if (!active || !d || !vv) return;

    let timer: ReturnType<typeof setTimeout> | undefined;
    const reveal = () => {
      const el = document.activeElement;
      if (isField(el) && d.contains(el)) el.scrollIntoView({ block: "nearest" });
    };
    const apply = () => {
      const { bottom, maxHeight } = viewportInset({
        innerHeight: window.innerHeight,
        height: vv.height,
        offsetTop: vv.offsetTop,
        scale: vv.scale,
      });
      if (maxHeight === null) {
        d.style.removeProperty("--sheet-bottom");
        d.style.removeProperty("--sheet-vh");
      } else {
        d.style.setProperty("--sheet-bottom", `${bottom}px`);
        d.style.setProperty("--sheet-vh", `${maxHeight}px`);
        reveal();
      }
    };
    // El teclado anima ~250 ms: el foco llega antes que el nuevo tamaño, así que se reintenta al asentarse.
    const onFocusIn = () => {
      reveal();
      clearTimeout(timer);
      timer = setTimeout(() => {
        apply();
        reveal();
      }, 300);
    };

    apply();
    vv.addEventListener("resize", apply);
    vv.addEventListener("scroll", apply);
    d.addEventListener("focusin", onFocusIn);
    return () => {
      clearTimeout(timer);
      vv.removeEventListener("resize", apply);
      vv.removeEventListener("scroll", apply);
      d.removeEventListener("focusin", onFocusIn);
      d.style.removeProperty("--sheet-bottom");
      d.style.removeProperty("--sheet-vh");
    };
  }, [ref, active]);
}
