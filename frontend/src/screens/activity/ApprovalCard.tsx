import { Hand, Loader } from "lucide-react";
import { useState } from "react";
import type { Intent } from "../../api/types";
import { Button } from "../../components/Button";
import { Countdown } from "../../components/Countdown";
import { TransferAcceptanceSheet } from "../../components/TransferAcceptanceSheet";
import { intentTitle } from "../../lib/intent";
import { fmtMinor } from "../../lib/format";
import { useStore } from "../../store/AppStore";

/**
 * Tarjeta de OK (P4a). Ámbar, cuenta regresiva desde `expires_at` del servidor, sin parpadeo ni rojo.
 * Un 409 AGENT_PAUSED no cambia el estado de la tarjeta: solo avisa.
 */
export function ApprovalCard({ intent }: { intent: Intent }) {
  const { app, mandate, decisions, decide, offsetOf, refreshFeed, refreshState } = useStore();
  const [asking, setAsking] = useState(false);
  const a = intent.approval!;
  const phrase = intent.transfer_acceptance ?? null;
  const ui = decisions[a.id];
  const working = ui?.kind === "working";
  const paused = app?.paused ?? false;
  const threshold = mandate?.mandate?.rules.approval_threshold_minor;
  const who = intent.beneficiary?.display_name ?? "tu destinatario";

  return (
    <article
      id={`approval-${a.id}`}
      aria-label={`Necesito tu OK: ${intentTitle(intent)}`}
      className="min-h-[88px] rounded-lg border border-visto-bd bg-visto-bg p-4 shadow-card anim-rise"
    >
      <div className="flex items-center justify-between gap-3">
        <h3 className="flex items-center gap-2 t-h3 text-visto">
          <Hand size={20} aria-hidden /> Necesito tu OK
        </h3>
      </div>
      <div className="mt-3 border-t border-visto-bd pt-3">
        <Countdown
          expiresAt={a.expires_at}
          expiresLocal={a.expires_local}
          windowMinutes={a.window_minutes}
          serverOffsetMs={offsetOf(a.id)}
          onExpire={() => void Promise.all([refreshFeed(), refreshState()]).catch(() => {})}
        />
      </div>

      <div className="mt-4">
        <div className="t-h3">
          Enviar a {who}
          {intent.purpose ? ` · ${intent.purpose}` : ""}
        </div>
        <div className="t-amount-lg money">{intent.debit.display}</div>
        <div className="t-small text-muted">≈ {intent.pay.display}</div>
      </div>

      <div className="mt-4 space-y-1 t-small">
        <div className="font-semibold">Por qué te pregunto</div>
        <p>
          {intent.order
            ? "Lo pediste tú, y todo pedido espera tu OK aunque sea chico."
            : `Supera tu umbral de ${threshold !== undefined ? fmtMinor(threshold, "USD") : "tu plan"} para envíos a otras personas.`}
        </p>
        <p className="text-muted">Regla: {intentTitle(intent)}</p>
        <p className="text-muted">Si no respondes, no envío nada.</p>
      </div>

      {working && (
        <p role="status" className="mt-3 flex items-start gap-2 t-small">
          <Loader size={16} className="anim-spin mt-0.5 shrink-0" aria-hidden />
          <span>
            <strong>Comprobando…</strong> Reviso tu saldo y que no estés en pausa.
          </span>
        </p>
      )}
      {!working && paused && (
        <p role="status" className="mt-3 t-small font-medium">
          Asistente en pausa: no se enviará aunque lo apruebes.
        </p>
      )}
      {!working && !paused && ui?.kind === "paused" && (
        <p role="status" className="mt-3 t-small font-medium">
          El asistente está en pausa; reanúdalo para aprobar.
        </p>
      )}
      {ui?.kind === "unknown" && (
        <p role="status" className="mt-3 t-small font-medium">
          No supe si se envió. Reviso y te aviso.
        </p>
      )}

      <div className="mt-4 flex gap-3">
        <Button className="flex-1" disabled={working} onClick={() => void decide(intent, "reject")}>
          No enviar
        </Button>
        <Button
          variant="primary"
          className="flex-1"
          disabled={working || paused}
          onClick={() => (phrase ? setAsking(true) : void decide(intent, "approve"))}
        >
          Aprobar y enviar
        </Button>
      </div>
      {phrase && (
        <TransferAcceptanceSheet
          open={asking}
          phrase={phrase}
          working={working}
          onClose={() => setAsking(false)}
          onConfirm={(typed) => {
            setAsking(false);
            void decide(intent, "approve", typed);
          }}
        />
      )}
    </article>
  );
}
