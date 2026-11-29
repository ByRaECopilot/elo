import { createContext, useContext, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Button } from "../../components/Button";
import { useStore } from "../../store/AppStore";

/** El pie fijo del asistente: lo monta `OnboardingScreen` y cada paso pone sus botones ahí con `<Footer>`. */
export const FooterSlot = createContext<HTMLElement | null>(null);

type Props = {
  onBack?: () => void;
  onNext?: () => void;
  nextLabel?: string;
  nextIcon?: ReactNode;
  nextDisabled?: boolean;
  saving?: boolean;
  /** Nota bajo los botones (por qué Continuar está apagado). */
  note?: string | null;
  /** Aviso de un guardado que falló: no se avanza y la persona lo ve antes de seguir. */
  error?: string | null;
  onRetry?: () => void;
};

/** Regresar a la izquierda, Continuar a la derecha. Sin conexión, Continuar se apaga: no actuaré hasta que vuelva. */
export function Footer({ onBack, onNext, nextLabel = "Continuar", nextIcon, nextDisabled, saving, note, error, onRetry }: Props) {
  const slot = useContext(FooterSlot);
  const { online } = useStore();
  if (!slot) return null;
  return createPortal(
    <div className="mx-auto w-full max-w-[960px]">
      {error && (
        <div role="alert" className="mb-2 flex items-center justify-between gap-3 t-small font-medium text-bloq">
          <span>{error}</span>
          {onRetry && (
            <Button compact onClick={onRetry}>
              Reintentar
            </Button>
          )}
        </div>
      )}
      <div className={`flex items-center gap-3 ${onBack ? "justify-between" : "justify-end"}`}>
        {onBack && <Button onClick={onBack}>Regresar</Button>}
        {onNext && (
          <Button
            variant="primary"
            icon={nextIcon}
            className={onBack ? "min-w-40" : "w-full"}
            disabled={nextDisabled || !online}
            loading={saving}
            loadingText="Guardando…"
            onClick={onNext}
          >
            {nextLabel}
          </Button>
        )}
      </div>
      {note && <p className="mt-2 text-center t-small text-muted">{note}</p>}
    </div>,
    slot,
  );
}
