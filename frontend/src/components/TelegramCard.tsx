import { CircleCheck, ExternalLink, Send } from "lucide-react";
import QRCode from "qrcode";
import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import type { TelegramInvite } from "../api/types";
import { useStore } from "../store/AppStore";
import { telegramHref } from "../lib/telegramLink";
import { Button, ButtonLink } from "./Button";
import { useToast } from "./Toast";

const POLL_MS = 3000;

type Pending = { invite: TelegramInvite; href: string; qr: string };

/**
 * Vincula el chat de Telegram de quien usa la cuenta (también en la demo): Elo le avisa ahí de cada corte y le pide
 * su OK. Se oculta si el bot está apagado en el servidor.
 */
export function TelegramCard() {
  const { app, refreshState } = useStore();
  const toast = useToast();
  const [pending, setPending] = useState<Pending | null>(null);
  const [working, setWorking] = useState(false);
  const linked = app?.telegram.owner_linked ?? false;
  const waiting = pending !== null && !linked;

  /* Mientras espera que abras el bot, consulta el estado hasta que aparezca el vínculo. */
  useEffect(() => {
    if (!waiting) return;
    const id = window.setInterval(() => void refreshState().catch(() => {}), POLL_MS);
    return () => window.clearInterval(id);
  }, [waiting, refreshState]);

  /* El vínculo llegó: se cierra el flujo y se avisa una sola vez. */
  useEffect(() => {
    if (!linked || !pending) return;
    setPending(null);
    toast("Telegram conectado. Elo te avisará ahí de cada corte.");
  }, [linked, pending, toast]);

  if (!app || app.telegram.mode === "off") return null;

  async function connect() {
    if (working) return;
    setWorking(true);
    try {
      const invite = await api.ownerInvite();
      // sin un t.me con token no hay a dónde llevar: se queda en «Conectar» en vez de mostrar un botón muerto
      const href = telegramHref(invite.url);
      if (!href) throw new ApiError(502, "BAD_INVITE", "El enlace de Telegram no es válido.");
      const qr = await QRCode.toDataURL(href, { margin: 1, width: 192 });
      setPending({ invite, href, qr });
    } catch (e) {
      toast(
        e instanceof ApiError && e.code === "TELEGRAM_DISABLED"
          ? "Telegram no está activo en este momento."
          : e instanceof ApiError && e.code === "RATE_LIMITED"
            ? "Pediste muchos enlaces seguidos. Espera un momento y vuelve a intentar."
            : "No pude generar el enlace. No se movió nada de tu dinero.",
      );
    } finally {
      setWorking(false);
    }
  }

  return (
    <section
      aria-label="Telegram"
      className="rounded-lg border border-border bg-surface p-4 shadow-card md:p-5"
    >
      <h2 className="t-h3 flex items-center gap-2">
        <Send size={20} aria-hidden className="text-muted" /> Telegram
      </h2>

      {linked ? (
        <p role="status" className="mt-2 flex items-center gap-2 t-small font-semibold text-auto">
          <CircleCheck size={18} aria-hidden /> Conectado
        </p>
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
    </section>
  );
}
