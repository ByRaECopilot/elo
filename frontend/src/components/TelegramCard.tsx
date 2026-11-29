import { CircleCheck, ExternalLink, Send } from "lucide-react";
import { useState } from "react";
import { useAuth } from "../auth/AuthContext";
import { useStore } from "../store/AppStore";
import { Button, ButtonLink } from "./Button";
import { ConfirmDialog } from "./Sheet";
import { useTelegramLink } from "./useTelegramLink";

/**
 * Vincula el chat de Telegram de quien usa la cuenta (también en la demo): Elo le avisa ahí de cada corte y le pide
 * su OK. Se oculta si el bot está apagado en el servidor.
 */
export function TelegramCard() {
  const { app } = useStore();
  const { linked, pending, working, connect, disconnecting, disconnect } = useTelegramLink();
  const { kind } = useAuth();
  const [confirming, setConfirming] = useState(false);

  if (!app || app.telegram.mode === "off") return null;

  return (
    <section
      aria-label="Telegram"
      className="rounded-lg border border-border bg-surface p-4 shadow-card md:p-5"
    >
      <h2 className="t-h3 flex items-center gap-2">
        <Send size={20} aria-hidden className="text-muted" /> Telegram
      </h2>

      {linked ? (
        <>
          <p role="status" className="mt-2 flex items-center gap-2 t-small font-semibold text-auto">
            <CircleCheck size={18} aria-hidden /> Conectado
          </p>
          {kind === "owner" && (
            <Button
              variant="ghost"
              compact
              className="mt-3"
              loading={disconnecting}
              loadingText="Desconectando…"
              onClick={() => setConfirming(true)}
            >
              Desconectar
            </Button>
          )}
        </>
      ) : pending ? (
        <div className="mt-2">
          <p className="t-small">Abre Telegram y pulsa Iniciar. Aquí verás cuando quede conectado.</p>
          <div className="mt-3 flex flex-col items-start gap-3 sm:flex-row sm:items-center">
            <img
              src={pending.qr}
              alt="Código QR para abrir Elo en Telegram"
              width={144}
              height={144}
              className="hidden shrink-0 rounded-md border border-border md:block"
            />
            <div className="flex flex-col items-start gap-2">
              <ButtonLink variant="primary" href={pending.href} icon={<ExternalLink size={16} aria-hidden />}>
                Abrir Telegram
              </ButtonLink>
              <p className="t-caption text-muted">
                <span className="hidden md:inline">En la PC, escanea el código con tu celular. </span>
                El enlace vence {pending.invite.expires_local}.
              </p>
              <Button variant="ghost" compact loading={working} loadingText="Generando…" onClick={() => void connect()}>
                Generar otro enlace
              </Button>
            </div>
          </div>
        </div>
      ) : (
        <>
          <p className="mt-2 t-small text-muted">Recibe el aviso de cada corte y da tu OK al apoyo desde Telegram.</p>
          <Button
            className="mt-3"
            icon={<Send size={16} aria-hidden />}
            loading={working}
            loadingText="Generando enlace…"
            onClick={() => void connect()}
          >
            Conectar Telegram
          </Button>
        </>
      )}

      <ConfirmDialog
        open={confirming}
        title="¿Desconectar Telegram?"
        text="Elo deja de avisarte y de pedirte tu OK en ese chat. Puedes volver a conectarlo cuando quieras."
        safeLabel="Cancelar"
        confirmLabel="Desconectar"
        onSafe={() => setConfirming(false)}
        onConfirm={() => {
          setConfirming(false);
          void disconnect();
        }}
      />
    </section>
  );
}
