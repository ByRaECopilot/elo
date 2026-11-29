import { Copy, RefreshCw, Wallet } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type { BeloDepositsRead, DepositAddress } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Button } from "./Button";
import { Skeleton } from "./feedback";
import { ReconnectBelo } from "./ReconnectBelo";
import { useCapabilities } from "../lib/useCapabilities";
import { useToast } from "./Toast";

type View = { kind: "loading" } | { kind: "hidden" } | { kind: "ready"; read: BeloDepositsRead };

export const DEPOSIT_PERMISSION_MESSAGE = "Reconecta belo para ver tus direcciones de depósito.";

/**
 * «Cobra en belo»: la dirección de depósito (USDT y USDC, una por red) para que te paguen directo a tu cuenta de belo.
 * Solo cuentas owner con belo conectado; en la demo el servidor responde 404 y la sección no se dibuja.
 */
export function CobraEnBelo() {
  const { kind } = useAuth();
  const { canOrOnConnect } = useCapabilities();
  const toast = useToast();
  const [view, setView] = useState<View>({ kind: "loading" });
  const [pick, setPick] = useState(0);

  const [refreshing, setRefreshing] = useState(false);

  // Las direcciones casi nunca cambian: se leen de belo una vez al día (o al volver a iniciar sesión, que borra la copia)
  // y con el botón Actualizar. `force` salta la copia guardada.
  const load = useCallback(async (force = false) => {
    const cached = force ? null : readDepositsCache();
    if (cached) {
      setView({ kind: "ready", read: cached });
      return;
    }
    try {
      const read = await api.beloDepositAddresses();
      if (read.status === "not_connected" || read.status === "reauth") {
        clearDepositsCache();
        setView({ kind: "hidden" });
        return;
      }
      if (read.status === "ok") writeDepositsCache(read);
      setView({ kind: "ready", read });
    } catch {
      setView((v) => (v.kind === "ready" ? v : { kind: "hidden" }));
    }
  }, []);

  async function refresh() {
    setRefreshing(true);
    await load(true);
    setRefreshing(false);
    toast("Direcciones actualizadas desde belo.");
  }

  const offered = kind === "owner" && canOrOnConnect("read_deposit_addresses");
  useEffect(() => {
    if (offered) void load();
  }, [offered, load]);

  if (!offered || view.kind === "hidden") return null;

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
      <div className="flex items-center justify-between gap-2">
        <h2 className="t-h3 flex items-center gap-2">
          <Wallet size={20} aria-hidden className="text-muted" /> Cobra en belo
        </h2>
        {view.kind === "ready" && (
          <Button compact icon={<RefreshCw size={16} aria-hidden />} loading={refreshing} loadingText="Actualizando…" onClick={() => void refresh()}>
            Actualizar
          </Button>
        )}
      </div>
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
          <Button compact className="mt-3" onClick={() => void load(true)}>
            Reintentar
          </Button>
        </div>
      )}
      {read?.status === "ok" &&
        ((read.addresses ?? []).length === 0 ? (
          <p className="mt-2 t-small text-muted">belo no devolvió direcciones de depósito para tu cuenta.</p>
        ) : (
          <>
            <p className="mt-1 t-caption text-muted">Elige la moneda y la red en la que te van a pagar.</p>
            <label htmlFor="deposit-pick" className="sr-only">
              Moneda y red
            </label>
            <select
              id="deposit-pick"
              className="mt-2 min-h-12 w-full rounded-md border border-border-strong bg-surface px-3 t-body"
              value={Math.min(pick, read.addresses!.length - 1)}
              onChange={(e) => setPick(Number(e.target.value))}
            >
              {read.addresses!.map((a, i) => (
                <option key={`${a.currency}-${a.network}-${a.address}`} value={i}>
                  {a.currency} · red {a.network}
                </option>
              ))}
            </select>
            {(() => {
              const a = read.addresses![Math.min(pick, read.addresses!.length - 1)];
              return (
                <div className="mt-3">
                  <code className="block break-all rounded-md bg-surface-2 px-2 py-1.5 t-small">{a.address}</code>
                  {a.memo && <p className="mt-1 t-caption text-muted">Memo o etiqueta: {a.memo}</p>}
                  <p className="mt-1 t-caption text-bloq">Envía solo {a.currency} por la red {a.network}: por otra red se pierde.</p>
                  <Button compact className="mt-2" icon={<Copy size={16} aria-hidden />} onClick={() => void copy(a)}>
                    Copiar dirección
                  </Button>
                </div>
              );
            })()}
          </>
        ))}
    </section>
  );
}

/* ---------- copia local de las direcciones (un día; se borra al cerrar sesión) ---------- */
const DEPOSITS_KEY = "elo.deposits";
const DAY_MS = 24 * 60 * 60 * 1000;

function readDepositsCache(): BeloDepositsRead | null {
  try {
    const raw = localStorage.getItem(DEPOSITS_KEY);
    if (!raw) return null;
    const { at, read } = JSON.parse(raw) as { at: number; read: BeloDepositsRead };
    return Date.now() - at < DAY_MS && read?.status === "ok" ? read : null;
  } catch {
    return null;
  }
}

function writeDepositsCache(read: BeloDepositsRead) {
  try {
    localStorage.setItem(DEPOSITS_KEY, JSON.stringify({ at: Date.now(), read }));
  } catch {
    /* sin almacenamiento: se lee de belo la próxima vez */
  }
}

export function clearDepositsCache() {
  try {
    localStorage.removeItem(DEPOSITS_KEY);
  } catch {
    /* sin almacenamiento */
  }
}
