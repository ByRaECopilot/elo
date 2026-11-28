import { useEffect, useState } from "react";
import { api } from "../../api";
import type { BeloTxRead } from "../../api/types";
import { Button } from "../../components/Button";
import { typeLabel } from "../../components/BeloCard";
import { Skeleton } from "../../components/feedback";
import { RealDataTag } from "../../components/RealDataTag";
import { ReconnectBelo } from "../../components/ReconnectBelo";
import { Sheet } from "../../components/Sheet";
import { fmtDecimal } from "../../lib/format";

type State = { kind: "loading" } | { kind: "done"; read: BeloTxRead };

const TONE: Record<string, string> = {
  success: "border-auto-bd bg-auto-bg text-auto",
  failed: "border-visto-bd bg-visto-bg text-visto",
  pending: "border-border-strong bg-surface-2 text-text",
  unknown: "border-border-strong bg-surface-2 text-muted",
};

function when(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleString("es", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/**
 * Detalle y estado ACTUAL de un movimiento real (`belo_get_transaction`): lo que pasó con ese cobro en belo, leído al
 * abrir. Solo lectura.
 */
export function BeloTxSheet({ txRef, onClose }: { txRef: string | null; onClose: () => void }) {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    if (!txRef) return;
    let live = true;
    setState({ kind: "loading" });
    api
      .beloTransaction(txRef)
      .then((read) => live && setState({ kind: "done", read }))
      .catch(() => live && setState({ kind: "done", read: { status: "unavailable" } }));
    return () => {
      live = false;
    };
  }, [txRef]);

  const read = state.kind === "done" ? state.read : null;
  const tx = read?.status === "ok" ? read.transaction : undefined;
  return (
    <Sheet
      open={txRef !== null}
      onClose={onClose}
      title="Detalle del movimiento"
      footer={
        <Button className="flex-1" onClick={onClose} data-autofocus>
          Cerrar
        </Button>
      }
    >
      {state.kind === "loading" && <Skeleton className="h-32" />}
      {read?.status === "missing_permission" && (
        <div role="status">
          <p className="t-small">Reconecta belo para ver el detalle de tus movimientos.</p>
          <ReconnectBelo className="mt-3" />
        </div>
      )}
      {(read?.status === "unavailable" || read?.status === "not_connected" || read?.status === "reauth") && (
        <p className="t-small" role="alert">
          No pude leer este movimiento ahora. No se movió nada de tu dinero.
        </p>
      )}
      {tx && (
        <div>
          <RealDataTag source="belo_real" />
          <div className="mt-3 money t-amount-lg">
            {fmtDecimal(tx.amount)} {tx.currency ?? ""}
          </div>
          <p className="mt-1">
            <span className={`inline-flex h-6 items-center rounded-full border px-2 t-caption font-semibold ${TONE[tx.status]}`}>
              {tx.status_label}
            </span>
          </p>
          <dl className="mt-3 divide-y divide-border t-small">
            {[
              ["Qué es", tx.description ?? typeLabel(tx.type) ?? "Movimiento"],
              ["De o para", tx.counterparty],
              ["Fecha", when(tx.date)],
            ]
              .filter(([, v]) => v)
              .map(([k, v]) => (
                <div key={k} className="flex justify-between gap-3 py-2">
                  <dt className="text-muted">{k}</dt>
                  <dd className="text-right font-medium">{v}</dd>
                </div>
              ))}
          </dl>
          <p className="mt-2 t-caption text-muted">El estado se lee de belo cada vez que abres el detalle.</p>
        </div>
      )}
    </Sheet>
  );
}
