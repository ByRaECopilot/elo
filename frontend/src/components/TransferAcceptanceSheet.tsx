import { useState } from "react";
import { acceptanceMatches, TRANSFER_TRY_SMALL, TRANSFER_WARNING } from "../lib/transferAcceptance";
import { Button } from "./Button";
import { Sheet } from "./Sheet";

/**
 * Aviso previo a aprobar una transferencia REAL a otra cuenta: dice en rojo que el dinero se mueve de verdad y pide escribir
 * la frase exacta de la orden (monto y moneda). Confirmar queda deshabilitado hasta que coincida; el servidor lo vuelve a exigir.
 */
export function TransferAcceptanceSheet({
  open,
  phrase,
  working,
  onClose,
  onConfirm,
}: {
  open: boolean;
  phrase: string;
  working: boolean;
  onClose: () => void;
  onConfirm: (typed: string) => void;
}) {
  const [typed, setTyped] = useState("");
  const close = () => {
    setTyped("");
    onClose();
  };
  const ok = acceptanceMatches(typed, phrase);
  return (
    <Sheet
      open={open}
      onClose={close}
      title="Confirma la transferencia"
      footer={
        <>
          <Button data-autofocus className="flex-1" disabled={working} onClick={close}>
            Mejor no
          </Button>
          <Button
            variant="primary"
            className="flex-1"
            disabled={!ok || working}
            onClick={() => {
              onConfirm(typed);
              setTyped("");
            }}
          >
            Confirmar y enviar
          </Button>
        </>
      }
    >
      <p role="alert" className="t-body font-bold text-bloq">
        {TRANSFER_WARNING}
      </p>
      <p className="mt-2 t-small text-muted">{TRANSFER_TRY_SMALL}</p>
      <label htmlFor="transfer-acceptance" className="mt-4 block t-small font-semibold">
        Para confirmar, escribe: «{phrase}»
      </label>
      <input
        id="transfer-acceptance"
        value={typed}
        onChange={(e) => setTyped(e.target.value.slice(0, 200))}
        autoComplete="off"
        spellCheck={false}
        disabled={working}
        className="mt-1 min-h-12 w-full rounded-md border border-border-strong bg-surface px-3 t-body"
      />
    </Sheet>
  );
}
