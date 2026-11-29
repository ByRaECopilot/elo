import QRCode from "qrcode";
import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import type { TelegramInvite } from "../api/types";
import { telegramHref } from "../lib/telegramLink";
import { useStore } from "../store/AppStore";
import { useToast } from "./Toast";

const POLL_MS = 3000;

export type PendingLink = { invite: TelegramInvite; href: string; qr: string };

/**
 * Flujo de vincular Telegram, compartido por la tarjeta del Panel y el asistente: pide el enlace, arma su QR y, mientras
 * espera que se abra el bot, consulta el estado hasta que aparece el vínculo. También lo desvincula.
 */
export function useTelegramLink() {
  const { app, refreshState } = useStore();
  const toast = useToast();
  const [pending, setPending] = useState<PendingLink | null>(null);
  const [working, setWorking] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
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

  /** Quita el chat vinculado; al refrescar el estado la tarjeta vuelve a ofrecer «Conectar». */
  async function disconnect() {
    if (disconnecting) return;
    setDisconnecting(true);
    try {
      await api.telegramDisconnect();
      setPending(null);
      await refreshState();
      toast("Desconectaste Telegram. Elo ya no te escribe ahí.");
    } catch {
      toast("No pude desconectar Telegram ahora. Intenta de nuevo.");
    } finally {
      setDisconnecting(false);
    }
  }

  return { linked, pending, working, connect, disconnecting, disconnect };
}
