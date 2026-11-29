import { Landmark, PiggyBank } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api";
import type { BeloSummary, BeloTx } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { fmtDecimal } from "../lib/format";
import { Button } from "./Button";
import { Skeleton } from "./feedback";

type View = { kind: "loading" } | { kind: "hidden" } | { kind: "error" } | { kind: "ready"; data: Extract<BeloSummary, { connected: true }> };

const TYPE_LABEL: Record<string, string> = {
  deposit: "Depósito",
  withdrawal: "Retiro",
  withdraw: "Retiro",
  transfer: "Transferencia",
  swap: "Conversión",
  payment: "Pago",
  yield: "Rendimiento",
};

export const typeLabel = (t: string | null) => (t ? (TYPE_LABEL[t.toLowerCase()] ?? t) : null);
const label = (t: BeloTx) => t.description ?? typeLabel(t.type) ?? "Movimiento";

function when(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString("es", { day: "numeric", month: "short" }).replace(".", "");
}

/**
 * «Tu belo»: lectura real (solo lectura) de la cuenta de belo vía MCP. Solo existe para cuentas owner con belo conectado:
 * en la demo el servidor responde 404 y sin conexión no hay nada que mostrar. Conectar, desconectar y el permiso para
 * operar viven en Configuración (`BeloSettingsCard`).
 */
export function BeloCard() {
  const { kind } = useAuth();
  const [view, setView] = useState<View>({ kind: "loading" });

  const load = useCallback(async () => {
    try {
      const data = await api.beloSummary();
      setView(data.connected ? { kind: "ready", data } : { kind: "hidden" });
    } catch (e) {
      const gone = e instanceof ApiError && (e.status === 404 || e.status === 403 || e.status === 401);
      setView(gone ? { kind: "hidden" } : { kind: "error" });
    }
  }, []);

  useEffect(() => {
    if (kind === "owner") void load();
  }, [kind, load]);

  if (kind !== "owner" || view.kind === "hidden") return null;

  return (
    <section aria-label="Tu belo" className="rounded-lg border border-border bg-surface p-4 shadow-card md:p-5">
      <h2 className="t-h3 flex items-center gap-2">
        <Landmark size={20} aria-hidden className="text-muted" /> Tu belo
      </h2>

      {view.kind === "loading" && <Skeleton className="mt-3 h-24" />}

      {view.kind === "error" && (
        <div className="mt-2" role="alert">
          <p className="t-small">No pude leer tu belo ahora.</p>
          <p className="t-caption text-muted">No se movió nada de tu dinero.</p>
          <Button compact className="mt-3" onClick={() => void load()}>
            Reintentar
          </Button>
        </div>
      )}

      {view.kind === "ready" && (
        <>
          <p className="mt-1 t-caption text-muted">Datos reales de tu belo</p>

          <h3 className="mt-3 t-small font-semibold text-muted">Saldo disponible</h3>
          <ul className="mt-1 divide-y divide-border">
            {view.data.balances.map((b) => (
              <li key={b.currency} className="flex items-baseline justify-between gap-3 py-2 t-small">
                <span>{b.currency}</span>
                <span className="money shrink-0 font-semibold">{fmtDecimal(b.available)}</span>
              </li>
            ))}
          </ul>

          <h3 className="mt-4 t-small font-semibold text-muted">Últimos movimientos</h3>
          {view.data.transactions.length === 0 ? (
            <p className="mt-1 t-small text-muted">
              {view.data.partial ? "No pude leer tus movimientos ahora." : "Todavía no hay movimientos."}
            </p>
          ) : (
            <ul className="mt-1 divide-y divide-border">
              {view.data.transactions.map((t, i) => (
                <li key={t.id || i} className="flex items-start justify-between gap-3 py-2 t-small">
                  <span className="min-w-0">
                    <span className="block truncate font-medium">{label(t)}</span>
                    <span className="block text-muted">
                      {[when(t.date), t.description ? typeLabel(t.type) : null].filter(Boolean).join(" · ")}
                    </span>
                  </span>
                  <span className="money shrink-0 font-semibold">
                    {fmtDecimal(t.amount)} {t.currency ?? ""}
                  </span>
                </li>
              ))}
            </ul>
          )}

          <h3 className="mt-4 flex items-center gap-1 t-small font-semibold text-muted">
            <PiggyBank size={16} aria-hidden /> Alcancías
          </h3>
          {view.data.vaults.length === 0 ? (
            <p className="mt-1 t-small text-muted">
              {view.data.partial ? "No pude leer tus alcancías ahora." : "No tienes alcancías."}
            </p>
          ) : (
            <ul className="mt-1 divide-y divide-border">
              {view.data.vaults.map((v, i) => (
                <li key={`${v.name}-${i}`} className="flex items-start justify-between gap-3 py-2 t-small">
                  <span className="min-w-0">
                    <span className="block truncate font-medium">{v.name}</span>
                    {v.rate && <span className="block text-muted">Tasa {v.rate}</span>}
                  </span>
                  <span className="money shrink-0 font-semibold">
                    {fmtDecimal(v.balance)} {v.currency ?? ""}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}
