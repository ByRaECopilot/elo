import { Copy, Wallet } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type { BeloDepositsRead, DepositAddress } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Button } from "./Button";
import { Skeleton } from "./feedback";
import { ReconnectBelo } from "./ReconnectBelo";
import { useToast } from "./Toast";

type View = { kind: "loading" } | { kind: "hidden" } | { kind: "ready"; read: BeloDepositsRead };

export const DEPOSIT_PERMISSION_MESSAGE = "Reconecta belo para ver tus direcciones de depósito.";

/**
 * «Cobra en belo»: la dirección de depósito (USDT y USDC, una por red) para que te paguen directo a tu cuenta de belo.
 * Solo cuentas owner con belo conectado; en la demo el servidor responde 404 y la sección no se dibuja.
 */
export function CobraEnBelo() {
  const { kind } = useAuth();
  const toast = useToast();
  const [view, setView] = useState<View>({ kind: "loading" });

  const load = useCallback(async () => {
    try {
      const read = await api.beloDepositAddresses();
      setView(read.status === "not_connected" || read.status === "reauth" ? { kind: "hidden" } : { kind: "ready", read });
    } catch {
      setView({ kind: "hidden" });
    }
  }, []);

  useEffect(() => {
    if (kind === "owner") void load();
  }, [kind, load]);

  if (kind !== "owner" || view.kind === "hidden") return null;

  async function copy(a: DepositAddress) {
    try {
      await navigator.clipboard.writeText(a.address);
      toast(`Dirección de ${a.currency} copiada.`);
    } catch {
      toast("No pude copiar. Selecciona la dirección y cópiala a mano.");
    }
  }

  const read = view.kind === "ready" ? view.read : null;
  return (
    <section aria-label="Cobra en belo" className="rounded-lg border border-border bg-surface p-4 shadow-card md:p-5">
      <h2 className="t-h3 flex items-center gap-2">
        <Wallet size={20} aria-hidden className="text-muted" /> Cobra en belo
      </h2>
      {view.kind === "loading" && <Skeleton className="mt-3 h-20" />}
      {read?.status === "missing_permission" && (
        <div className="mt-2" role="status">
          <p className="t-small">{DEPOSIT_PERMISSION_MESSAGE}</p>
          <ReconnectBelo className="mt-3" />
        </div>
      )}
      {read?.status === "unavailable" && (
        <div className="mt-2" role="alert">
          <p className="t-small">No pude leer tus direcciones de depósito ahora.</p>
          <Button compact className="mt-3" onClick={() => void load()}>
            Reintentar
          </Button>
        </div>
      )}
      {read?.status === "ok" &&
        ((read.addresses ?? []).length === 0 ? (
          <p className="mt-2 t-small text-muted">belo no devolvió direcciones de depósito para tu cuenta.</p>
        ) : (
          <>
            <p className="mt-1 t-caption text-muted">Datos reales de belo (solo lectura)</p>
            <ul className="mt-2 divide-y divide-border">
              {read.addresses!.map((a) => (
                <li key={`${a.currency}-${a.network}-${a.address}`} className="py-3">
                  <div className="t-small font-semibold">
                    {a.currency} · red {a.network}
                  </div>
                  <code className="mt-1 block break-all rounded-md bg-surface-2 px-2 py-1.5 t-small">{a.address}</code>
                  {a.memo && <p className="mt-1 t-caption text-muted">Memo o etiqueta: {a.memo}</p>}
                  <p className="mt-1 t-caption text-bloq">Envía solo {a.currency} por la red {a.network}: por otra red se pierde.</p>
                  <Button compact className="mt-2" icon={<Copy size={16} aria-hidden />} onClick={() => void copy(a)}>
                    Copiar dirección
                  </Button>
                </li>
              ))}
            </ul>
          </>
        ))}
    </section>
  );
}
