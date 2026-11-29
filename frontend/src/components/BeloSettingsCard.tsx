import { clearDepositsCache } from "./CobraEnBelo";
import { CircleCheck, Landmark } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api";
import type { BeloWriteStatus } from "../api/types";
import { describeScope, parseReturnFlag, writeOffer, writeWhat, type ReturnFlag } from "../lib/beloWrite";
import { useBeloConnect, useBeloWrite } from "./BeloConnect";
import { Button } from "./Button";
import { Skeleton } from "./feedback";
import { useStore } from "../store/AppStore";
import { ConfirmDialog } from "./Sheet";
import { useToast } from "./Toast";

type Link =
  | { kind: "loading" }
  | { kind: "error" }
  | { kind: "ready"; connected: boolean; reauth: boolean; unavailable: boolean; belotag: string | null };

/** Lee `?belo=ok|error|write_ok|write_error` que deja el callback y lo quita de la URL, conservando el hash de la ruta. */
function takeReturnFlag(): ReturnFlag | null {
  const url = new URL(window.location.href);
  const v = parseReturnFlag(url.searchParams.get("belo"));
  if (v === null) return null;
  url.searchParams.delete("belo");
  window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
  return v;
}

/**
 * Configuración de belo: conectar o desconectar la cuenta (lectura) y el permiso aparte para que Elo opere (escritura).
 * El servidor decide si el permiso de escritura se ofrece; la lectura de saldos y movimientos vive en el Panel (`BeloCard`).
 */
export function BeloSettingsCard() {
  const toast = useToast();
  const { refreshState } = useStore();
  const [link, setLink] = useState<Link>({ kind: "loading" });
  const [working, setWorking] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [siteBlocked, setSiteBlocked] = useState(false);
  const { connect, working: connecting, sheet } = useBeloConnect(() => setSiteBlocked(true));
  const [writeStatus, setWriteStatus] = useState<BeloWriteStatus | null>(null);
  const [revoking, setRevoking] = useState(false);
  const [revokeNote, setRevokeNote] = useState<string | null>(null);

  const loadWrite = useCallback(async () => {
    try {
      setWriteStatus(await api.beloWriteStatus());
    } catch {
      setWriteStatus(null);
    }
  }, []);
  const { connect: connectWrite, working: connectingWrite, sheet: writeSheet } = useBeloWrite(() => {
    setRevokeNote(null);
    void loadWrite();
  });

  const load = useCallback(async () => {
    try {
      // El mismo hecho que lee «Tus primeros pasos»: existe el vínculo de lectura de este espacio.
      const a = await api.beloAccount();
      setLink({
        kind: "ready",
        connected: a.status === "ok",
        reauth: a.status === "reauth",
        unavailable: a.status === "unavailable",
        belotag: a.belotag,
      });
    } catch (e) {
      // 404/403/401: la cuenta no tiene belo que ofrecer.
      const gone = e instanceof ApiError && (e.status === 404 || e.status === 403 || e.status === 401);
      setLink(gone ? { kind: "ready", connected: false, reauth: false, unavailable: true, belotag: null } : { kind: "error" });
    }
  }, []);

  useEffect(() => {
    const flag = takeReturnFlag();
    if (flag === "ok") toast("belo conectado: con esta conexión Elo solo lee tu cuenta. Operar necesita un permiso aparte, que das tú.");
    if (flag === "error") toast("No pude conectar tu belo. No se movió nada de tu dinero.");
    if (flag === "write_ok") toast("Listo: Elo puede preparar operaciones. Cada una la apruebas tú en la app de belo.");
    if (flag === "write_error") toast("No pude guardar el permiso para operar. No se movió nada de tu dinero. Intenta de nuevo.");
    void load();
    void loadWrite();
  }, [load, loadWrite, toast]);

  async function disconnect() {
    if (working) return;
    setConfirming(false);
    setWorking(true);
    try {
      await api.beloDisconnect();
      clearDepositsCache();
      toast(
        writeStatus?.linked
          ? "Desconectaste tu belo y quité el permiso de Elo para operar. Quítalo también en belo si quieres."
          : "Desconectaste tu belo.",
      );
      setRevokeNote(null);
      await loadWrite();
      await load();
      await refreshState().catch(() => {}); // «Tus primeros pasos» y el avance del onboarding se ponen al día en el acto
    } catch {
      toast("No pude desconectar ahora. Intenta de nuevo.");
    } finally {
      setWorking(false);
    }
  }

  async function revokeWrite() {
    if (revoking) return;
    setRevoking(true);
    try {
      const done = await api.beloWriteRevoke();
      setRevokeNote(done.also_in_belo);
      await loadWrite();
    } catch {
      toast("No pude quitar el permiso ahora. Intenta de nuevo.");
    } finally {
      setRevoking(false);
    }
  }

  const connected = link.kind === "ready" && link.connected;
  const offer = writeOffer(writeStatus);
  const granted = writeStatus && (offer === "granted" || offer === "revoke_only");

  return (
    <section aria-label="belo" className="rounded-lg border border-border bg-surface p-4 shadow-card md:p-5">
      <h2 className="t-h3 flex items-center gap-2">
        <Landmark size={20} aria-hidden className="text-muted" /> belo
      </h2>

      {link.kind === "loading" && <Skeleton className="mt-3 h-20" />}

      {link.kind === "error" && (
        <div className="mt-2" role="alert">
          <p className="t-small">No pude leer tu belo ahora.</p>
          <p className="t-caption text-muted">No se movió nada de tu dinero.</p>
          <Button compact className="mt-3" onClick={() => void load()}>
            Reintentar
          </Button>
        </div>
      )}

      {link.kind === "ready" && (
        <>
          {connected ? (
            <>
              <p role="status" className="mt-2 flex items-center gap-2 t-small font-semibold text-auto">
                <CircleCheck size={18} aria-hidden /> Conectado (solo lectura)
              </p>
              <p className="mt-1 t-small" data-testid="belo-account">
                {link.belotag ? (
                  <>
                    Cuenta de belo: <span className="font-semibold">{link.belotag.startsWith("@") ? link.belotag : `@${link.belotag}`}</span>
                  </>
                ) : (
                  <span className="text-muted">belo no comparte el nombre de la cuenta conectada.</span>
                )}
              </p>
            </>
          ) : link.unavailable ? (
            <p className="mt-2 t-small text-muted">belo no está disponible para esta cuenta por ahora.</p>
          ) : (
            <p className="mt-2 t-small text-muted">
              {link.reauth ? "Tu conexión con belo caducó. Vuelve a conectarla." : "Conecta tu cuenta para que Elo lea tu saldo y tus movimientos."}
            </p>
          )}

          {siteBlocked && (
            <p className="mt-3 t-small" role="status">
              belo no aceptó conectar este sitio ({window.location.host}) por ahora. Prueba todo con la demo de Lucía: es el mismo
              agente, con datos de ejemplo.
            </p>
          )}

          {!link.unavailable && (!connected || link.reauth) && (
            <Button
              className="mt-3"
              disabled={siteBlocked}
              icon={<Landmark size={16} aria-hidden />}
              loading={connecting}
              loadingText="Abriendo belo…"
              onClick={() => void connect()}
            >
              {link.reauth ? "Reconectar belo" : "Conectar belo"}
            </Button>
          )}
          {sheet}

          {connected && offer === "ask" && (
            <div className="mt-4 border-t border-border pt-3">
              <p className="t-small text-muted">
                Elo prepara {writeWhat(writeStatus?.wanted ?? [])}; cada uno lo apruebas tú en la app de belo.
              </p>
              <Button className="mt-2" loading={connectingWrite} loadingText="Abriendo…" onClick={() => void connectWrite()}>
                Permitir que Elo opere
              </Button>
            </div>
          )}
          {granted && (
            <div className="mt-4 border-t border-border pt-3">
              <p className="t-small font-semibold">
                {writeStatus.expired
                  ? "El permiso de Elo para operar venció."
                  : offer === "revoke_only"
                    ? "Elo todavía guarda un permiso para operar."
                    : `Elo puede preparar ${writeWhat(writeStatus.scope)}.`}
              </p>
              <p className="t-caption text-muted">
                Cada uno lo apruebas tú en la app de belo. Permisos: {describeScope(writeStatus.scope).join("; ")}.
              </p>
              <Button variant="ghost" compact className="mt-2" loading={revoking} loadingText="Quitando…" onClick={() => void revokeWrite()}>
                Quitar el permiso de escritura
              </Button>
            </div>
          )}
          {revokeNote && (
            <p role="status" className="mt-2 t-small">
              {revokeNote}
            </p>
          )}
          {writeSheet}

          {connected && (
            <Button variant="ghost" compact className="mt-4" loading={working} loadingText="Desconectando…" onClick={() => setConfirming(true)}>
              Desconectar
            </Button>
          )}
        </>
      )}

      <ConfirmDialog
        open={confirming}
        title="¿Desconectar tu belo?"
        text="Elo deja de leer tu cuenta y se quita su permiso para operar."
        safeLabel="Cancelar"
        confirmLabel="Desconectar"
        onSafe={() => setConfirming(false)}
        onConfirm={() => void disconnect()}
      />
    </section>
  );
}
